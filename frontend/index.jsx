import React, { useState, useEffect, useRef, useLayoutEffect } from 'react';
import { createPortal } from 'react-dom';
import { createRoot } from 'react-dom/client';
import { LazyMotion, domAnimation, m, AnimatePresence, useReducedMotion, useInView } from 'motion/react';

const ease = [0.19, 0.85, 0.22, 1];
const spring = { type: 'spring', stiffness: 380, damping: 30 };
function Icon({ name }) {
  return (
    <svg className="i" aria-hidden="true">
      <use href={'/w/assets/icons.svg#' + name} />
    </svg>
  );
}

const phrases = ['Premium apps.', 'Movie nights.', 'Music picks.', 'AI essentials.'];
function Headline() {
  const reduce = useReducedMotion();
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);
  const host = useRef(null);
  const visible = useInView(host);
  const running = visible && !paused && !reduce;
  useEffect(() => {
    if (reduce || !visible || paused) return;
    const id = setInterval(() => {
      if (!document.hidden && !document.querySelector('dialog[open]'))
        setIndex((i) => (i + 1) % phrases.length);
    }, 4300);
    return () => clearInterval(id);
  }, [visible, paused, reduce]);
  return (
    <>
      <h1 id="headline" ref={host} aria-label="Premium apps. Smarter prices.">
        <span className="rolling" aria-hidden="true">
          <AnimatePresence initial={false}>
            <m.b
              key={index}
              initial={{ y: '95%', opacity: 0, rotateX: 50 }}
              animate={{ y: '0%', opacity: 1, rotateX: 0 }}
              exit={{ y: '-94%', opacity: 0, rotateX: -45 }}
              transition={{ duration: reduce ? 0 : 0.62, ease }}
            >
              {phrases[index]}
            </m.b>
          </AnimatePresence>
        </span>
        <span>
          Smarter{' '}
          <b className="ink-line">
            prices.
            <svg viewBox="0 0 180 15" aria-hidden="true" preserveAspectRatio="none">
              <m.path
                d="M3 12 Q79 -3 177 7"
                fill="none"
                stroke="#ffd668"
                strokeWidth="5"
                strokeLinecap="round"
                initial={reduce ? false : { pathLength: 0 }}
                animate={{ pathLength: 1 }}
                transition={{ delay: 0.54, duration: 0.68, ease }}
              />
            </svg>
          </b>
        </span>
      </h1>
      {running &&
        createPortal(
          <svg className="comet" viewBox="0 0 580 300" aria-hidden="true">
            <defs>
              <linearGradient id="starlight">
                <stop stopColor="#fff2bd" stopOpacity="0" />
                <stop offset="1" stopColor="#fff2bd" />
              </linearGradient>
            </defs>
            {[
              [0, 0, 1],
              [47, 46, 0.55],
            ].map(([dx, dy, size], i) => (
              <g key={i} transform={`translate(${dx} ${dy}) scale(${size})`}>
                <m.g
                  initial={{ opacity: 0 }}
                  animate={{ x: [5, 258, 487], y: [202, 46, -42], opacity: [0, 1, 0] }}
                  transition={{
                    duration: 1.45,
                    delay: 1.1 + i * 0.17,
                    ease: 'easeInOut',
                    repeat: Infinity,
                    repeatDelay: 5,
                  }}
                >
                  <path fill="url(#starlight)" d="M-145 90 Q-76 36 0 -1 L0 1 Q-76 40 -145 90" />
                  <path fill="#fff4bb" d="M0 -11 Q1 -1 11 0 Q1 1 0 11 Q-1 1 -11 0 Q-1 -1 0 -11" />
                </m.g>
              </g>
            ))}
          </svg>,
          document.querySelector('.hero'),
        )}
      {!reduce &&
        createPortal(
          <button
            className="pause-copy"
            aria-label={paused ? 'Play headline animation' : 'Pause headline animation'}
            onClick={() => setPaused((p) => !p)}
          >
            <svg width="14" height="14" viewBox="0 0 14 14" fill="currentColor" aria-hidden="true">
              <path d={paused ? 'M3 1L13 7 3 13z' : 'M3 2h3v10H3zm5 0h3v10H8z'} />
            </svg>
          </button>,
          document.querySelector('.hero'),
        )}
    </>
  );
}

