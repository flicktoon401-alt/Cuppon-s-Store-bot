# Cuppons Store v57

## v56 se upgrade

Is release mein sirf storefront aur uske browser tests badle hain. Agar v56 pehle se deploy hai, poora `web/` folder update karke redeploy karein. Is update ke liye database migration, nayi environment variables ya additional packages ki zaroorat nahi hai. CDN par static files cache karte hain to HTML aur assets ko saath refresh karein.

- Scroll effects `web/assets/motion.js` aur `web/assets/motion.css` mein hain. Normal wheel, touch aur keyboard controls browser handle karta hai.
- Catalog mein products pehli baar dikhne par row mein stagger hokar aate hain. Upar ki taraf scroll karne par phone ka full header wapas aata hai. Search ke paas circular progress button se seedha top par laut sakte hain.
- Device ki Reduce Motion setting on karne par animation aur smooth scrolling band ho jaati hai.

## v55 se upgrade

1. Existing code aur Supabase database ka backup rakhein. Render ki current environment settings preserve karein.
2. Agar v55 schema, including `web_accounts`, pehle se installed hai, Supabase SQL Editor mein **`upgrade_v56.sql`** run karein. Fresh ya incomplete database ke liye **`schema.sql`** run karein. Ismein upgrade pehle se included hai. SQL complete hone ke baad hi naya code deploy karein.
3. ZIP extract karke `Cuppons-Store-Bot/` ke contents apne project root mein rakhein. `main.py`, `website.py` aur poora `web/assets/` folder ek saath update karein. Existing custom `logos/` folder ko preserve karein.
4. Render build command `pip install -r requirements.txt` aur start command **`python main.py`** rakhein. Node.js ya frontend build ki zaroorat nahi hai. Python 3.12 recommended hai.
5. `WEBSITE_ENABLED=1` rakhein. Render ka HTTPS `RENDER_EXTERNAL_URL` ya apna `WEBHOOK_BASE_URL` required hai. Iske bina bot polling mode mein chalega aur website serve nahi hogi. Custom domain ke liye `WEBSITE_URL` set karein.
6. Deployment ke baad `/health`, `/`, `/w/api/products` aur bot ka **Open Website** button verify karein. Purani browser tab ko reload karein. Checkout ab displayed price aur request reference verify karta hai.
7. Pehle test settings mein Telegram confirmation, wallet, order history aur UPI webhook delivery verify karein. Live supplier order aur real UPI payment ke liye actual funds lag sakte hain.

## Server settings

- Required values are `BOT_TOKEN`, `SUPABASE_URL`, `SUPABASE_KEY` (server-side service role) and `CUPPON_API_KEY`. Use the existing provider configuration. Set `ADMIN_IDS` so review alerts reach the intended admins.
- Set `BOT_NAME`, `SUPPORT_USERNAME`, `MARKUP_PERCENT` and `INR_PER_USD` for your store. The admin's saved settings may override startup defaults. The price in USDT determines the charge. The rupee equivalent uses the current rate.
- Use a stable random `WEB_SECRET` on Render. Keep tokens and keys in server environment settings. Never put secrets in browser code or the ZIP.
- Email accounts support optional signup verification. Configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS` and `SMTP_FROM` to enable it. Without SMTP, signup works without email verification. Password recovery still needs support.
- Keep one app process for Telegram confirmations, OTPs, throttling and the bot's in-memory state. Restarts clear outstanding confirmations and codes. Wallet and order data remain in Supabase.
- UPI uses `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `MIN_DEPOSIT_INR`, `MAX_DEPOSIT_INR` and `RAZORPAY_EXPIRY_MIN`. Configure the Razorpay `qr_code.credited` event at `https://YOUR-HOST/ipn/razorpay` for payments that arrive after a browser closes. Polling also checks the payment while the QR is open. Other supported payment methods remain in the Telegram bot.
- The admin panel and reseller API retain their existing configuration. See `render.yaml` and `README.md`.

## Order handling

The cart submits one supplier order per product. A completed line stays purchased if another fails. The site keeps unsent items in the cart. A lost receipt can be looked up by checkout reference before another payment is attempted. The database commits the wallet reservation and order together. A confirmed failure refunds the reservation once. A supplier timeout, ambiguous response, or missing delivery goes to review with funds still reserved.

Every five minutes the web process checks for website orders stuck in pending for over 15 minutes and flags them for admin review. Check the supplier record using the order reference before reconciling a review. Do not issue a second purchase or refund until you know the outcome. Keep the v56 payment handler running while new website QR payments are pending. Before rollback to v55, reconcile outstanding website orders and QR payments.

## Local demo

Use a clean virtual environment. From the extracted project directory run

```sh
python -m pip install -r requirements.txt
python demo.py
```

Open `http://127.0.0.1:3000/`. Create an account with made-up details, for example an address ending in `@example.invalid`. Each demo account starts with 50 test USDT. Products, wallet credits and deliveries are simulated. Restarting the demo clears its in-memory data. Browser carts and saved products stay on the device. This entry point is for local review only.

## Repeatable checks

- Run `python -m unittest discover -s tests -v` for offline API tests.
- Run `python tests/motion.py` to check the scroll effects, sticky filters, mobile header, back-to-top control and reduced motion.
- Run `python tests/browser.py` with the demo running, Python Playwright and Chromium installed. Use a fresh demo process if you hit the signup throttle.
- Run `tests/store.sql` only in an isolated test database after the schema is installed. It checks reservation, refunds, duplicate submissions, wallet linking, payment credit and review handling, then rolls back its test rows.

## Files

- `web/index.html`, `web/assets/store.css`, `shop.js`, `cart.js`, `account.js` and `ui.js` contain the responsive storefront. The app loads its styles, scripts, illustration, fonts and common brand icons locally.
- `website.py` handles the web routes. `main.py` shares Telegram confirmation, delivery and Razorpay processing with the bot.
- `upgrade_v56.sql` is the final section of `schema.sql`. It adds database functions and permissions without replacing existing tables.
- The banner illustration was created for this store with OpenAI image generation. DM Sans, Plus Jakarta Sans, Lucide and Simple Icons license files are in `licenses/`. Product names and marks belong to their respective owners.
