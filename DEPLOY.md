# Cuppons Store Bot — Deploy Guide (v55 package)

This package is the v53 bot code (source tracking, pending-purchase resume,
segmented broadcast, honest referral wording, USDT-first prices) plus the
premium storefront (`web/index.html`, porcelain/green Sora design,
"Premium plans. Without the premium price.") — with the production fixes
below (login/checkout really work in-page, real brand logos, working
Add Funds with UPI QR + honest Crypto/Binance Pay options).

No secrets are included in this package. Never commit a `.env` file.

## What changed in v55 (vs v54)

Backend (`website.py`, `theme.py`):
- Product descriptions are no longer cut at 220 characters — the API now
  returns up to 2000 chars, and the product sheet shows the full text.
- `/w/logo/<id>` now falls back to the Simple Icons CDN (brand logo keyed
  by a word in the product NAME only) when the supplier sends no image,
  no admin photo exists and no emoji logo is mapped. This is why most
  products used to show monogram tiles.
- Category labels are derived from the product name (VPN checked before
  Software); a brand-like supplier category (e.g. "Spotify" on a Gaana
  product) is ignored instead of mislabelling the card.

Storefront (`web/index.html`):
- Real in-page sign-in (Telegram `/tg/start` + `/tg/poll`, email
  `/auth/check` + `/login` + `/signup` + `/verify`) and real wallet
  checkout (`/buy` per item) — no more loops back to the homepage.
- Add Funds is visible everywhere: header button, cart drawer button,
  How-it-works step 02, account view. UPI QR via `POST /deposit`
  (Razorpay); if UPI top-up is off server-side the sheet says so plainly.
  Crypto (CCPayment) and Binance Pay are shown honestly as "in the
  Telegram bot" — the website has no crypto top-up endpoint, so no fake
  working buttons.
- Logos load as real `<img>` elements: live `/w/logo/<id>` first, then
  Simple Icons CDN, then a neutral monogram. No inline `onerror` handlers.
- Refresh Prices can no longer get stuck on "Refreshing…" (button always
  restored, 15s timeout, error toast, timestamp only on fresh data).
- Hero stats: only the product count animates; ₹100/USDT and ₹10 min.
  top-up are static, so they never flash wrong values mid-animation.
- Hero tiles can no longer overflow/cut off (single column below 1024px,
  capped tile width, smaller price pills).

## Deploy steps

### 1. Supabase — run the SQL FIRST
1. Open your Supabase project → SQL Editor.
2. Paste the full contents of `schema.sql` and Run.
   It is safe to re-run — it only adds new columns/tables.
   This adds the v53 block at the end: `users.source`, `users.source_at`,
   `users.pending_product_key/qty/at`, and the `funnel_events` table.

### 2. Push to GitHub
Replace the whole contents of your repo
(`flicktoon401-alt/Cuppon-s-Store-bot`) with the files in this folder,
then commit. Example message: `v55: production fixes — real login, checkout, logos, funds`.

### 3. Render — deploy
Render auto-deploys from `render.yaml` (service `cuppons-store-bot`,
`startCommand: python main.py`).
If nothing starts, go to Render → your service → Manual Deploy →
Deploy latest commit, then check Events/Logs for errors.

### 4. Environment variables (Render → Environment)
Set these in Render — values are NOT in this package:
- `BOT_TOKEN`, `ADMIN_IDS`, `BOT_NAME`, `SUPPORT_USERNAME`
- `SUPABASE_URL`, `SUPABASE_KEY` (service_role — server only, never share)
- `CUPPON_API_KEY`, `CUPPON_API_BASE`
- `UPI_ID`, `UPI_PAYEE_NAME`, `UPI_WEBHOOK_SECRET`
- `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`
- `CCPAYMENT_APP_ID`, `CCPAYMENT_APP_SECRET`
- `BINANCE_API_KEY`, `BINANCE_API_SECRET`, `BINANCE_PAY_ID`
- `ADMIN_WEB_PASSWORD`, `WEB_SECRET`, `SMTP_HOST/USER/PASS/FROM` (optional, email OTP)
- `WEBSITE_URL` — set to `https://cupponsstore.shop`
- `WEBHOOK_BASE_URL` / `RENDER_EXTERNAL_URL` — your Render URL (webhook mode)

No new environment variables were added in this package.

## Test after deploy (do all of these)
1. Open the bot → `/start` — it should reply normally.
2. Open `t.me/TheCupponsStoreBot?start=src_test1` from another account,
   then send `/sources` in the bot — `src_test1` should appear.
3. Open `https://cupponsstore.shop/?v=6` (hard-refresh: Ctrl+Shift+R if
   the old design shows). You should see "Premium plans. Without the
   premium price.", USDT-first prices, and real brand logos on most cards.
4. Sign in on the website (Telegram, then email on a second test).
5. Click "Add funds" in the header → UPI QR should generate; if UPI
   top-up is off, the sheet must say so instead of showing a dead QR.
   Crypto & Binance Pay tab must point to the Telegram bot.
6. Add a cheap product to the cart and check out with the wallet.
7. Click "Refresh prices" — the button must return to normal and the
   "Updated …" timestamp must change.
8. Open a product sheet — the description must show in full, scrollable.
9. Check the hero at phone width (~360px) and desktop — nothing cut off.

## Known unconfirmed items (check these yourself)
- Live Admin Settings still need checking: deposit bonus on/off, deposit
  offer on/off, referral %, markup %, feed post toggles, force-join on/off,
  reseller API enabled/disabled and discount/margin.
- The audit estimated about ₹701 of wallet credits that did not come from
  deposits — check the source in the admin audit log before treating
  dashboard profit as true profit.
- Prices on the website come live from the supplier catalog; the price at
  checkout is the one that counts.
- Product names come from the supplier as-is (including typos like
  "Vedio") — the storefront does not rename them.

## Rollback
Redeploy the previous commit from Render (Manual Deploy → pick the earlier
commit). The new schema objects can stay — they are harmless if unused.
