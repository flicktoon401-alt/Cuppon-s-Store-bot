import {
  $,
  state,
  actions,
  esc,
  icon,
  panel,
  current,
  close,
  toast,
  error,
  empty,
  api,
  setUser,
  usd,
  rupees,
  date,
  price,
} from './ui.js';

const action = (name, text, symbol, cls = 'outline') =>
  `<button class="${cls} wide" data-act="${name}">${symbol ? icon(symbol) : ''}${esc(text)}</button>`;
const form = (content, submit) =>
  `<form>${content}<button class="primary wide">${submit}</button></form>`;
const botLink = () =>
  state.cfg.bot
    ? `<a class="telegram wide" target="_blank" rel="noopener" href="https://t.me/${encodeURIComponent(state.cfg.bot)}">${icon('send')} Open Telegram bot</a>`
    : '';
function submit(fn) {
  const version = current();
  $('dialog form').onsubmit = async (e) => {
    e.preventDefault();
    const node = e.currentTarget,
      button = node.querySelector('button');
    if (button.disabled) return;
    button.disabled = true;
    $('.error').textContent = '';
    try {
      await fn(Object.fromEntries(new FormData(node)), version);
    } catch (err) {
      if (current() === version) error(err.message);
    } finally {
      button.disabled = false;
    }
  };
}
async function requireUser(next) {
  await state.configReady;
  if (state.me) return next();
  signIn(next);
}
async function signedIn(next, version) {
  const { me } = await api('/me');
  setUser(me);
  if (version !== current()) return;
  close();
  toast('Signed in');
  if (next) {
    try {
      await next();
    } catch (e) {
      error(e.message);
    }
  }
}
function signIn(next, email = '') {
  panel(
    'Sign in',
    `<p class="muted">Access your wallet, orders and deliveries.</p>
    ${state.cfg.demo ? '<p class="info">Demo only. Use a made-up email and a test password.</p>' : ''}
    ${state.cfg.bot ? action('telegram', 'Continue with Telegram', 'send', 'telegram') + '<div class="split">or</div>' : ''}
    ${form(`<label>Email address<input type="email" name="email" autocomplete="email" value="${esc(email)}" placeholder="you@example.com" required maxlength="150"></label>`, 'Continue with email')}
    <p class="note">New here? Enter your email to create an account.</p>`,
  );
  actions.telegram = () => telegram('login', next);
  submit(async ({ email }, version) => {
    email = email.trim();
    const { exists, otp } = await api('/auth/check', { email });
    if (current() !== version) return;
    panel(
      exists ? 'Welcome back' : 'Create account',
      `
      <div class="between"><span>${esc(email)}</span><button class="text" data-act="editEmail">Change</button></div>
      ${form(
        `${exists ? '' : '<label>Name<input name="name" required autocomplete="name" maxlength="40"></label>'}
      <label>Password<input type="password" name="password" autocomplete="${exists ? 'current' : 'new'}-password" required minlength="8" maxlength="72"></label>
      <p class="note">${exists ? 'Use your store password.' : 'Choose 8 to 72 characters.'}</p>`,
        exists ? 'Sign in' : otp ? 'Send verification code' : 'Create account',
      )}`,
    );
    actions.editEmail = () => signIn(next, email);
    submit(async (fields, v) => {
      const result = await api(exists ? '/login' : '/signup', { email, ...fields });
      if (!result.verify) return signedIn(next, v);
      if (current() !== v) return;
      panel(
        'Verify your email',
        `<p>Enter the 6-digit code sent to ${esc(email)}. It expires in 10 minutes.</p>
        ${form('<label>Verification code<input name="code" inputmode="numeric" pattern="[0-9]{6}" autocomplete="one-time-code" required></label>', 'Verify email')}
        <button class="text" data-act="editEmail">Start again</button>`,
      );
      submit(async ({ code }, ver) => {
        await api('/verify', { email, code });
        await signedIn(next, ver);
      });
    });
  });
}
async function telegram(mode, next) {
  const version = current();
  const result = await api('/tg/start', { mode });
  if (version !== current()) return;
  const check = panel(
    mode === 'link' ? 'Link Telegram' : 'Sign in with Telegram',
    `
    <p>Open the bot, tap Start and confirm this request. Then return here.</p>
    ${mode === 'link' ? '<div class="info">Your email wallet, orders and payments will move to this Telegram account. Link only your own account.</div>' : ''}
    <a class="telegram wide" href="${esc(result.url)}" target="_blank" rel="noopener">${icon('send')}Open Telegram</a>
    <p class="note">Waiting for confirmation · Link expires in 5 minutes</p>`,
  );
  const until = Date.now() + result.expires_in * 1000;
  async function poll() {
    if (check !== current()) return;
    try {
      if (Date.now() > until) throw new Error('Link expired. Close and start again.');
      const r = await api('/tg/poll', { token: result.token });
      if (r.status === 'done') return await signedIn(next, check);
      if (r.status !== 'pending') throw new Error('Request cancelled or expired. Please start again.');
      setTimeout(poll, 2500);
    } catch (e) {
      if (check === current()) error(e.message);
    }
  }
  setTimeout(poll, 1800);
}
function account() {
  const me = state.me;
  panel(
    'Your account',
    `<div class="flex"><div class="well">${icon('user-round')}</div>
    <div class="grow"><strong>${esc(me.name)}</strong><small>${esc(me.email || me.username || me.id)}</small></div></div>
    ${action('wallet', usd(me.balance_usd) + ' USDT · Wallet', 'wallet', 'soft')}
    ${action('orders', 'My orders', 'package')}
    ${me.telegram ? '<p class="note">Telegram connected</p>' : state.cfg.bot ? action('link', 'Link Telegram', 'send', 'telegram') : ''}
    ${action('support', 'Support', 'headset')}
    <button class="text" data-act="logout">${icon('log-out')}Sign out</button>`,
  );
}
async function orders(offset = 0) {
  const version = current();
  const data = await api('/orders?offset=' + offset);
  if (version !== current()) return;
  panel(
    'My orders',
    `<div class="between"><span class="muted">Most recent first</span>
    <button class="text" data-act="refreshOrders">${icon('refresh-cw')}Refresh</button></div>
    <div>${
      data.orders
        .map(
          (o) => `<button class="line flex" data-act="order" data-id="${esc(o.order_id)}">
      <div class="grow"><strong>${esc(o.name)} × ${o.quantity}</strong><small>${date(o.created_at)} · ${esc(o.order_id)}</small></div>
      <div>${usd(o.usd)} USDT<br><span class="${o.status === 'completed' ? 'success' : 'muted'}">${esc(o.status)}</span></div>${icon('chevron-right')}</button>`,
        )
        .join('') || empty('package-open', 'No orders yet', 'Your purchases will appear here.')
    }</div>
    <div class="between">${offset ? '<button class="text" data-act="newer">Newer</button>' : '<span></span>'}
    ${data.more ? '<button class="text" data-act="older">Older</button>' : ''}</div>`,
    true,
  );
  actions.newer = () => orders(Math.max(0, offset - 20));
  actions.older = () => orders(offset + 20);
  actions.refreshOrders = () => orders(offset);
}
async function order(btn) {
  const version = current();
  const { order: o } = await api('/orders/' + encodeURIComponent(btn.dataset.id));
  if (version !== current()) return;
  panel(
    'Order details',
    `<h3>${esc(o.name)} × ${o.quantity}</h3>
    <p class="muted">${esc(o.order_id)} · ${date(o.created_at)}</p>
    <div class="between"><strong>${esc(o.status.toUpperCase())}</strong>${price(o.usd, o.inr)}</div>
    ${
      o.items?.length
        ? o.items
            .map(
              (item, i) => `<div class="delivery"><pre>${esc(item)}</pre>
      <button class="text" data-act="copy" data-index="${i}">${icon('copy')}Copy delivery</button></div>`,
            )
            .join('')
        : `<div class="info">${o.status === 'failed' ? 'This purchase was unsuccessful.' : o.status === 'completed' ? 'Contact support with your order ID for delivery.' : 'Your payment is reserved. Check back later, or contact support with your order ID.'}</div>`
    }
    ${action('refreshOrders', 'Back to orders', 'arrow-left')}
    <button class="text" data-act="support">Get help</button>`,
  );
  actions.copy = async (b) => {
    try {
      await navigator.clipboard.writeText(o.items[b.dataset.index]);
      b.textContent = 'Copied';
    } catch {
      error('Select the delivery text and copy it manually.');
    }
  };
}
async function wallet() {
  const version = current();
  const [{ me }, history] = await Promise.all([api('/me'), api('/deposits').catch(() => null)]);
  if (version !== current()) return;
  setUser(me);
  panel(
    'Wallet',
    `<div class="balance">Available balance<h3>${usd(me.balance_usd)} USDT</h3><small>≈ ${rupees(me.balance_inr)}</small></div>
    ${action('topUp', 'Add funds', 'plus', 'primary')}
    <div class="between"><strong>Recent top-ups</strong><button class="text" aria-label="Refresh wallet" data-act="wallet">${icon('refresh-cw')}</button></div>
    <div>${
      history?.deposits
        .map(
          (d, i) => `<div class="between line">
      <div class="grow"><strong>${usd(d.usd)} USDT</strong><small>${date(d.created_at)} · ${esc(d.method)}</small></div>
      ${d.image ? `<button data-act="resume" class="text" data-index="${i}">View QR</button>` : `<span class="muted">${esc(d.status)}</span>`}</div>`,
        )
        .join('') ||
      `<p class="muted">${history ? 'No top-ups yet.' : 'Could not load history. Refresh to retry.'}</p>`
    }</div>`,
  );
  actions.resume = (b) => showQR(history.deposits[b.dataset.index], wallet);
}
function fund(amount = 0, back = wallet) {
  const { topup, min_inr: min, max_inr: max, maintenance } = state.cfg;
  if (!topup || maintenance) {
    return panel(
      'Add funds',
      `<p>${maintenance ? 'Payments are paused for maintenance.' : 'Website top-ups are currently unavailable.'}</p>
      ${state.me.telegram ? botLink() : state.cfg.bot ? action('link', 'Link Telegram', 'send', 'telegram') : ''}
      ${action('support', 'Contact support', 'headset')}`,
    );
  }
  panel(
    'Add funds via UPI',
    `<p>1 USDT = ${rupees(state.rate)}</p>
    ${form(
      `<label>Amount in rupees<input type="number" name="inr" inputmode="numeric" min="${min}" max="${max}" step="1" required value="${Math.min(max, Math.max(amount || 100, min))}"></label>
    <p class="note">${rupees(min)} to ${rupees(max)} · <span id="preview-credit"></span></p>`,
      'Generate payment QR',
    )}`,
  );
  const input = $('input[name=inr]');
  input.oninput = () => ($('#preview-credit').textContent = usd(input.value / state.rate) + ' USDT');
  input.oninput();
  submit(async ({ inr }, v) => {
    const result = await api('/deposit', { inr });
    if (current() === v) showQR(result, back);
  });
}
function showQR(data, back) {
  const v = panel(
    'Scan to pay',
    `<div class="stack center"><h3>${rupees(data.inr)} · ${usd(data.usd)} USDT</h3>
    <img class="qr" src="${esc(data.image)}" alt="UPI QR code"><strong id="countdown"></strong>
    <p class="note">Scan once with a UPI app, or open a screenshot using its gallery scanner. Payment is checked automatically. Reference ${esc(data.ref)}</p>
    ${action('wallet', 'Return to wallet', 'wallet')}</div>`,
  );
  const expiry = Date.now() + data.expires_in * 1000;
  function tick() {
    if (v !== current()) return;
    const left = Math.max(0, Math.ceil((expiry - Date.now()) / 1000));
    $('#countdown').textContent = left
      ? 'Expires in ' + Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0')
      : 'Checking final payment status…';
    if (left) setTimeout(tick, 1000);
    else $('.qr').hidden = true;
  }
  async function check() {
    if (v !== current()) return;
    try {
      const result = await api('/deposit/' + encodeURIComponent(data.ref));
      if (v !== current()) return;
      if (result.status === 'paid') {
        setUser(result.me);
        panel(
          'Payment received',
          `<p>Your available balance is ${usd(result.me.balance_usd)} USDT.</p>${action('afterFunds', 'Continue', 'arrow-right', 'primary')}`,
        );
        actions.afterFunds = back;
        return;
      }
      if (result.status === 'closed' || Date.now() > expiry + 10000) {
        panel(
          'QR expired',
          '<p>If you paid, check your wallet before creating another payment.</p>' +
            action('wallet', 'View wallet', 'wallet'),
        );
        return;
      }
      $('.error').textContent = '';
    } catch (e) {
      if (v !== current()) return;
      error('Unable to verify payment. Check your wallet before paying again.');
      if (Date.now() > expiry) return;
    }
    setTimeout(check, 4500);
  }
  tick();
  setTimeout(check, 3500);
}
Object.assign(actions, {
  requireUser,
  account: () => requireUser(account),
  wallet: () => requireUser(wallet),
  orders: () => requireUser(orders),
  order,
  link: () => telegram('link', account),
  topUp: () => fund(),
  fund,
  async logout() {
    await api('/logout', {});
    setUser(null);
    close();
    toast('Signed out');
  },
  support() {
    const support = state.cfg.support;
    panel(
      'Support',
      `<p>For help with a purchase, include the order ID from My orders. Keep passwords and verification codes private.</p>
      ${
        support
          ? `<a class="telegram wide" target="_blank" rel="noopener" href="https://t.me/${encodeURIComponent(support)}">${icon('send')}Contact @${esc(support)}</a>`
          : botLink() || '<p class="note">No support contact is configured.</p>'
      }
      ${action('orders', 'My orders', 'package')}`,
    );
  },
});
