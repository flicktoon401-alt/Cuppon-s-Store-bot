import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase
import demo
import main
import invites


class InviteTests(AioHTTPTestCase):
    async def get_application(self):
        app = web.Application()
        app["bot"] = AsyncMock()
        self.db = AsyncMock()
        self.next_step = AsyncMock()
        invites.setup(app, self.db, main.WEB.verify_webapp, self.next_step)
        return app

    def signed(self, age=0):
        fields = {"user": json.dumps({"id": 123}), "auth_date": str(int(time.time())-age)}
        data = "\n".join(f"{k}={v}" for k,v in sorted(fields.items()))
        secret = hmac.digest(b"WebAppData", main.C.BOT_TOKEN.encode(), "sha256")
        return urlencode(dict(fields, hash=hmac.new(secret,data.encode(),hashlib.sha256).hexdigest()))

    async def post(self, **body):
        return await self.client.post('/invite/verify', json=body)

    async def test_auth(self):
        for raw in ("fake",self.signed(600),self.signed()+"x"):
            response = await self.post(init=raw)
            self.assertEqual(response.status,403)
        self.db._req.assert_not_awaited()

    @patch.object(main.C, "VERIFIED_INVITES", True)
    async def test_challenge(self):
        raw = self.signed()
        self.db._req.return_value = [{"tg_id":123}]
        self.assertIn("image",await (await self.post(init=raw)).json())
        self.db.get_user.return_value = {"captcha_hash": invites.digest(123,"ABC234")}
        await self.post(init=raw,answer="wrong")
        self.next_step.assert_not_awaited()
        self.assertFalse(self.db._req.call_args.kwargs["body"]["captcha_ok"])
        await self.post(init=raw,answer="abc234")
        self.next_step.assert_awaited_once()
        self.db._req.return_value = []
        await self.post(init=raw,answer="abc234")
        self.next_step.assert_awaited_once()

    async def test_registration(self):
        u = SimpleNamespace(id=42)
        await invites.register(self.db,u,"123456")
        self.db._req.assert_not_awaited()
        self.db._req.return_value=[{"tg_id": 43}]
        await invites.register(self.db,u,"c"+"1"*32)
        self.assertIn("ignore-duplicates",self.db._req.call_args.kwargs["prefer"])

    async def test_fail_closed(self):
        with patch.object(main,"join_chat",return_value=123), patch.object(main,"is_member",side_effect=TimeoutError()):
            with self.assertRaises(TimeoutError):
                await main.fj_missing(AsyncMock(),42,strict=True)

    async def test_mode(self):
        cb = AsyncMock()
        cb.from_user.id = 123456789
        cb.bot.me.return_value = SimpleNamespace(username="store")
        user = {"invite_code":"c"+"b"*32,"bonus_credit":0,"referral_earned":0}
        with patch.object(main,"db",self.db), patch.object(main,"show",AsyncMock()) as show, patch.object(main,"invites_ready",return_value=True):
            self.db.referral_count.return_value=0
            self.db._req.return_value={"verified":1,"pending":1,"earned":1}
            for mode in (True,False):
                with patch.object(main.C,"VERIFIED_INVITES",mode):
                    await main.cb_ref(cb,user)
                    text=show.call_args.args[1]
                    self.assertIn(user["invite_code"],text)
                    self.assertNotIn(str(cb.from_user.id),text)
                    self.assertEqual("CAPTCHA" in text,mode)

    @patch.object(main.C,"VERIFIED_INVITES",True)
    @patch.object(main.C,"BASE_URL","https://example.invalid")
    async def test_first_visit(self):
        bot = AsyncMock()
        user = SimpleNamespace(id=789,first_name="Alex",username="alex",is_bot=False)
        message = main.Message(message_id=1, date=1, chat={"type":"private","id":789},
                               text="/start ref_c"+"f"*32).as_(bot)
        self.db._req.return_value = [{"tg_id":123}]
        self.db.upsert_user.return_value={"invite_owner":123,"tg_id":789}
        with patch.object(main,"join_chat",return_value=321), patch.object(main,"db",self.db), \
                patch.object(main,"_is_new",return_value=False), patch.object(main,"is_member",AsyncMock()) as check:
            await main.UserMW()._run(AsyncMock(),message,{"event_from_user":user})
            check.assert_not_awaited()
            button = bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[0][0]
            self.assertEqual(button.web_app.url,"https://example.invalid/invite/verify")
            self.assertEqual(self.db._req.call_args.kwargs["body"]["invite_owner"],123)
