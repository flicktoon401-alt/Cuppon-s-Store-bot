"""One-time cleanup of membership notices in the configured feed supergroup."""
import asyncio
import logging
import os
import time

log = logging.getLogger(__name__)
_next_run = {}


def schedule(event, db, spawn, enabled):
    # An incoming message supplies a group-local high-water mark without posting
    # anything to the group. The live middleware handles this message itself.
    chat_id = event.chat.id
    api_id = os.getenv("API_ID", "").strip()
    api_hash = os.getenv("API_HASH", "").strip()
    if not api_id or not api_hash or event.message_id < 2:
        return
    if time.monotonic() < _next_run.get(chat_id, 0):
        return
    _next_run[chat_id] = float("inf")
    spawn(_backfill(event.bot, db, chat_id, event.message_id - 1, api_id, api_hash, enabled))


async def _backfill(bot, db, chat_id, last, api_id, api_hash, enabled):
    key = f"group_notices_v1_{bot.id}_{chat_id}"
    try:
        checkpoint = await db.get_setting(key)
        if checkpoint == "done":
            return
        if not enabled():
            _next_run.pop(chat_id, None)
            return
        first = int(checkpoint or 0) + 1
        member = await bot.get_chat_member(chat_id, bot.id)
        if not getattr(member, "can_delete_messages", False):
            raise PermissionError("Delete Messages permission required")

        # Only use the existing bot identity. Never store a Telegram session.
        from telethon import TelegramClient, types, utils
        channel_id, peer_type = utils.resolve_id(chat_id)
        if peer_type is not types.PeerChannel:
            return
        client = TelegramClient(None, int(api_id), api_hash, receive_updates=False)
        try:
            await client.start(bot_token=bot.token)
            channel = types.InputChannel(channel_id, 0)
            for start in range(first, last + 1, 100):
                if not enabled():
                    _next_run.pop(chat_id, None)
                    return
                end = min(start + 99, last)
                ids = await _notices(client, channel, range(start, end + 1))
                if not enabled():
                    _next_run.pop(chat_id, None)
                    return
                if ids:
                    await _delete(client, channel, ids)
                if end != last and (end - first + 1) % 1000 == 0:
                    await db.set_setting(key, str(end))
                if end != last:
                    await asyncio.sleep(1)
        finally:
            await client.disconnect()
        await db.set_setting(key, "done")
        log.info("Group membership notice scan complete through message %s", last)
    except Exception as exc:
        # Avoid retrying a failed login on every update or logging credentials.
        _next_run[chat_id] = time.monotonic() + max(900, getattr(exc, "seconds", 0))
        log.warning("Group cleanup paused (%s). Check API_ID, API_HASH and Delete Messages permission.",
                    type(exc).__name__)


async def _notices(client, channel, requested):
    from telethon import functions, types
    actions = (types.MessageActionChatAddUser, types.MessageActionChatDeleteUser,
               types.MessageActionChatJoinedByLink, types.MessageActionChatJoinedByRequest)
    result = await client(functions.channels.GetMessagesRequest(
        channel, [types.InputMessageID(i) for i in requested]))
    return [m.id for m in result.messages
            if isinstance(m, types.MessageService) and m.id in requested
            and isinstance(m.peer_id, types.PeerChannel) and m.peer_id.channel_id == channel.channel_id
            and isinstance(m.action, actions)]


async def _delete(client, channel, ids):
    from telethon import errors, functions
    try:
        await client(functions.channels.DeleteMessagesRequest(channel, ids))
    except (errors.MessageDeleteForbiddenError, errors.MessageIdInvalidError):
        # A single protected or already removed notice must not block the others.
        if len(ids) == 1:
            log.warning("Telegram declined deletion of service notice %s", ids[0])
            return
        mid = len(ids) // 2
        await _delete(client, channel, ids[:mid])
        await _delete(client, channel, ids[mid:])
