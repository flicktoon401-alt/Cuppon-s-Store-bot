import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from telethon import types as t, errors, functions
import group_cleanup as clean


class CleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = SimpleNamespace(id=123, token="123:test", get_chat_member=AsyncMock(
            return_value=SimpleNamespace(can_delete_messages=True)))
        self.db = AsyncMock()
        self.db.get_setting.return_value = None
        self.client = AsyncMock()
        self.chat = -1001234567890
        self.channel = t.InputChannel(1234567890, 0)
        self.peer = t.PeerChannel(1234567890)
        clean._next_run.clear()

    async def test_only_requested_membership_events_in_this_group(self):
        messages = [t.MessageService(id=i, peer_id=self.peer, action=action)
                    for i, action in enumerate([
                        t.MessageActionChatJoinedByLink(2), t.MessageActionChatAddUser([2]),
                        t.MessageActionChatDeleteUser(3), t.MessageActionChatJoinedByRequest(),
                        t.MessageActionPinMessage(), t.MessageActionChatEditTitle("new")], 1)]
        messages += [t.Message(id=7, peer_id=self.peer, message="A left the group"),
                     t.MessageEmpty(id=8, peer_id=self.peer),
                     t.MessageService(id=9, peer_id=t.PeerChannel(22), action=t.MessageActionChatAddUser([1])),
                     t.MessageService(id=11, peer_id=self.peer, action=t.MessageActionChatDeleteUser(4)),
                     t.Message(id=10, peer_id=self.peer, media=t.MessageMediaPhoto())]
        self.client.return_value = SimpleNamespace(messages=messages)
        self.assertEqual(await clean._notices(self.client, self.channel, range(1, 11)), [1, 2, 3, 4])

    async def run_scan(self, enabled=lambda: True):
        with patch('telethon.TelegramClient', return_value=self.client), patch('group_cleanup.asyncio.sleep'):
            await clean._backfill(self.bot, self.db, self.chat, 1102, '12', 'test', enabled)

    async def test_resume_and_finish(self):
        self.db.get_setting.return_value = '1000'
        self.client.return_value = SimpleNamespace(messages=[])
        await self.run_scan()
        batches = [call.args[0] for call in self.client.await_args_list]
        self.assertEqual(len(batches), 2)
        self.assertTrue(all(isinstance(x, functions.channels.GetMessagesRequest) for x in batches))
        self.assertEqual([i.id for batch in batches for i in batch.id], list(range(1001, 1103)))
        self.db.set_setting.assert_awaited_with('group_notices_v1_123_-1001234567890', 'done')
        self.client.disconnect.assert_awaited_once()

    async def test_stop_before_delete(self):
        self.client.return_value = SimpleNamespace(messages=[
            t.MessageService(id=5, peer_id=self.peer, action=t.MessageActionChatAddUser([2]))])
        await self.run_scan(Mock(side_effect=[True, True, False]))
        self.client.assert_awaited_once()
        self.db.set_setting.assert_not_awaited()

    async def test_missing_rights_and_done_do_not_connect(self):
        self.db.get_setting.return_value = 'done'
        await self.run_scan()
        self.bot.get_chat_member.assert_not_awaited()
        self.db.get_setting.return_value = None
        self.bot.get_chat_member.return_value.can_delete_messages = False
        with self.assertLogs(clean.log, level='WARNING'):
            await self.run_scan()
        self.client.start.assert_not_awaited()

    async def test_protected_notice_does_not_block_other_notices(self):
        self.client.side_effect = [errors.MessageDeleteForbiddenError(None),
                                   errors.MessageDeleteForbiddenError(None), None]
        with self.assertLogs(clean.log, level='WARNING'):
            await clean._delete(self.client, self.channel, [17, 24])
        requests = [c.args[0] for c in self.client.await_args_list]
        self.assertTrue(all(isinstance(x, functions.channels.DeleteMessagesRequest) for x in requests))
        self.assertEqual([x.id for x in requests], [[17, 24], [17], [24]])

    async def test_single_scan_only_if_configured(self):
        event = SimpleNamespace(chat=SimpleNamespace(id=self.chat), bot=self.bot, message_id=19)
        spawn = Mock(side_effect=lambda coro: coro.close())
        with patch.dict(os.environ, {'API_ID': '', 'API_HASH': ''}):
            clean.schedule(event, self.db, spawn, lambda: True)
            spawn.assert_not_called()
        with patch.dict(os.environ, {'API_ID': '12', 'API_HASH': 'test'}):
            for _ in range(2):
                clean.schedule(event, self.db, spawn, lambda: True)
            spawn.assert_called_once()

    async def test_only_feed_supergroup_triggers_scan(self):
        import main
        from aiogram.types import Message
        msg = Message(message_id=99, date=1, chat={"id": self.chat, "type": "supergroup"}, text="hello")
        with patch.object(main.C, "CLEAN_GROUP_JOINS", True), patch.object(clean, "schedule") as schedule:
            with patch.object(main, "join_chat", return_value=-1001111111111):
                await main.UserMW()._run(AsyncMock(), msg, {})
                schedule.assert_not_called()
            with patch.object(main, "join_chat", return_value=self.chat):
                await main.UserMW()._run(AsyncMock(), msg, {})
                schedule.assert_called_once()
                self.assertTrue(schedule.call_args.args[-1]())
                main.C.CLEAN_GROUP_JOINS = False
                self.assertFalse(schedule.call_args.args[-1]())
                await main.UserMW()._run(AsyncMock(), msg, {})
                schedule.assert_called_once()
