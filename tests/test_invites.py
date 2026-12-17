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

    async def test_verified_only(self):
        cb = AsyncMock()
        cb.from_user.id = 123456789
        cb.bot.me.return_value = SimpleNamespace(username="store")
        user = {"invite_code":"c"+"b"*32,"bonus_credit":0,"referral_earned":0}
        with patch.object(main,"db",self.db), patch.object(main,"show",AsyncMock()) as show, patch.object(main,"invites_ready",return_value=True):
            self.db._req.return_value={"verified":1,"pending":1,"earned":1}
            await main.cb_ref(cb,user)
            text=show.call_args.args[1]
            self.assertIn(user["invite_code"],text)
            self.assertNotIn(str(cb.from_user.id),text)
            self.assertIn("CAPTCHA",text)
            self.assertIn("USDT",text)
            self.assertNotIn("₹",text)
            self.assertNotIn("REFERRAL_PERCENT",main.C.RUNTIME)
            self.assertNotIn("VERIFIED_INVITES",main.C.RUNTIME)

    @patch.object(main.db, "get_setting", AsyncMock(return_value=None))
    async def test_admin_rewards(self):
        cb, state = AsyncMock(), AsyncMock()
        cb.from_user.id = 42
        with patch.object(main, "is_admin", return_value=True), patch.object(main,"show",AsyncMock()) as show, patch.object(main,"set_runtime",AsyncMock()) as save:
            cb.data = "refadm:edit"
            await main.referral_admin(cb,state)
            labels=[b.text for row in show.call_args.args[2].inline_keyboard for b in row]
            self.assertIn("0.05 USDT", labels)
            cb.data = "refadm:pick:0.05"
            await main.referral_admin(cb,state)
            save.assert_not_awaited()
            cb.data = "refadm:save:0.05"
            await main.referral_admin(cb,state)
            save.assert_awaited_once_with("INVITE_REWARD","0.05","bot:42")
            state.get_data.return_value={"key":"INVITE_REWARD"}
            cb.text="0.000001"
            with patch.object(main,"answer_in",AsyncMock()):
                await main.msg_set_value(cb,state)
            save.assert_awaited_with("INVITE_REWARD","0.000001","bot:42")
            self.assertEqual(main.credit_usdt("0.000001"),"0.000001 USDT")
            for bad in ("0","-1","0.0000001","NaN","Infinity"):
                self.assertFalse(main.C.valid_reward(bad))

    async def test_non_admin(self):
        cb=AsyncMock()
        cb.data="refadm:save:0.10"
        with patch.object(main,"is_admin",return_value=False), patch.object(main,"set_runtime",AsyncMock()) as save:
            await main.referral_admin(cb,AsyncMock())
            save.assert_not_awaited()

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

    async def test_short_link_and_program(self):
        code="EF101020BADA"
        self.assertEqual(invites.start_code("/start "+code),code)
        self.assertIsNone(invites.start_code("/start 123456789"))
        self.assertIsNone(invites.start_code("/start wl_"+24*"a"))
        self.db._req.return_value=[{"tg_id":123}]
        await invites.register(self.db,SimpleNamespace(id=456),code)
        self.assertEqual(self.db._req.await_args_list[0].kwargs["params"]["invite_alias"],"eq."+code)
        stats={"verified":5,"version":63,"available":"0.02","product":{"name":"A & B"}}
        with patch.object(main.C,"INVITE_REWARD","0.145"):
            text=invites.program_text(stats,0,"https://t.me/shop?start="+code)
        for expected in ["0.1450 USDT","0.0200 USDT","Active referrals",code,"How to earn"]:
            self.assertIn(expected,text)
        self.assertNotIn("₹",text)

    async def test_signals_and_network(self):
        req=SimpleNamespace(remote="8.8.8.8", headers={"X-Forwarded-For":"9.9.9.9, 1.1.1.1"})
        client={"installation":"a"*32}
        with patch.dict(invites.os.environ,INVITE_PROXY_HOPS="0",INVITE_BLOCKED_NETWORKS="1.1.1.0/24"):
            values=invites.referral_signals(req,client)
            self.assertIsNone(values["invite_risk"])
            self.assertNotIn("8.8.8.8",str(values))
            self.assertNotIn("a"*32,str(values))
            self.assertEqual(invites.referral_signals(req,dict(client,virtual=True))["invite_risk"],"virtual_client")
            self.assertEqual(invites.referral_signals(req,{})["invite_risk"],"missing_client")
            req.headers["User-Agent"]="Android sdk_gphone_x86"
            self.assertEqual(invites.referral_signals(req,client)["invite_risk"],"virtual_client")
            invites.os.environ["INVITE_PROXY_HOPS"]="1"
            self.assertEqual(invites.referral_signals(req,client)["invite_risk"],"blocked_network")

    async def test_product_selection(self):
        cb=AsyncMock()
        product={"key":"abc","name":"Test Item"}
        self.db.get_setting.return_value="{}"
        with patch.object(main,"get_products",AsyncMock(return_value={"abc":product})), patch.object(main,"db",self.db), \
                patch.object(main,"show",AsyncMock()) as show:
            await main.reward_product_picker(cb,"products:0")
            choice=show.call_args.args[2].inline_keyboard[0][0].callback_data
            await main.reward_product_picker(cb,choice.removeprefix("refadm:"))
            self.db.set_setting.assert_not_awaited()
            choose=show.call_args.args[2].inline_keyboard[0][0].callback_data
            await main.reward_product_picker(cb,choose.removeprefix("refadm:"))
            self.db.set_setting.assert_awaited_once_with("invite_product",json.dumps(product))

    async def test_membership_change(self):
        change=SimpleNamespace(chat=SimpleNamespace(id=-42,username="group"),
                 new_chat_member=SimpleNamespace(status="left",user=SimpleNamespace(id=2)),
                 old_chat_member=SimpleNamespace(status="member"),bot=AsyncMock(),date=main.datetime.now(main.timezone.utc))
        with patch.object(main,"required_chats",return_value=["@Group"]),patch.object(main,"revoke_guest",AsyncMock()) as revoke:
            await main.referral_membership(change)
            revoke.assert_awaited_once_with(change.bot,2,change.date,"@Group")
            change.chat.username="other"
            await main.referral_membership(change)
            change.bot.get_chat_member.side_effect=TimeoutError
            with self.assertRaises(TimeoutError):
                await main.check_guest(change.bot,2)
            self.assertEqual(revoke.await_count,1)

    async def test_check_guest_requires_admin_and_original_chat(self):
        bot=AsyncMock()
        with patch.object(main,"required_chats",return_value=[-11]), patch.object(main,"revoke_guest",AsyncMock()) as revoke:
            await main.check_guest(bot,77,["-22"])
            bot.get_chat_member.assert_not_awaited()
            bot.get_chat_member.side_effect=[SimpleNamespace(status="left"),SimpleNamespace(status="member")]
            await main.check_guest(bot,77,["-11"])
            revoke.assert_not_awaited()
            bot.get_chat_member.side_effect=[SimpleNamespace(status="left"),SimpleNamespace(status="administrator")]
            await main.check_guest(bot,77,["-11"])
            revoke.assert_awaited_once()

    async def test_risk_decline_only_affects_credit(self):
        bot=AsyncMock()
        guest=main.Message(message_id=1,date=1,chat={"id":456,"type":"private"})
        from aiogram.types import CallbackQuery
        event=CallbackQuery(id="invite",from_user={"id":456,"first_name":"Guest","is_bot":False},
                            data="joinchk",chat_instance="shop",message=guest).as_(bot)
        self.db._req.return_value=0
        with patch.object(main,"db",self.db),patch.object(main,"invites_ready",return_value=True), \
                patch.object(main,"required_chats",return_value=["@demo"]),patch.object(main,"fj_missing",AsyncMock(return_value=[])):
            await main.invite_gate(event,event.from_user,{"tg_id":456,"invite_alias":"ABCDEF123456",
                "invite_owner":123,"balance":0,"total_spent":0,"captcha_ok":True})
            self.assertEqual(self.db._req.call_args.kwargs["body"]["p_chats"],["@demo"])
            bot.send_message.assert_awaited_once()
            self.assertEqual(bot.send_message.call_args.args[0],456)
            keyboard=bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard
            self.assertTrue(any(btn.callback_data=="shop" for row in keyboard for btn in row))
            self.assertFalse(any("USDT" in btn.text for row in keyboard for btn in row if btn.callback_data=="ref"))

    def test_referral_premium_emoji_and_fallback(self):
        slots = ("money", "gift", "pay", "group", "share", "star")
        icons = {slot: str(i) for i, slot in enumerate(slots, 100)}
        with patch.dict(main.EMO, icons, clear=True), patch.dict(main.CE, {"on": True}), patch.dict(main.T.FALLBACK):
            text = invites.program_text({"verified": 0, "version": 64}, 0, "https://t.me/store?start=ABC234")
            for slot, emoji_id in icons.items():
                self.assertIn(f'<tg-emoji emoji-id="{emoji_id}">{main.T.GLYPH[slot]}</tg-emoji>', text)
            main.CE["on"] = False
            plain = invites.program_text({"verified": 0, "version": 64}, 0, "https://t.me/store?start=ABC234")
            self.assertNotIn("<tg-emoji", plain)
            self.assertIn("⭐ <b>How to earn</b>", plain)

    async def test_v64_link_and_earning_steps(self):
        code = "H7J3PM"
        self.assertEqual(invites.start_code("/start "+code.lower()),code)
        self.assertEqual(invites.start_code("/start ref_c"+"a"*32),"c"+"a"*32)
        self.assertIsNone(invites.start_code("/start 123456"))
        self.db._req.return_value=[{"tg_id":123}]
        await invites.register(self.db,SimpleNamespace(id=19),code)
        self.assertEqual(self.db._req.await_args_list[0].kwargs["params"]["invite_short"],"eq."+code)
        cb = AsyncMock()
        cb.from_user.id = 123
        cb.bot.me.return_value = SimpleNamespace(username="store")
        user = {"invite_code":"c"+"a"*32,"invite_alias":"ABCDEF123456","bonus_credit":1}
        self.db._req.return_value={"version":64,"short_code":code,"verified":7,"product":{"name":"Plan"}}
        with patch.object(main,"db",self.db), patch.object(main,"show",AsyncMock()) as show, patch.object(main,"invites_ready",return_value=True):
            await main.cb_ref(cb,user)
        text,keys=show.call_args.args[1:3]
        link="https://t.me/store?start="+code
        self.assertIn(link,text)
        self.assertIn(link, [b.copy_text.text for row in keys.inline_keyboard for b in row if b.copy_text])
        self.assertNotIn(user["invite_alias"],text)
        for term in ("How to earn", "CAPTCHA", "USDT", "Active referrals"):
            self.assertIn(term,text)
        self.assertTrue(text.endswith("3. Once the invite passes our checks, your balance updates automatically."))
        for term in ("₹", "%", "How much bonus", "Plan", "unused credit", "Duplicate invites"):
            self.assertNotIn(term,text)

    async def test_checkout_preview(self):
        from decimal import Decimal
        user={"tg_id":1,"bonus_credit":"0.01","invite_short":None}
        self.db._req.return_value={"percent":3,"credit":"0.010000","product":{"key":"x","name":"X"}}
        note, used=await invites.checkout_preview(self.db,user,"x",Decimal("4"))
        self.assertIn("3%",note)
        self.assertIn("3.9900 USDT",note)
        self.assertEqual(used,Decimal("0.01"))
        note, used=await invites.checkout_preview(self.db,user,"other",Decimal("4"))
        self.assertEqual(used,0)
        self.assertIn("only to X",note)
        self.db._req.return_value["percent"]=0
        note, used=await invites.checkout_preview(self.db,user,"x",Decimal("1"))
        self.assertIn("above ₹100",note)
        self.assertEqual(used,0)
