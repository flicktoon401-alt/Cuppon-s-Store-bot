"""Telegram verified invites. Only a new account can acquire a sponsor."""
import base64
import hashlib
import hmac
import io
import re
import secrets
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import parse_qs

from aiohttp import web
from PIL import Image, ImageDraw, ImageFont

import config as C

PAGE = Path(__file__).with_name("verify.html")
CODE = re.compile(r"c[0-9a-f]{32}")


async def register(db, user, code):
    if not CODE.fullmatch(code):
        return
    sponsors = await db._req("GET", "/users", params={
        "invite_code": "eq." + code, "is_banned": "eq.false", "select": "tg_id"})
    if not sponsors:
        return
    owner = sponsors[0]["tg_id"]
    if owner <= 0 or owner == user.id:
        return
    # A repeat /start cannot replace the sponsor, even under concurrent requests.
    await db._req("POST", "/users", params={"on_conflict": "tg_id"},
                  prefer="resolution=ignore-duplicates,return=minimal",
                  body={"tg_id": user.id, "invite_owner": owner,
                        "invite_reward": C.INVITE_REWARD})


def digest(uid, answer):
    return hmac.new(C.BOT_TOKEN.encode(), f"invite:{uid}:{answer}".encode(), hashlib.sha256).hexdigest()


def challenge():
    answer = "".join(secrets.choice("23456789ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(6))
    image = Image.new("RGB", (320, 108), "#eff6ff")
    draw = ImageDraw.Draw(image)
    rng = secrets.SystemRandom()
    for _ in range(14):
        draw.line((0, rng.randrange(108), 320, rng.randrange(108)), "#c2d8ec", width=2)
    font = ImageFont.load_default(size=47)
    for i, letter in enumerate(answer):
        glyph = Image.new("RGBA", (56, 70))
        ImageDraw.Draw(glyph).text((28, 35), letter, font=font, anchor="mm", fill="#172d57")
        glyph = glyph.rotate(rng.randint(-17, 17), Image.Resampling.BICUBIC)
        image.paste(glyph, (11 + 48*i, rng.randint(6, 31)), glyph)
    data = io.BytesIO()
    image.save(data, "PNG")
    return answer, base64.b64encode(data.getvalue()).decode()


def setup(app, db, verify_webapp, next_step):
    async def page(request):
        return web.Response(text=PAGE.read_text(), content_type="text/html",
                            headers={"Cache-Control": "no-store"})

    async def check(request):
        try:
            body = await request.json()
            raw = body["init"]
            if not isinstance(raw, str) or len(raw)>8192:
                raise ValueError()
            user = verify_webapp(raw)
            age = time.time() - int(parse_qs(raw)["auth_date"][0])
            if not user or not -30 <= age <= 300:
                raise ValueError()
        except (KeyError, ValueError, TypeError, IndexError):
            return web.json_response({"error": "Reopen verification from Telegram."}, status=403)
        uid = user["id"]
        if not C.VERIFIED_INVITES or C.MAINTENANCE:
            return web.json_response({"error": "Verification paused. Return to the store."})
        now = datetime.now(timezone.utc)
        params = {"tg_id": f"eq.{uid}", "invite_owner": "not.is.null", "verified_at": "is.null",
                  "is_banned": "eq.false", "captcha_ok": "eq.false", "select": "tg_id"}
        async def patch(fields):
            return await db._req("PATCH", "/users", params=params, body=fields, prefer="return=representation")
        if "answer" not in body:
            params["or"] = "(captcha_sent.is.null,captcha_sent.lt." + (now-timedelta(seconds=5)).isoformat() + ")"
            answer, png = challenge()
            if await patch({"captcha_hash": digest(uid, answer), "captcha_sent": now.isoformat()}):
                return web.json_response({"image": png})
            return web.json_response({"error": "Wait 5 seconds and refresh, or return to the bot and tap Continue."})
        answer = str(body["answer"]).strip().upper()
        params["captcha_sent"] = "gt." + (now-timedelta(minutes=2)).isoformat()
        params["captcha_hash"] = "not.is.null"
        # Consume the challenge in one conditional write. A stale tab cannot verify a new image.
        row = await db.get_user(uid)
        expected = (row or {}).get("captcha_hash")
        if expected:
            params["captcha_hash"] = "eq." + expected
            valid = hmac.compare_digest(expected, digest(uid, answer))
            if await patch({"captcha_hash": None, "captcha_ok": valid}) and valid:
                await next_step(request.app["bot"], uid)
                return web.json_response({"ok": True})
        return web.json_response({"error": "Incorrect or expired code. Refresh for a new image."})

    app.router.add_get("/invite/verify", page)
    app.router.add_post("/invite/verify", check)
