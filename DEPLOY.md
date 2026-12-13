# Cuppons Store Bot — Deploy Guide (v54 package)

This package is the v53 bot code (source tracking, pending-purchase resume,
segmented broadcast, honest referral wording, USDT-first prices) plus the new
premium storefront (`web/index.html`, porcelain/green Sora design,
"Premium plans. Without the premium price.").

No secrets are included in this package. Never commit a `.env` file.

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
then commit. Example message: `v54: new storefront + v53 tracking`.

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

### 5. Test after deploy
1. Open the bot → `/start` — it should reply normally.
2. Open `t.me/TheCupponsStoreBot?start=src_test1` from another account,
   then send `/sources` in the bot — `src_test1` should appear.
3. Buy a cheap product in the bot with a low balance — it should offer the
   exact top-up amount, and after deposit credit show a "Complete order"
   button back to the product.
4. Open `https://cupponsstore.shop/?v=4` — you should see the new design:
   "Premium plans. Without the premium price.", USDT-first prices.
   (If the old design shows, hard-refresh: Ctrl+Shift+R, or open in
   incognito — browsers cache the old page.)
5. Test sign-in on the website (Telegram / email) and one cart checkout.

## Known unconfirmed items (check these yourself)
- Live Admin Settings still need checking: deposit bonus on/off, deposit
  offer on/off, referral %, markup %, feed post toggles, force-join on/off,
  reseller API enabled/disabled and discount/margin.
- The audit estimated about ₹701 of wallet credits that did not come from
  deposits — check the source in the admin audit log before treating
  dashboard profit as true profit.
- Prices on the website come live from the supplier catalog; the price at
  checkout is the one that counts.

## Rollback
Redeploy the previous commit from Render (Manual Deploy → pick the earlier
commit). The new schema objects can stay — they are harmless if unused.