function Trails() {
  const reduce = useReducedMotion();
  const [items, setItems] = useState([]);
  useEffect(() => {
    if (reduce) return;
    let next = 0;
    function onFlight({ detail }) {
      const target = [...document.querySelectorAll('button[data-act="' + detail.target + '"]')].find(
        (el) => el.offsetWidth && el.closest('nav'),
      );
      if (!target) return;
      const end = target.getBoundingClientRect();
      const id = ++next;
      setItems((old) => [
        ...old.slice(-4),
        { ...detail, id, dx: end.x + end.width / 2 - detail.x, dy: end.y + end.height / 2 - detail.y },
      ]);
    }
    window.addEventListener('store-flight', onFlight);
    return () => window.removeEventListener('store-flight', onFlight);
  }, [reduce]);
  if (reduce) return null;
  return items.map(({ id, x, y, dx, dy, target }) => (
    <m.div
      key={id}
      aria-hidden="true"
      className={'flight ' + target}
      style={{ left: x, top: y }}
      initial={{ scale: 0.35, opacity: 0, x: 0, y: 0 }}
      animate={{
        scale: [0.35, 1, 0.96, 0.38],
        opacity: [0, 1, 1, 0],
        x: [0, dx * 0.12, dx * 0.81, dx],
        y: [0, dy * 0.12 - 56, dy * 0.81 - 26, dy],
        rotate: [-12, 8, -5, 0],
      }}
      transition={{ duration: 0.69, ease: 'easeInOut', times: [0, 0.24, 0.76, 1] }}
      onAnimationComplete={() => setItems((old) => old.filter((i) => i.id !== id))}
    >
      <Icon name={target === 'cart' ? 'shopping-bag' : 'heart'} />
    </m.div>
  ));
}

export function startStorefront() {
  createRoot(document.getElementById('headline-wrap')).render(
    <LazyMotion features={domAnimation}>
      <Headline />
    </LazyMotion>,
  );
  createRoot(document.getElementById('flights')).render(
    <LazyMotion features={domAnimation}>
      <Trails />
    </LazyMotion>,
  );
}

function MethodIcon({ upi }) {
  return upi ? (
    <svg viewBox="0 0 36 36" className="pay-mark" aria-hidden="true">
      <path fill="#f38934" d="M13 2 24 18 4 34z" />
      <path fill="#108866" d="M22 2 33 18 13 34z" />
    </svg>
  ) : (
    <svg viewBox="0 0 32 32" className="pay-mark" aria-hidden="true" fill="#edb20a">
      <path d="m16 0 9 9-3.4 3.4L16 6.8l-5.6 5.6L7 9zM4.4 11.6 8.8 16l-4.4 4.4L0 16zm23.2 0L32 16l-4.4 4.4-4.4-4.4zm-11.6 0 4.4 4.4-4.4 4.4-4.4-4.4zM7 23l3.4-3.4 5.6 5.6 5.6-5.6L25 23l-9 9z" />
    </svg>
  );
}

function QR({ data, api, onPaid, onEnd }) {
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    let off = false,
      timer;
    const until = Date.now() + data.expires_in * 1000;
    const hide = setTimeout(() => setExpired(true), Math.max(0, until - Date.now()));
    async function poll() {
      if (off) return;
      try {
        const result = await api('/deposit/' + encodeURIComponent(data.ref));
        if (off) return;
        if (result.status === 'paid') return onPaid(result);
        if (result.status === 'closed' || Date.now() > until + 10000) return onEnd('expired');
      } catch {
        if (off) return;
        if (Date.now() >= until) return onEnd('unknown');
      }
      timer = setTimeout(poll, Math.min(4000, Math.max(1200, until - Date.now())));
    }
    timer = setTimeout(poll, Math.min(2400, Math.max(0, until - Date.now())));
    return () => {
      off = true;
      clearTimeout(timer);
      clearTimeout(hide);
    };
  }, [data]);
  if (expired)
    return (
      <div className="qr-wait" role="status" aria-label="Checking payment">
        <Icon name="refresh-cw" />
      </div>
    );
  return (
    <div className="qr-view">
      <img
        className="qr"
        src={data.image}
        alt={'UPI QR for ₹' + data.inr}
        onError={() => onEnd('unknown')}
      />
      <a className="square qr-save" href={data.image} download="UPI-QR.png" aria-label="Save QR code">
        <Icon name="download" />
      </a>
    </div>
  );
}

