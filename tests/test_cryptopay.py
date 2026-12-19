"""No production credentials, real invoices or wallet transfers."""
import asyncio
import json
import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx
import demo
import website
from cryptopay import CryptoPay
from aiohttp.test_utils import AioHTTPTestCase


class CryptoPayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = AsyncMock()
        self.credit = AsyncMock()
        self.pay = CryptoPay("dummy", self.db, self.credit)
        self.addAsyncCleanup(self.pay.http.aclose)
        self.row = dict(invoice_id="123", payment_ref="DPCTest", amount=Decimal("5.250000"))
        self.db._req.return_value = [self.row]
        self.invoice = dict(invoice_id=123, amount="5.25", asset="USDT", status="paid", payload="DPCTest")

    async def test_create_and_verify(self):
        def gateway(request):
            self.assertEqual(request.headers["Crypto-Pay-API-Token"], "dummy")
            body = json.loads(request.content)
            if request.url.path == "/api/createInvoice":
                self.assertEqual((body["asset"], body["amount"]), ("USDT", "5.25"))
                self.invoice["payload"] = body["payload"]
                self.row["payment_ref"] = body["payload"]
                data = dict(self.invoice, status="active", bot_invoice_url="https://t.me/CryptoBot?start=IVdemo")
            else:
                self.assertEqual(request.url.path, "/api/getInvoices")
                self.assertEqual(body["invoice_ids"], "123")
                data = {"items": [self.invoice, self.invoice]}
            return httpx.Response(200, json={"ok": True, "result": data})

        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway),
                                     base_url=self.pay.http.base_url, headers=self.pay.http.headers) as http:
            self.pay.http = http
            result = await self.pay.create(-1, Decimal("5.25"))
            row = self.db.create_deposit.await_args.args[0]
            self.assertEqual((row["tg_id"], row["method"], row["invoice_id"]), (-1, "cryptobot", "123"))
            self.assertEqual(row["payment_ref"], result["ref"])
            self.assertNotIn("dummy", str(result))
            self.credit.assert_not_awaited()
            await self.pay.reconcile()
            self.credit.assert_awaited_once_with(result["ref"], {"utr": "cryptobot:123"})

    async def test_mismatches_and_active_invoice_never_credit(self):
        for fields in ({"status":"active"}, {"invoice_id":234}, {"asset":"TON"}, {"amount":"5.24"},
                       {"payload":"another"}, {"amount":"5.250001"}, {"currency_type":"fiat"}):
            self.pay.call = AsyncMock(return_value={"items": [dict(self.invoice, **fields)]})
            await self.pay.reconcile()
        self.credit.assert_not_awaited()

    async def test_expiry_is_conditional(self):
        self.pay.call = AsyncMock(return_value={"items": [dict(self.invoice, status="expired")]})
        await self.pay.reconcile()
        change = self.db._req.await_args
        self.assertEqual(change.kwargs["params"]["credited"], "eq.false")
        self.assertEqual(change.kwargs["body"], {"status": "expired"})
        self.credit.assert_not_awaited()

    async def test_startup_verifies_token_before_enabling(self):
        self.assertFalse(self.pay.ready)
        self.pay.call = AsyncMock(return_value={"app_id": 123})
        self.pay.reconcile = AsyncMock(side_effect=asyncio.CancelledError)
        with self.assertRaises(asyncio.CancelledError):
            await self.pay.watch()
        self.pay.call.assert_awaited_once_with("getMe")
        self.assertTrue(self.pay.ready)

    async def test_invalid_invoice_not_saved(self):
        self.pay.call = AsyncMock(return_value=dict(self.invoice, status="active",
                                                   bot_invoice_url="https://example.invalid"))
        with self.assertRaises(ValueError):
            await self.pay.create(1, Decimal("5.25"))
        self.db.create_deposit.assert_not_awaited()

    async def test_recovery_after_timeout(self):
        self.pay.call = AsyncMock(side_effect=[httpx.ReadTimeout("timeout"), {"items":[self.invoice]}])
        with self.assertRaises(httpx.ReadTimeout):
            await self.pay.reconcile()
        self.credit.assert_not_awaited()
        await self.pay.reconcile()
        self.credit.assert_awaited_once_with("DPCTest", {"utr":"cryptobot:123"})


class WalletTests(AioHTTPTestCase):
    async def get_application(self):
        website._hits.clear()
        return demo.demo_app()

    async def test_wallet_access_limits_and_receipt(self):
        async def post(path, data):
            return await self.client.post("/w/api/" + path, json=data, headers={"X-W":"1"})

        self.assertEqual((await post("cryptobot", {"amount":"5"})).status, 401)
        self.assertEqual((await post("signup", {"name":"Buyer", "email":"pay@example.invalid",
                                                 "password":"sample-only"})).status, 200)
        self.assertEqual((await post("cryptobot", {"amount":"5"})).status, 503)
        gateway = AsyncMock()
        gateway.ready = False
        gateway.create.return_value = {"ref":"DPC1", "usd":"5", "url":"https://t.me/CryptoBot?start=IVdemo"}
        with patch.object(website.ctx, "cryptopay", gateway):
            self.assertFalse((await (await self.client.get("/w/api/config")).json())["cryptobot"])
            self.assertEqual((await post("cryptobot", {"amount":"5"})).status, 503)
            gateway.ready = True
            self.assertTrue((await (await self.client.get("/w/api/config")).json())["cryptobot"])
            for raw in ("-1", "NaN", "0", "999999", "5.0000001"):
                self.assertEqual((await post("cryptobot", {"amount":raw})).status, 422)
            r = await post("cryptobot", {"amount":"5", "uid":77})
            self.assertEqual(r.status, 200)
            gateway.create.assert_awaited_once_with(-1, Decimal("5"))
            row = dict(payment_ref="DPC1", tg_id=77, credited=False, method="cryptobot", status="waiting")
            website.ctx.db.deposits.append(row)
            url = "/w/api/deposit/DPC1"
            self.assertEqual((await self.client.get(url)).status, 404)
            row["tg_id"] = -1
            self.assertEqual((await (await self.client.get(url)).json())["status"], "waiting")
            row["credited"] = True
            result = await (await self.client.get(url)).json()
            self.assertEqual((result["status"], result["me"]["id"]), ("paid", -1))
