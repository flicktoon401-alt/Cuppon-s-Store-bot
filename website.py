"""v47 website: premium storefront served by the bot's own web server.

Same wallet, same prices, same supplier stock as the Telegram bot.
  /                     the website (web/index.html)
  /w/api/*              JSON API used by the page
  /w/logo/<id>          product logo (admin photo -> supplier image -> ./logos -> premium-emoji sticker)

Login:  email first (existing -> password, new -> name + password, optional email OTP when SMTP_* is set)
        |  "Continue with Telegram": website gives a one-time link, the user confirms in the bot (no BotFather domain setup needed)
        |  (legacy) Telegram Login Widget / Mini App initData still verified
Wallet: email accounts get a private wallet row in `users` with a NEGATIVE id (-web_accounts.id). Linking Telegram moves it.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import smtplib
import time
import uuid
from collections import defaultdict, deque
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl

import httpx
from aiohttp import web

import config as C
import theme as T
from cupponhub import APIError
from db import DBError
from fmt import RATE

log = logging.getLogger("website")
SIX = Decimal("0.000001")
INDEX = Path(__file__).parent / "web" / "index.html"
SESSION_DAYS = 30
ctx = SimpleNamespace(db=None, supplier=None, get_products=None, markup=None, qty_limit=None, item_text=None, notify_admins=None,
                      is_admin=lambda uid: False, bot=None, feed_purchase=None, rzp=None, rzp_enabled=lambda: False,
                      rzp_verify=None, deliver=None, spawn=None)
_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
_hits: dict[str, deque] = defaultdict(deque)
_pending: dict[str, dict] = {}          # email -> signup waiting for its OTP code
_tgl: dict[str, dict] = {}              # one-time Telegram login links: token -> {exp, mode, acc, state, u}
_logo_cache: dict[str, tuple] = {}      # logo id -> (expires, bytes|None, content_type)
_meta = {"username": None, "http": None}


def enabled() -> bool:
    return os.getenv("WEBSITE_ENABLED", "1").strip() not in ("0", "false", "False", "off") and bool(INDEX.exists())


def site_url() -> str:
    """HTTPS address of the website (used for the bot's Open Website button). WEBSITE_URL overrides the server URL (custom domain)."""
    return (os.getenv("WEBSITE_URL", "").strip() or C.BASE_URL).rstrip("/")


class WErr(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


# ───────────────────────── small helpers ─────────────────────────
def _ip(request) -> str:
    return (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote or "?")


def _limit(key: str, n: int, per: int):
    now, q = time.time(), _hits[key]
    while q and q[0] < now - per:
        q.popleft()
    if len(q) >= n:
        raise WErr(429, "Too many attempts. Please wait a few minutes and try again.")
    q.append(now)


def _secret() -> bytes:
    return (os.getenv("WEB_SECRET", "").strip() or hashlib.sha256(("web|" + C.BOT_TOKEN).encode()).hexdigest()).encode()


def _sign(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    return f"{raw}.{hmac.new(_secret(), raw.encode(), hashlib.sha256).hexdigest()[:40]}"


def _unsign(tok: str | None) -> dict | None:
    try:
        raw, mac = (tok or "").split(".")
        good = hmac.new(_secret(), raw.encode(), hashlib.sha256).hexdigest()[:40]
        if not hmac.compare_digest(good, mac):
            return None
        d = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        return d if d.get("e", 0) > time.time() else None
    except Exception:
        return None


def _json(data: dict, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})


async def _body(request) -> dict:
    try:
        d = await request.json()
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _inr(usd) -> Decimal:
    return (Decimal(str(usd)) * RATE["inr"]).quantize(Decimal("0.01"), rounding=ROUND_UP)


def _inr_floor(usd) -> Decimal:
    return (Decimal(str(usd)) * RATE["inr"]).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def _num(d) -> float:
    return float(Decimal(str(d)))


# ───────────────────────── passwords / email ─────────────────────────
def _hash_pw(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"s1${salt.hex()}${h.hex()}"


def _check_pw(pw: str, stored: str) -> bool:
    try:
        _v, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


def smtp_ready() -> bool:
    return all(os.getenv(k, "").strip() for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS"))


def _send_mail(to: str, subject: str, text: str):
    msg = EmailMessage()
    msg["Subject"], msg["To"] = subject, to
    msg["From"] = os.getenv("SMTP_FROM", "").strip() or os.getenv("SMTP_USER")
    msg.set_content(text)
    host, port = os.getenv("SMTP_HOST"), int(os.getenv("SMTP_PORT", "465"))
    if port == 465:
        s = smtplib.SMTP_SSL(host, port, timeout=20)
    else:
        s = smtplib.SMTP(host, port, timeout=20)
        s.starttls()
    with s:
        s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASS"))
        s.send_message(msg)


_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[A-Za-z]{2,}$")


def _email(v) -> str:
    e = str(v or "").strip().lower()
    if not _EMAIL.match(e) or len(e) > 150:
        raise WErr(422, "Enter a valid email address.")
    return e


def _pw(v) -> str:
    p = str(v or "")
    if len(p) < 8 or len(p) > 72:
        raise WErr(422, "Password must be 8 to 72 characters.")
    return p


def _name(v) -> str:
    n = re.sub(r"\s+", " ", str(v or "")).strip()[:40]
    if not n:
        raise WErr(422, "Enter your name.")
    return n


# ───────────────────────── accounts / sessions ─────────────────────────
async def _find_acc(email: str):
    rows = await ctx.db._req("GET", "/web_accounts", params={"email": f"eq.{email}", "limit": 1})
    return rows[0] if rows else None


async def _make_acc(email: str, name: str, pass_hash: str) -> dict:
    try:
        rows = await ctx.db._req("POST", "/web_accounts", body={"email": email, "name": name, "pass_hash": pass_hash}, prefer="return=representation")
    except DBError as e:
        if "23505" in str(e):
            raise WErr(409, "An account with this email already exists. Sign in instead.")
        raise
    acc = rows[0]
    uid = -int(acc["id"])
    await ctx.db.upsert_user(uid, None, name)
    await ctx.db._req("PATCH", "/web_accounts", params={"id": f"eq.{acc['id']}"}, body={"tg_id": uid})
    acc["tg_id"] = uid
    return acc


def _session(request, kind: str, ident: int, data: dict | None = None) -> web.Response:
    resp = _json({"ok": True, **(data or {})})
    https = request.headers.get("X-Forwarded-Proto", request.scheme) == "https"
    tok = _sign({"k": kind, "i": ident, "e": int(time.time()) + SESSION_DAYS * 86400})
    resp.set_cookie("cs", tok, max_age=SESSION_DAYS * 86400, httponly=True, samesite="Lax", secure=https, path="/")
    return resp


async def _me(request, required: bool = True):
    s = _unsign(request.cookies.get("cs"))
    me = None
    if s:
        acc = None
        if s["k"] == "t":
            uid = int(s["i"])
        else:
            rows = await ctx.db._req("GET", "/web_accounts", params={"id": f"eq.{int(s['i'])}", "limit": 1})
            acc = rows[0] if rows else None
            uid = acc["tg_id"] if acc else None
        if uid is not None:
            u = await ctx.db.get_user(uid)
            if u and not u.get("is_banned"):
                me = {"uid": uid, "user": u, "acc": acc}
    if required and not me:
        raise WErr(401, "Please sign in to continue.", login=True)
    return me


def _me_json(me: dict) -> dict:
    u, acc = me["user"], me["acc"]
    bal = Decimal(str(u.get("balance") or 0))
    return {"name": (acc or {}).get("name") or u.get("first_name") or u.get("username") or "Customer", "email": (acc or {}).get("email"),
            "telegram": me["uid"] > 0, "username": u.get("username"), "id": me["uid"],
            "balance_usd": _num(bal), "balance_inr": _num(_inr_floor(bal)), "spent_usd": _num(u.get("total_spent") or 0)}


# ───────────────────────── Telegram verification ─────────────────────────
def _tg_fresh(auth_date) -> bool:
    try:
        return time.time() - int(auth_date) < 86400
    except Exception:
        return False


def verify_widget(d: dict) -> dict | None:
    """Telegram Login Widget payload -> user dict, or None."""
    d = {k: str(v) for k, v in d.items() if v is not None}
    h = d.pop("hash", "")
    s = "\n".join(f"{k}={d[k]}" for k in sorted(d))
    calc = hmac.new(hashlib.sha256(C.BOT_TOKEN.encode()).digest(), s.encode(), hashlib.sha256).hexdigest()
    if not h or not hmac.compare_digest(calc, h) or not _tg_fresh(d.get("auth_date")):
        return None
    try:
        return {"id": int(d["id"]), "first_name": d.get("first_name"), "username": d.get("username")}
    except Exception:
        return None


def verify_webapp(init_data: str) -> dict | None:
    """Telegram Mini App initData -> user dict, or None."""
    pairs = dict(parse_qsl(init_data or "", keep_blank_values=True))
    h = pairs.pop("hash", "")
    s = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    key = hmac.new(b"WebAppData", C.BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not h or not hmac.compare_digest(hmac.new(key, s.encode(), hashlib.sha256).hexdigest(), h) or not _tg_fresh(pairs.get("auth_date")):
        return None
    try:
        u = json.loads(pairs["user"])
        return {"id": int(u["id"]), "first_name": u.get("first_name"), "username": u.get("username")}
    except Exception:
        return None


async def _tg_user(u: dict) -> dict:
    row = await ctx.db.upsert_user(u["id"], u.get("username"), u.get("first_name"))
    if row.get("is_banned"):
        raise WErr(403, "This account is blocked. Contact support.")
    return row


# ───────────────────────── catalog ─────────────────────────
def _pub(p: dict) -> dict:
    unit = ctx.markup(p["price"], p["key"])
    raw = p.get("raw") or {}
    desc = next((str(raw[k]).strip()[:220] for k in ("description", "short_description", "desc") if isinstance(raw.get(k), str) and raw[k].strip()), "")
    return {"key": p["key"], "id": T.pkh(p["key"]), "name": T.nice(p["name"]), "category": T.category_of(p), "desc": desc,
            "usd": _num(unit), "inr": _num(_inr(unit)), "stock": max(int(p["stock"]), 0), "max": int(ctx.qty_limit(p))}


async def h_config(request):
    if _meta["username"] is None:
        with suppress(Exception):
            _meta["username"] = (await ctx.bot.get_me()).username or ""
    me = await _me(request, required=False)
    return _json({"ok": True, "name": C.BOT_NAME, "bot": _meta["username"] or "", "support": C.SUPPORT_USERNAME, "channel": C.JOIN_LINK,
                  "rate": _num(RATE["inr"]), "topup": bool(ctx.rzp_enabled()), "min_inr": _num(C.MIN_DEPOSIT_INR), "max_inr": _num(C.MAX_DEPOSIT_INR),
                  "otp": smtp_ready(), "maintenance": bool(C.MAINTENANCE), "me": _me_json(me) if me else None})


async def h_products(request):
    try:
        prods = await ctx.get_products()
    except Exception:
        raise WErr(503, "The catalog is temporarily unavailable. Please try again shortly.")
    items = sorted((_pub(p) for p in prods.values()), key=lambda x: (x["stock"] <= 0, x["category"].lower(), x["name"].lower()))
    resp = _json({"ok": True, "products": items})
    resp.enable_compression()
    return resp


# ───────────────────────── logos ─────────────────────────
async def _http() -> httpx.AsyncClient:
    if not _meta["http"]:
        _meta["http"] = httpx.AsyncClient(timeout=10.0, follow_redirects=True)
    return _meta["http"]


_CT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml"}


async def _tg_file(file_id: str):
    f = await ctx.bot.get_file(file_id)
    buf = await ctx.bot.download_file(f.file_path)
    return buf.read(), _CT.get(Path(f.file_path or "").suffix.lower(), "image/jpeg")


async def _fetch_logo(p: dict):
    src = T.logo_src(p)
    try:
        if src is not None:
            if hasattr(src, "path"):
                path = Path(src.path)
                return path.read_bytes(), _CT.get(path.suffix.lower(), "image/png")
            if isinstance(src, str) and src.startswith("https://"):
                r = await (await _http()).get(src)
                ct = r.headers.get("content-type", "").split(";")[0]
                if r.status_code == 200 and ct.startswith("image/") and len(r.content) < 3_000_000:
                    return r.content, ct
            elif isinstance(src, str):
                return await _tg_file(src)
    except Exception:
        log.warning("logo source failed for %s", p.get("key"), exc_info=True)
    bid = T.brand_id(p)
    if bid:
        try:
            st = (await ctx.bot.get_custom_emoji_stickers([bid]))[0]
            fid = st.thumbnail.file_id if ((st.is_animated or st.is_video) and st.thumbnail) else st.file_id
            data, _ct = await _tg_file(fid)
            return data, "image/webp"
        except Exception:
            log.warning("emoji logo failed for %s", p.get("key"), exc_info=True)
    return None


async def h_logo(request):
    h = request.match_info["h"][:16]
    hit = _logo_cache.get(h)
    if not hit or hit[0] < time.time():
        prods = await ctx.get_products()
        p = next((x for x in prods.values() if T.pkh(x["key"]) == h), None)
        if not p:
            raise web.HTTPNotFound()
        got = await _fetch_logo(p)
        if len(_logo_cache) > 400:
            _logo_cache.clear()
        hit = _logo_cache[h] = (time.time() + (6 * 3600 if got else 600), got[0] if got else None, got[1] if got else "")
    if not hit[1]:
        raise web.HTTPNotFound()
    return web.Response(body=hit[1], content_type=hit[2], headers={"Cache-Control": "public, max-age=86400, stale-while-revalidate=604800"})


# ───────────────────────── auth endpoints ─────────────────────────
async def h_signup(request):
    _limit(f"su:{_ip(request)}", 6, 600)
    b = await _body(request)
    email, name, pw = _email(b.get("email")), _name(b.get("name")), _pw(b.get("password"))
    if await _find_acc(email):
        raise WErr(409, "An account with this email already exists. Sign in instead.")
    ph = await asyncio.to_thread(_hash_pw, pw)
    if smtp_ready():
        code = f"{secrets.randbelow(10 ** 6):06d}"
        _pending[email] = {"name": name, "ph": ph, "code": hashlib.sha256(code.encode()).hexdigest(), "exp": time.time() + 600, "tries": 0}
        try:
            await asyncio.to_thread(_send_mail, email, f"{C.BOT_NAME}: your verification code", f"Your {C.BOT_NAME} verification code is {code}\nIt is valid for 10 minutes. If this was not you, ignore this email.")
        except Exception:
            log.exception("OTP email failed")
            _pending.pop(email, None)
            raise WErr(503, "We could not send the verification email. Please try again later.")
        return _json({"ok": True, "verify": True})
    acc = await _make_acc(email, name, ph)
    return _session(request, "a", acc["id"], {"me": True})


async def h_verify(request):
    _limit(f"vf:{_ip(request)}", 12, 600)
    b = await _body(request)
    email = _email(b.get("email"))
    pend = _pending.get(email)
    if not pend or pend["exp"] < time.time():
        raise WErr(410, "The code expired. Create your account again.")
    pend["tries"] += 1
    if pend["tries"] > 5:
        _pending.pop(email, None)
        raise WErr(429, "Too many wrong codes. Create your account again.")
    if not hmac.compare_digest(pend["code"], hashlib.sha256(str(b.get("code", "")).strip().encode()).hexdigest()):
        raise WErr(422, "That code is not correct.")
    _pending.pop(email, None)
    acc = await _make_acc(email, pend["name"], pend["ph"])
    return _session(request, "a", acc["id"], {"me": True})


async def h_login(request):
    ip = _ip(request)
    b = await _body(request)
    email = _email(b.get("email"))
    _limit(f"li:{ip}", 12, 600)
    _limit(f"le:{email}", 8, 600)
    acc = await _find_acc(email)
    ok = bool(acc) and await asyncio.to_thread(_check_pw, str(b.get("password") or ""), acc["pass_hash"])
    if not ok:
        raise WErr(401, "Wrong email or password.")
    u = await ctx.db.get_user(acc["tg_id"])
    if u and u.get("is_banned"):
        raise WErr(403, "This account is blocked. Contact support.")
    return _session(request, "a", acc["id"], {"me": True})


async def h_tg_login(request):
    _limit(f"tg:{_ip(request)}", 20, 600)
    b = await _body(request)
    u = verify_webapp(b["init_data"]) if b.get("init_data") else verify_widget(b.get("user") or {})
    if not u:
        raise WErr(401, "Telegram login could not be verified. Please try again.")
    await _tg_user(u)
    return _session(request, "t", u["id"], {"me": True})


async def _do_link(me: dict, u: dict):
    """Email account -> attach a real Telegram account. The wallet, orders and deposits move to the Telegram id."""
    if not me["acc"]:
        raise WErr(400, "Your session is already a Telegram account.")
    if me["uid"] > 0:
        raise WErr(409, "Telegram is already connected.")
    taken = await ctx.db._req("GET", "/web_accounts", params={"tg_id": f"eq.{u['id']}", "limit": 1})
    if taken:
        raise WErr(409, "That Telegram account is already linked to another email.")
    await _tg_user(u)
    old, new = me["uid"], u["id"]
    bal, spent = Decimal(str(me["user"].get("balance") or 0)), Decimal(str(me["user"].get("total_spent") or 0))
    async with _locks[old]:
        if bal > 0:
            await ctx.db.adjust_balance(old, -bal)
            await ctx.db.adjust_balance(new, bal, spent)
        for table in ("orders", "deposits"):
            await ctx.db._req("PATCH", f"/{table}", params={"tg_id": f"eq.{old}"}, body={"tg_id": new})
        await ctx.db._req("PATCH", "/web_accounts", params={"id": f"eq.{me['acc']['id']}"}, body={"tg_id": new})
    log.info("web account %s linked to telegram %s (moved $%s)", me["acc"]["id"], new, bal)


async def h_link_tg(request):
    me = await _me(request)
    b = await _body(request)
    u = verify_webapp(b["init_data"]) if b.get("init_data") else verify_widget(b.get("user") or {})
    if not u:
        raise WErr(401, "Telegram login could not be verified. Please try again.")
    await _do_link(me, u)
    return _json({"ok": True})


# ───────────────────────── "Continue with Telegram" (one-time link confirmed inside the bot) ─────────────────────────
async def h_auth_check(request):
    """Email-first sign in: tells the page whether to ask for a password (existing) or for name + password (new)."""
    _limit(f"ck:{_ip(request)}", 25, 600)
    b = await _body(request)
    email = _email(b.get("email"))
    return _json({"ok": True, "exists": bool(await _find_acc(email)), "otp": smtp_ready()})


async def _bot_username() -> str:
    if not _meta["username"]:
        with suppress(Exception):
            _meta["username"] = (await ctx.bot.get_me()).username or ""
    return _meta["username"] or ""


async def h_tg_start(request):
    _limit(f"ts:{_ip(request)}", 15, 600)
    b = await _body(request)
    mode, acc_id = ("link" if b.get("mode") == "link" else "login"), None
    if mode == "link":
        me = await _me(request)
        if not me["acc"] or me["uid"] > 0:
            raise WErr(400, "Telegram is already connected.")
        acc_id = me["acc"]["id"]
    bot = await _bot_username()
    if not bot:
        raise WErr(503, "Telegram sign-in is not available right now. Use email instead.")
    now = time.time()
    for k in [k for k, v in _tgl.items() if v["exp"] < now]:
        _tgl.pop(k, None)
    if len(_tgl) > 5000:
        raise WErr(429, "Too many sign-in requests. Please try again in a minute.")
    tok = secrets.token_hex(12)
    _tgl[tok] = {"exp": now + 300, "mode": mode, "acc": acc_id, "state": "wait", "u": None}
    return _json({"ok": True, "token": tok, "url": f"https://t.me/{bot}?start=wl_{tok}", "app": f"tg://resolve?domain={bot}&start=wl_{tok}", "expires_in": 300})


def tg_peek(token: str):
    """Used by the bot: 'login' / 'link' when the token is valid and waiting, else None."""
    d = _tgl.get(token)
    return d["mode"] if d and d["exp"] > time.time() and d["state"] == "wait" else None


def tg_decide(token: str, user, ok: bool) -> bool:
    """Used by the bot when the user taps Yes / Cancel."""
    d = _tgl.get(token)
    if not d or d["exp"] < time.time() or d["state"] != "wait":
        return False
    d["state"] = "ok" if ok else "denied"
    if ok:
        d["u"] = {"id": int(user.id), "first_name": user.first_name, "username": user.username}
    return True


async def h_tg_poll(request):
    _limit(f"tp:{_ip(request)}", 300, 600)
    b = await _body(request)
    tok = str(b.get("token") or "")
    d = _tgl.get(tok)
    if not d or d["exp"] < time.time():
        _tgl.pop(tok, None)
        return _json({"ok": True, "status": "expired"})
    if d["state"] == "denied":
        _tgl.pop(tok, None)
        return _json({"ok": True, "status": "denied"})
    if d["state"] != "ok":
        return _json({"ok": True, "status": "pending"})
    _tgl.pop(tok, None)
    u = d["u"]
    if d["mode"] == "link":
        me = await _me(request)
        if not me["acc"] or me["acc"]["id"] != d["acc"]:
            raise WErr(403, "Your session changed. Please try connecting Telegram again.")
        await _do_link(me, u)
        return _json({"ok": True, "status": "done", "linked": True})
    await _tg_user(u)
    return _session(request, "t", u["id"], {"status": "done", "me": True})


async def h_logout(request):
    resp = _json({"ok": True})
    resp.del_cookie("cs", path="/")
    return resp


async def h_me(request):
    me = await _me(request)
    return _json({"ok": True, "me": _me_json(me)})


# ───────────────────────── orders / purchase ─────────────────────────
def _order_json(row: dict) -> dict:
    st = {"completed": "completed", "failed": "failed"}.get(row.get("status"), "processing")
    paid = row["charged"] if (st == "completed" and row.get("charged") is not None) else (row.get("held") or 0)
    out = {"order_id": row["order_id"], "name": T.nice(row.get("product_name") or row.get("product_key") or ""), "key": row.get("product_key"),
           "id": T.pkh(row.get("product_key") or ""), "quantity": int(row.get("quantity") or 0), "status": st,
           "usd": _num(paid), "inr": _num(_inr(paid)), "created_at": row.get("created_at")}
    if st == "completed":
        out["items"] = [ctx.item_text(i) for i in (row.get("items") or [])]
    return out


async def h_orders(request):
    me = await _me(request)
    rows = await ctx.db.list_orders(me["uid"], 40, 0)
    return _json({"ok": True, "orders": [_order_json(r) for r in rows]})


async def h_buy(request):
    me = await _me(request)
    uid = me["uid"]
    if C.MAINTENANCE and not ctx.is_admin(uid):
        raise WErr(503, "The store is under maintenance. Please try again soon.")
    _limit(f"buy:{uid}", 20, 60)
    b = await _body(request)
    key, qty, ref = b.get("product"), b.get("quantity", 1), str(b.get("ref") or uuid.uuid4().hex)
    if not isinstance(key, str) or isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
        raise WErr(422, "Invalid product or quantity.")
    if not re.fullmatch(r"[A-Za-z0-9_.:\-]{1,64}", ref):
        raise WErr(422, "Invalid request reference.")
    idem = f"web-{uid}-{ref}"
    old = await ctx.db._req("GET", "/orders", params={"idem_key": f"eq.{idem}"})
    if old:  # a retry of the same request: same answer, nothing is charged twice
        return _json({"ok": True, "order": _order_json(old[0]), "balance_usd": _num((await ctx.db.get_user(uid))["balance"])})
    lock = _locks[uid]
    if lock.locked():
        raise WErr(429, "Your previous order is still processing. Please wait a moment.")
    async with lock:
        return await _buy_locked(me, key, qty, idem)


async def _buy_locked(me: dict, key: str, qty: int, idem: str):
    uid, user = me["uid"], me["user"]
    try:
        p = (await ctx.get_products(force=True)).get(key)
    except Exception:
        raise WErr(503, "The catalog is temporarily unavailable. Please try again shortly.")
    if not p:
        raise WErr(404, "This product is no longer available.")
    if p["stock"] <= 0:
        raise WErr(409, "This product is out of stock.")
    if qty > ctx.qty_limit(p):
        raise WErr(409, f"Only {ctx.qty_limit(p)} available per order right now.")
    held = ctx.markup(p["price"] * qty, key)
    try:
        await ctx.db.adjust_balance(uid, -held)
    except DBError as e:
        if "insufficient_balance" in str(e):
            bal = (await ctx.db.get_user(uid) or {}).get("balance") or 0
            raise WErr(402, "Not enough wallet balance. Add funds to continue.", need_usd=_num(held), balance_usd=_num(bal), need_inr=_num(_inr(held)))
        log.exception("web hold failed")
        raise WErr(500, "Could not reserve the amount. Nothing was charged.")
    order_id = f"WB{datetime.now(timezone.utc):%y%m%d}{uuid.uuid4().hex[:8].upper()}"
    try:
        await ctx.db.create_order({"order_id": order_id, "tg_id": uid, "product_key": key, "product_name": p["name"], "quantity": qty,
                                   "held": held, "idem_key": idem, "status": "pending"})
    except Exception:
        log.exception("web create_order failed")
        await ctx.db.adjust_balance(uid, held)
        raise WErr(500, "Could not create the order. Nothing was charged.")
    try:
        res = await ctx.supplier.purchase(key, qty, idem)
    except APIError as e:
        await ctx.db.adjust_balance(uid, held)
        await ctx.db.update_order(order_id, {"status": "failed", "error": f"{e.status}:{e.code}"})
        if e.status in (401, 402, 0) or e.status >= 500:
            await ctx.notify_admins(ctx.bot, f"<b>Website: supplier problem</b>\nHTTP {e.status} <code>{e.code}</code>\nOrder {order_id} was refunded to user {uid}.")
        raise WErr(409 if e.status == 409 else 503, "Stock changed or the supplier is busy. Nothing was charged. Please try again.")
    except Exception as e:  # uncertain result: never refund blindly
        log.exception("web purchase uncertain")
        await ctx.db.update_order(order_id, {"status": "review", "error": repr(e)[:300]})
        await ctx.notify_admins(ctx.bot, f"<b>Website order needs manual review</b>\n<code>{order_id}</code>\nUser <code>{uid}</code> · held ${held}\nIdempotency key <code>{idem}</code>\nCheck the supplier panel, then fix the balance manually.")
        return _json({"ok": True, "order": {"order_id": order_id, "name": T.nice(p["name"]), "quantity": qty, "status": "processing", "usd": _num(held), "inr": _num(_inr(held))}}, 202)
    o = res["order"]
    items, cost = o.get("items", []), Decimal(str(o["total_usdt"]))
    charged = min(ctx.markup(cost, key), held)
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        await ctx.db.update_order(order_id, {"status": "completed", "items": items, "cost_usdt": cost, "charged": charged,
                                             "api_order_id": o.get("order_id"), "completed_at": now_iso})
    except Exception:
        log.exception("web update_order failed after success")
        await ctx.notify_admins(ctx.bot, f"Website: DB update failed after supplier success. Order {order_id}, supplier order {o.get('order_id')}")
    new_bal = None
    try:
        new_bal = await ctx.db.adjust_balance(uid, held - charged, charged)
    except Exception:
        log.exception("web settle failed")
        await ctx.notify_admins(ctx.bot, f"Website: settlement failed for {order_id} (user {uid}, refund ${held - charged}, charge ${charged}).")
    ref_id = user.get("referred_by")
    if ref_id and new_bal is not None:
        com = ((charged - cost) * C.REFERRAL_PERCENT / 100).quantize(SIX, rounding=ROUND_DOWN)
        if com > 0:
            with suppress(Exception):
                await ctx.db.add_referral(ref_id, com)
                await ctx.bot.send_message(ref_id, f"Referral bonus: +${com.normalize():f} added to your wallet.")
    name = user.get("first_name") or user.get("username") or "User"
    ctx.spawn(ctx.feed_purchase(name, p, qty, charged))
    if uid > 0:  # Telegram-linked: the bot also sends the delivery to the chat
        async def _tg():
            with suppress(Exception):
                await ctx.deliver(ctx.bot, uid, order_id, p["name"], items, key=p["key"])
        ctx.spawn(_tg())
    row = {"order_id": order_id, "product_key": key, "product_name": p["name"], "quantity": qty, "status": "completed", "charged": charged,
           "items": items, "created_at": now_iso}
    return _json({"ok": True, "order": _order_json(row), "balance_usd": _num(new_bal) if new_bal is not None else None,
                  "balance_inr": _num(_inr_floor(new_bal)) if new_bal is not None else None})


# ───────────────────────── wallet top-up (Razorpay UPI QR) ─────────────────────────
async def h_deposit(request):
    me = await _me(request)
    uid = me["uid"]
    if not ctx.rzp_enabled():
        raise WErr(503, "Online top-up is not available right now. Contact support.")
    _limit(f"dep:{uid}", 6, 600)
    b = await _body(request)
    try:
        inr = Decimal(str(b.get("inr"))).quantize(Decimal("1"))
    except Exception:
        raise WErr(422, "Enter a valid amount.")
    if not (C.MIN_DEPOSIT_INR <= inr <= C.MAX_DEPOSIT_INR):
        raise WErr(422, f"Amount must be between ₹{C.MIN_DEPOSIT_INR:,.0f} and ₹{C.MAX_DEPOSIT_INR:,.0f}.")
    await ctx.db.expire_upi()
    ref = f"DP{datetime.now(timezone.utc):%y%m%d}{uuid.uuid4().hex[:10].upper()}"
    usd = (inr / RATE["inr"]).quantize(SIX)
    expires = time.time() + C.RAZORPAY_EXPIRY_MIN * 60
    await ctx.db.create_deposit({"payment_ref": ref, "tg_id": uid, "method": "razorpay", "status": "creating", "inr_amount": inr, "amount": usd,
                                 "expires_at": datetime.fromtimestamp(expires, timezone.utc).isoformat()})
    try:
        qr = await ctx.rzp.create_qr(inr, ref, C.BOT_NAME, f"Wallet top-up {uid}", expires, {"tg_id": str(uid), "src": "web"})
    except Exception:
        log.exception("web razorpay QR failed")
        await ctx.db.update_deposit(ref, {"status": "failed"})
        raise WErr(502, "Could not create the payment QR. Please try again.")
    await ctx.db.update_deposit(ref, {"status": "waiting", "invoice_id": qr["id"], "invoice_url": qr.get("image_url")})
    return _json({"ok": True, "ref": ref, "image": qr.get("image_url"), "inr": _num(inr), "usd": _num(usd), "expires_in": C.RAZORPAY_EXPIRY_MIN * 60})


async def h_deposit_status(request):
    me = await _me(request)
    d = await ctx.db.get_deposit(request.match_info["ref"])
    if not d or d["tg_id"] != me["uid"]:
        raise WErr(404, "Payment not found.")
    status = "paid" if d["credited"] else ("closed" if d["status"] in ("cancelled", "expired", "failed") else "waiting")
    if status == "waiting":
        with suppress(Exception):
            if await ctx.rzp_verify(ctx.bot, d["payment_ref"], d):
                status = "paid"
    out = {"ok": True, "status": status}
    if status == "paid":
        out["me"] = _me_json(await _me(request))
    return _json(out)


# ───────────────────────── page + wiring ─────────────────────────
_page: dict = {"html": None}


async def h_index(request):
    if _page["html"] is None or os.getenv("WEB_DEV") == "1":
        _page["html"] = INDEX.read_text(encoding="utf-8")
    resp = web.Response(text=_page["html"], content_type="text/html", headers={"Cache-Control": "no-cache"})
    resp.enable_compression()
    return resp


@web.middleware
async def _mw(request: web.Request, handler):
    if request.method == "POST" and request.path.startswith("/w/api/") and request.headers.get("X-W") != "1":
        return _json({"ok": False, "error": "Bad request."}, 400)
    try:
        resp = await handler(request)
    except WErr as e:
        return _json({"ok": False, "error": e.message, **e.extra}, e.status)
    except web.HTTPException:
        raise
    except Exception:
        log.exception("website error on %s", request.path)
        return _json({"ok": False, "error": "Something went wrong. Please try again."}, 500)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org")
    return resp


def setup(app: web.Application, **deps):
    for k, v in deps.items():
        setattr(ctx, k, v)
    sub = web.Application(middlewares=[_mw])
    r = sub.router
    r.add_get("/config", h_config)
    r.add_get("/products", h_products)
    r.add_get("/me", h_me)
    r.add_get("/orders", h_orders)
    r.add_get("/deposit/{ref}", h_deposit_status)
    for path, h in (("/auth/check", h_auth_check), ("/tg/start", h_tg_start), ("/tg/poll", h_tg_poll), ("/signup", h_signup), ("/verify", h_verify), ("/login", h_login), ("/tg-login", h_tg_login), ("/link-telegram", h_link_tg),
                    ("/logout", h_logout), ("/buy", h_buy), ("/deposit", h_deposit)):
        r.add_post(path, h)
    app.add_subapp("/w/api", sub)
    app.router.add_get("/w/logo/{h}", h_logo)
    app.router.add_get("/", h_index)
    app.router.add_get("/health", lambda _r: web.Response(text="ok"))
    log.info("website enabled at %s/ (email OTP: %s)", site_url() or "<set WEBHOOK_BASE_URL>", "on" if smtp_ready() else "off")