function Funding({ cfg, rate, short, api, usd, rupees, initialQR, setUser, active, dialog }) {
  const reduce = useReducedMotion();
  const [method, setMethod] = useState(cfg.upi ? 'upi' : 'binance');
  const [amounts, setAmounts] = useState({
    upi: String(Math.max(cfg.min_inr, Math.min(cfg.max_inr, short ? Math.ceil(short * rate) : 100))),
    binance: String(Math.max(cfg.min_usdt, Math.min(cfg.max_usdt, short || 10))),
  });
  const [invoice, setInvoice] = useState(initialQR);
  const [step, setStep] = useState(initialQR ? 'qr' : 'amount');
  const [order, setOrder] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  const upi = method === 'upi',
    amount = amounts[method];
  const min = upi ? cfg.min_inr : cfg.min_usdt,
    max = upi ? cfg.max_inr : cfg.max_usdt;
  const presets = (upi ? [100, 250, 500, 1000] : [5, 10, 25, 50]).filter((v) => v >= min && v <= max);
  const valid =
    amount !== '' &&
    +amount >= min &&
    +amount <= max &&
    (upi ? /^\d+$/ : /^\d+(\.\d{1,6})?$/).test(amount);
  const morph = reduce
    ? { initial: false, transition: { duration: 0 } }
    : {
        initial: { opacity: 0, y: 9 },
        animate: { opacity: 1, y: 0 },
        transition: { duration: 0.32, ease },
      };
  const headings = {
    amount: 'Add funds',
    qr: 'UPI QR code',
    transfer: 'Binance Pay',
    paid: 'Payment received',
    expired: 'QR expired',
    unknown: 'Check your wallet',
  };
  useLayoutEffect(() => {
    dialog.classList.toggle('qr-only', step === 'qr');
    const title = document.getElementById('dialog-title');
    title.textContent = headings[step];
    dialog.scrollTop = 0;
    if (step === 'qr') dialog.querySelector('[data-act=close]').focus({ preventScroll: true });
    else title.focus({ preventScroll: true });
    return () => dialog.classList.remove('qr-only');
  }, [step]);
  function paid(result) {
    if (!active()) return;
    setUser(result.me);
    setInvoice(result);
    setStep('paid');
  }
  function choose(key) {
    setError('');
    setMethod(key);
    setOrder('');
    setCopied(false);
  }
  function update(value) {
    setError('');
    setAmounts((prev) => ({ ...prev, [method]: value }));
  }
  async function submit(event) {
    event.preventDefault();
    if (pending || !valid) return;
    setPending(true);
    setError('');
    try {
      const result = upi
        ? await api('/deposit', { method: 'upi', inr: amount })
        : await api('/binance', {
            usdt: amount,
            ...(step === 'transfer' ? { order_id: order.trim() } : {}),
          });
      if (!active()) return;
      if (result.status === 'paid') paid(result);
      else {
        setInvoice(result);
        setStep(upi ? 'qr' : 'transfer');
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setPending(false);
    }
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(invoice.pay_id);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError('Select and copy the Pay ID manually.');
    }
  }
  if (step === 'qr') return <QR data={invoice} api={api} onPaid={paid} onEnd={setStep} />;
  if (step === 'paid')
    return (
      <m.div {...morph} className="pay-done">
        <m.svg viewBox="0 0 64 64" width="70" height="70" aria-hidden="true">
          <circle fill="#def8ea" cx="32" cy="32" r="31" />
          <m.path
            d="m17 33 10 10 20-22"
            strokeWidth="5"
            strokeLinecap="round"
            strokeLinejoin="round"
            stroke="#108554"
            fill="none"
            initial={reduce ? false : { pathLength: 0 }}
            animate={{ pathLength: 1 }}
            transition={{ duration: 0.42 }}
          />
        </m.svg>
        <p>Available balance</p>
        <h3>{usd(invoice.me.balance_usd)} USDT</h3>
        <button className="primary wide" data-act="afterFunds">
          {short ? 'Review checkout' : 'View wallet'}
          <Icon name="arrow-right" />
        </button>
      </m.div>
    );
  if (step === 'expired' || step === 'unknown')
    return (
      <div className="stack">
        <p>If you paid, check your wallet before creating another payment.</p>
        <button className="primary wide" data-act="wallet">
          <Icon name="wallet" />
          View wallet
        </button>
      </div>
    );
  return (
    <form className="funds" onSubmit={submit}>
      {step === 'amount' && (
        <>
          <div className="pay-methods" role="group" aria-label="Payment method">
            {['upi', 'binance'].map((key, i) => (
              <m.button
                type="button"
                key={key}
                data-method={key}
                disabled={!cfg[key] || pending}
                aria-pressed={key === method}
                onClick={() => choose(key)}
                whileTap={reduce ? {} : { scale: 0.975 }}
                transition={spring}
              >
                <MethodIcon upi={!i} />
                <strong>{i ? 'Binance Pay' : 'UPI'}</strong>
                <small>{cfg[key] ? (i ? 'USDT transfer' : 'Scan QR · INR') : 'Unavailable'}</small>
                <i>
                  {method === key && (
                    <m.span
                      initial={reduce ? false : { scale: 0.2 }}
                      animate={{ scale: 1 }}
                      transition={spring}
                    >
                      <Icon name="check" />
                    </m.span>
                  )}
                </i>
              </m.button>
            ))}
          </div>
          <m.div key={method} {...morph} className="pay-fields">
            <label htmlFor="topup-amount">
              Amount <small>{upi ? 'INR' : 'USDT'}</small>
            </label>
            <div className="amount-field">
              <span>{upi ? '₹' : '$'}</span>
              <input
                type="number"
                inputMode={upi ? 'numeric' : 'decimal'}
                min={min}
                max={max}
                step={upi ? 1 : 0.000001}
                id="topup-amount"
                name={upi ? 'inr' : 'usdt'}
                value={amount}
                disabled={pending}
                onChange={(e) => update(e.target.value)}
                required
              />
              <small>
                {valid
                  ? upi
                    ? '≈ ' + usd(Math.round((+amount / rate) * 1e6) / 1e6) + ' USDT'
                    : '≈ ' + rupees(+amount * rate)
                  : ''}
              </small>
            </div>
            {presets.length > 0 && (
              <div className="pay-presets">
                {presets.map((v) => (
                  <m.button
                    type="button"
                    key={v}
                    whileTap={reduce ? {} : { scale: 0.92 }}
                    disabled={pending}
                    aria-pressed={+amount === v}
                    onClick={() => update(String(v))}
                  >
                    {upi ? rupees(v) : v + ' USDT'}
                  </m.button>
                ))}
              </div>
            )}
            <p className="note">
              {upi ? rupees(min) + ' – ' + rupees(max) : min + ' – ' + max + ' USDT'} · 1 USDT ={' '}
              {rupees(rate)}
            </p>
            <div className="pay-hint">
              <Icon name={upi ? 'scan-line' : 'shield-check'} />
              {upi
                ? 'Scan or save the QR within ' +
                  cfg.qr_minutes +
                  ' min. We’ll check your payment automatically.'
                : 'Send USDT to the Pay ID on the next screen, then enter your Binance Pay Order ID.'}
            </div>
          </m.div>
        </>
      )}
      {step === 'transfer' && (
        <m.div className="transfer" {...morph}>
          <div className="transfer-card">
            <div className="between">
              <MethodIcon />
              <button
                className="text"
                type="button"
                disabled={pending}
                onClick={() => {
                  setStep('amount');
                  setError('');
                }}
              >
                Edit amount
              </button>
            </div>
            <p>Send {usd(invoice.usdt)} USDT to Pay ID</p>
            <div className="between">
              <strong>{invoice.pay_id}</strong>
              <button
                type="button"
                className="square"
                aria-label={copied ? 'Copied' : 'Copy Pay ID'}
                onClick={copy}
              >
                <Icon name={copied ? 'check' : 'copy'} />
              </button>
            </div>
          </div>
          <label>
            Binance Pay Order ID
            <input
              name="order_id"
              autoComplete="off"
              placeholder="Enter Order ID"
              required
              value={order}
              onChange={(e) => {
                setOrder(e.target.value);
                setError('');
              }}
              maxLength={64}
              disabled={pending}
            />
          </label>
          <p className="note">
            Open Pay → History in Binance and copy the Order ID. Verify within {cfg.order_minutes}{' '}
            minutes of payment.
          </p>
        </m.div>
      )}
      {cfg.demo && (
        <small className="demo-hint">
          {step === 'transfer'
            ? 'Demo only · Use DEMO-ORDER-10 for 10 USDT'
            : 'Demo only · No real payments'}
        </small>
      )}
      {error && (
        <p className="warning" role="alert">
          {error}
        </p>
      )}
      <m.button
        className="primary wide"
        type="submit"
        whileTap={reduce ? {} : { scale: 0.98 }}
        disabled={pending || !valid || (step === 'transfer' && !order.trim())}
      >
        <Icon
          name={
            pending
              ? 'loader-circle'
              : upi
                ? 'qr-code'
                : step === 'transfer'
                  ? 'shield-check'
                  : 'arrow-right'
          }
        />
        {pending
          ? 'Checking…'
          : upi
            ? 'Generate QR for ' + rupees(amount)
            : step === 'transfer'
              ? 'Verify payment'
              : 'Continue with Binance Pay'}
      </m.button>
    </form>
  );
}

export function mountFunding(host, props) {
  const root = createRoot(host);
  root.render(
    <LazyMotion features={domAnimation}>
      <Funding {...props} />
    </LazyMotion>,
  );
  return () => root.unmount();
}
