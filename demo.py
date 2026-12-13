"""Local, disposable storefront for design review and integration tests. Never deploy this entry point."""

import asyncio
import os
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

# Deliberately isolated from production. No supplier, database, mail or payment connections.
os.environ.update(
    BOT_TOKEN="demo",
    SUPABASE_URL="https://example.invalid",
    SUPABASE_KEY="demo",
    CUPPON_API_KEY="demo",
    WEB_SECRET=secrets.token_hex(32),
    SMTP_HOST="",
    SMTP_USER="",
    SMTP_PASS="",
    BOT_NAME="Cuppons Store",
    SUPPORT_USERNAME="",
    INR_PER_USD="90",
    WEB_DEV="1",
    PYTHON_DOTENV_DISABLED="1",
)
from aiohttp import web

import website as store
from db import DBError

SAMPLES = [
    ("Netflix Premium", "1 Month", "4.99"),
    ("Spotify Premium", "3 Months", "2.49"),
    ("ChatGPT Plus", "1 Month", "6.99"),
    ("YouTube Premium", "6 Months", "3.99"),
    ("Canva Pro", "1 Year", "2.99"),
    ("Google Gemini Pro", "1 Year", "8.49"),
    ("Telegram Premium", "3 Months", "10.99"),
    ("Crunchyroll Mega Fan", "1 Month", "1.75"),
    ("NordVPN Plus", "1 Year", "5.99"),
    ("Discord Nitro", "1 Month", "2.95"),
    ("Claude Pro", "1 Month", "8.99"),
    ("Apple Music", "3 Months", "3.50"),
    ("Steam Wallet", "", "5.00"),
    ("Notion Plus", "1 Year", "4.50"),
    ("Zoom Pro", "1 Month", "3.99"),
    ("Udemy Course", "", "1.99"),
    ("PlayStation Plus", "1 Month", "4.99"),
    ("Netflix Standard", "1 Month", "2.89"),
    ("Spotify Family", "6 Months", "4.99"),
    ("Adobe Creative Cloud", "1 Month", "9.95"),
    ("Duolingo Super", "1 Year", "5.25"),
    ("YouTube Music", "1 Month", "1.50"),
    ("Perplexity Pro", "1 Month", "5.49"),
    ("Twitch Turbo", "1 Month", "3.99"),
]


class DemoDB:
    def __init__(self):
        self.accounts, self.users, self.orders = [], {}, []

    async def _req(self, method, path, *, body=None, params=None):
        if method == "GET":
            rows = {"/web_accounts": self.accounts, "/orders": self.orders, "/deposits": []}[path]
            return [
                r
                for r in rows
                if all(
                    str(r[k]) == v[3:] for k, v in params.items() if isinstance(v, str) and v.startswith("eq.")
                )
            ]
        b = body
        if path == "/rpc/web_create_account":
            aid = len(self.accounts) + 1
            self.accounts.append(
                dict(id=aid, tg_id=-aid, email=b["p_email"], name=b["p_name"], pass_hash=b["p_hash"])
            )
            self.users[-aid] = dict(
                tg_id=-aid, first_name=b["p_name"], balance=Decimal(50), total_spent=Decimal(0)
            )
            return aid
        if path == "/rpc/web_reserve_order":
            uid, held = b["p_uid"], b["p_held"]
            if self.users[uid]["balance"] < held:
                raise DBError("insufficient_balance")
            self.users[uid]["balance"] -= held
            row = dict(
                order_id=b["p_id"],
                tg_id=uid,
                product_key=b["p_key"],
                product_name=b["p_name"],
                quantity=b["p_qty"],
                held=held,
                status="pending",
                idem_key=b["p_idem"],
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            self.orders.insert(0, row)
            return dict(created=True, order=row)
        if path == "/rpc/web_finish_order":
            row = next(r for r in self.orders if r["order_id"] == b["p_id"])
            user = self.users[row["tg_id"]]
            if row["status"] != "pending":
                return dict(changed=False, order=row, balance=user["balance"])
            row.update(status=b["p_status"], charged=b.get("p_charge"), items=b.get("p_items"))
            if row["status"] != "review":
                user["balance"] += row["held"] - (row["charged"] or 0)
                user["total_spent"] += row["charged"] or 0
            return dict(changed=True, order=row, balance=user["balance"])
        raise ValueError(path)

    async def list_orders(self, uid, limit, offset):
        return [r for r in self.orders if r["tg_id"] == uid][offset : offset + limit]

    async def get_user(self, uid):
        return self.users.get(uid)


async def products(force=False):
    return {
        str(i): dict(
            key=str(i),
            name=f"{name} {duration}".strip(),
            price=Decimal(cost),
            stock=0 if i in (13, 17) else 12 + i,
            max=5,
            raw={"description": "Sample plan for checkout testing. No real product will be delivered."},
        )
        for i, (name, duration, cost) in enumerate(SAMPLES)
    }


async def purchase(key, qty, idem):
    p = (await products())[key]
    return {
        "order": {
            "items": [f"DEMO-{secrets.token_hex(4)}" for _ in range(qty)],
            "total_usdt": p["price"] * qty,
            "order_id": "demo",
        }
    }


async def noop(*args, **kwargs):
    pass


def demo_app():
    app = web.Application()
    store._meta["username"] = ""
    store.setup(
        app,
        db=DemoDB(),
        supplier=SimpleNamespace(purchase=purchase),
        get_products=products,
        markup=lambda amount, key: amount,
        qty_limit=lambda p: min(p["stock"], p["max"]),
        item_text=str,
        feed_purchase=noop,
        notify_admins=noop,
        spawn=asyncio.create_task,
        demo=True,
        rzp_enabled=lambda: False,
    )
    return app


if __name__ == "__main__":
    web.run_app(demo_app(), host="127.0.0.1", port=3000)
