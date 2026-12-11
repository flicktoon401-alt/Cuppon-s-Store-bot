-- Run this once in Supabase → SQL Editor

create table if not exists public.users (
  tg_id        bigint primary key,
  username     text,
  first_name   text,
  balance      numeric(18,6) not null default 0 check (balance >= 0),
  total_spent  numeric(18,6) not null default 0,
  is_banned    boolean not null default false,
  created_at   timestamptz not null default now(),
  last_seen    timestamptz not null default now()
);

create table if not exists public.orders (
  id            bigint generated always as identity primary key,
  order_id      text unique not null,
  tg_id         bigint not null references public.users(tg_id),
  product_key   text not null,
  product_name  text,
  quantity      int not null,
  held          numeric(18,6) not null default 0,   -- amount reserved from user wallet
  cost_usdt     numeric(18,6),                       -- what CupponHub charged you
  charged       numeric(18,6),                       -- what the user finally paid
  api_order_id  text,
  idem_key      text unique not null,
  status        text not null default 'pending',     -- pending | completed | failed | review
  items         jsonb,
  error         text,
  created_at    timestamptz not null default now(),
  completed_at  timestamptz
);

create index if not exists orders_user_idx on public.orders (tg_id, created_at desc);
create index if not exists orders_status_idx on public.orders (status);

-- Lock tables from the public/anon key. The bot uses the service_role key (bypasses RLS).
alter table public.users  enable row level security;
alter table public.orders enable row level security;

-- Atomic wallet change. Raises 'insufficient_balance' if balance would go below zero.
create or replace function public.adjust_balance(
  p_tg_id bigint, p_amount numeric, p_spent numeric default 0
) returns numeric
language plpgsql security definer set search_path = public as $$
declare nb numeric;
begin
  update users
     set balance = balance + p_amount,
         total_spent = total_spent + p_spent
   where tg_id = p_tg_id
   returning balance into nb;
  if nb is null then raise exception 'user_not_found'; end if;
  return nb;
exception when check_violation then
  raise exception 'insufficient_balance';
end $$;

create or replace function public.bot_stats() returns json
language sql security definer set search_path = public as $$
  select json_build_object(
    'users',    (select count(*) from users),
    'orders',   (select count(*) from orders where status = 'completed'),
    'review',   (select count(*) from orders where status = 'review'),
    'revenue',  (select coalesce(sum(charged),0)  from orders where status = 'completed'),
    'cost',     (select coalesce(sum(cost_usdt),0) from orders where status = 'completed'),
    'balances', (select coalesce(sum(balance),0) from users)
  );
$$;

revoke all on function public.adjust_balance(bigint, numeric, numeric) from public, anon, authenticated;
revoke all on function public.bot_stats() from public, anon, authenticated;


-- ═══════════ v2: referrals, deposits, per-product markup ═══════════
alter table public.users add column if not exists referred_by bigint;
alter table public.users add column if not exists referral_earned numeric(18,6) not null default 0;
create index if not exists users_ref_idx on public.users (referred_by);

create table if not exists public.deposits (
  payment_ref  text primary key,                 -- our order id sent to the crypto gateway
  tg_id        bigint not null references public.users(tg_id),
  amount       numeric(18,6) not null,
  status       text not null default 'creating', -- creating|waiting|confirming|finished|partially_paid|failed|expired|refunded
  invoice_id   text,
  invoice_url  text,
  credited     boolean not null default false,
  created_at   timestamptz not null default now(),
  credited_at  timestamptz
);
create index if not exists deposits_user_idx on public.deposits (tg_id, created_at desc);

create table if not exists public.product_markups (
  product_key    text primary key,
  markup_percent numeric(8,2) not null check (markup_percent >= 0)
);

alter table public.deposits        enable row level security;
alter table public.product_markups enable row level security;

create or replace function public.add_referral(p_tg_id bigint, p_amount numeric)
returns numeric language plpgsql security definer set search_path = public as $$
declare nb numeric;
begin
  update users set balance = balance + p_amount, referral_earned = referral_earned + p_amount
   where tg_id = p_tg_id returning balance into nb;
  if nb is null then raise exception 'user_not_found'; end if;
  return nb;
end $$;
revoke all on function public.add_referral(bigint, numeric) from public, anon, authenticated;

create or replace function public.bot_stats() returns json
language sql security definer set search_path = public as $$
  select json_build_object(
    'users',    (select count(*) from users),
    'orders',   (select count(*) from orders where status = 'completed'),
    'review',   (select count(*) from orders where status = 'review'),
    'revenue',  (select coalesce(sum(charged),0)  from orders where status = 'completed'),
    'cost',     (select coalesce(sum(cost_usdt),0) from orders where status = 'completed'),
    'balances', (select coalesce(sum(balance),0) from users),
    'deposits', (select coalesce(sum(amount),0) from deposits where credited),
    'referrals',(select coalesce(sum(referral_earned),0) from users)
  );
$$;
revoke all on function public.bot_stats() from public, anon, authenticated;


-- ═══════════ v3: self-hosted UPI gateway ═══════════
alter table public.deposits add column if not exists method     text not null default 'crypto';
alter table public.deposits add column if not exists inr_amount numeric(12,2);
alter table public.deposits add column if not exists expires_at timestamptz;
alter table public.deposits add column if not exists utr        text;

-- one UTR can only ever credit once
create unique index if not exists deposits_utr_uq on public.deposits (utr) where utr is not null;
-- two pending UPI payments can never share the same exact amount (that's how we match them)
create unique index if not exists deposits_upi_pending_uq on public.deposits (inr_amount)
  where method = 'upi' and status = 'waiting';

create table if not exists public.settings (key text primary key, value text not null);
alter table public.settings enable row level security;


-- ═══════════ v13: audit log, promo codes ═══════════
create table if not exists public.audit_log (
  id     bigint generated always as identity primary key,
  at     timestamptz not null default now(),
  actor  text not null,            -- 'bot:<tg_id>' or 'web'
  action text not null,
  target text,
  detail text
);
create index if not exists audit_log_at_idx on public.audit_log (at desc);

create table if not exists public.promo_codes (
  code        text primary key,
  amount_usd  numeric(18,6) not null check (amount_usd > 0),
  max_uses    int not null default 1 check (max_uses > 0),
  used        int not null default 0,
  expires_at  timestamptz,
  active      boolean not null default true,
  created_at  timestamptz not null default now()
);
create table if not exists public.promo_redemptions (
  code    text not null references public.promo_codes(code) on delete cascade,
  tg_id   bigint not null references public.users(tg_id),
  amount  numeric(18,6) not null,
  at      timestamptz not null default now(),
  primary key (code, tg_id)
);
alter table public.audit_log         enable row level security;
alter table public.promo_codes       enable row level security;
alter table public.promo_redemptions enable row level security;

-- Atomic, once-per-user redemption. Raises: code_invalid | code_inactive | code_expired | code_used_up | code_already_used
create or replace function public.redeem_promo(p_code text, p_tg_id bigint)
returns json language plpgsql security definer set search_path = public as $$
declare pc promo_codes%rowtype; nb numeric;
begin
  select * into pc from promo_codes where code = upper(trim(p_code)) for update;
  if not found then raise exception 'code_invalid'; end if;
  if not pc.active then raise exception 'code_inactive'; end if;
  if pc.expires_at is not null and pc.expires_at < now() then raise exception 'code_expired'; end if;
  if pc.used >= pc.max_uses then raise exception 'code_used_up'; end if;
  begin
    insert into promo_redemptions(code, tg_id, amount) values (pc.code, p_tg_id, pc.amount_usd);
  exception when unique_violation then raise exception 'code_already_used';
  end;
  update promo_codes set used = used + 1 where code = pc.code;
  update users set balance = balance + pc.amount_usd where tg_id = p_tg_id returning balance into nb;
  if nb is null then raise exception 'user_not_found'; end if;
  return json_build_object('amount', pc.amount_usd, 'balance', nb);
end $$;
revoke all on function public.redeem_promo(text, bigint) from public, anon, authenticated;


-- ═══════════ v19: Binance Pay deposits (user submits the Order ID) ═══════════
-- no special amount is needed any more. The Binance transactionId is stored in deposits.utr, whose unique index
-- (deposits_utr_uq, from v3) makes every Binance payment credit only once.
-- If you ran an earlier v19 draft that created this index, drop it:
drop index if exists public.deposits_bp_pending_uq;


-- ═══════════ v27: Stop Alerts + join-group reminders (safe to re-run) ═══════════
alter table public.users add column if not exists alerts_off boolean not null default false;      -- user pressed "Stop Alerts"
alter table public.users add column if not exists join_nudged_at timestamptz;                      -- join-group message sent / already a member
-- Optional: do NOT send the join reminder to users who exist today (only to users who start the bot from now on):
-- update public.users set join_nudged_at = now() where join_nudged_at is null;


-- ═══════════ v28: promo codes only for users who have deposited ═══════════
-- (deposit bonus needs no schema change: it is stored in `settings`)
create or replace function public.redeem_promo(p_code text, p_tg_id bigint)
returns json language plpgsql security definer set search_path = public as $$
declare pc promo_codes%rowtype; nb numeric;
begin
  if not exists (select 1 from deposits where tg_id = p_tg_id and credited) then raise exception 'deposit_required'; end if;
  select * into pc from promo_codes where code = upper(trim(p_code)) for update;
  if not found then raise exception 'code_invalid'; end if;
  if not pc.active then raise exception 'code_inactive'; end if;
  if pc.expires_at is not null and pc.expires_at < now() then raise exception 'code_expired'; end if;
  if pc.used >= pc.max_uses then raise exception 'code_used_up'; end if;
  begin
    insert into promo_redemptions(code, tg_id, amount) values (pc.code, p_tg_id, pc.amount_usd);
  exception when unique_violation then raise exception 'code_already_used';
  end;
  update promo_codes set used = used + 1 where code = pc.code;
  update users set balance = balance + pc.amount_usd where tg_id = p_tg_id returning balance into nb;
  if nb is null then raise exception 'user_not_found'; end if;
  return json_build_object('amount', pc.amount_usd, 'balance', nb);
end $$;
revoke all on function public.redeem_promo(text, bigint) from public, anon, authenticated;


-- ═══════════ v32 (removed): the unique-amount index is not used any more. If you already ran it, you may drop it (optional):
-- drop index if exists public.deposits_bp_wait_uq;


-- v41: per-user language (Language button)
alter table public.users add column if not exists lang text;


-- ═══════════ v47: website accounts (email + password) — safe to re-run ═══════════
-- An e-mail account gets its own wallet row in public.users with a NEGATIVE tg_id (= -web_accounts.id).
-- When the customer connects Telegram, the wallet / orders / deposits move to the real Telegram id.
create table if not exists public.web_accounts (
  id         bigint generated always as identity primary key,
  email      text not null unique,
  name       text,
  pass_hash  text not null,
  tg_id      bigint,
  created_at timestamptz not null default now()
);
create index if not exists web_accounts_tg_idx on public.web_accounts (tg_id);
alter table public.web_accounts enable row level security;

-- ═══════════ v53: source tracking, funnel events, pending purchase (safe to re-run) ═══════════
alter table public.users add column if not exists source text;               -- first-touch traffic source (start=src_<code>)
alter table public.users add column if not exists source_at timestamptz;
alter table public.users add column if not exists pending_product_key text;  -- product the user tried to buy with low balance
alter table public.users add column if not exists pending_qty int;
alter table public.users add column if not exists pending_at timestamptz;
create index if not exists users_source_idx on public.users (source);

create table if not exists public.funnel_events (
  id          bigint generated always as identity primary key,
  tg_id       bigint not null,
  event       text not null,          -- start | product_view | deposit_started | deposit_credited | order_completed
  source      text,
  product_key text,
  amount      numeric(18,6),
  meta        jsonb,
  created_at  timestamptz not null default now()
);
create index if not exists funnel_events_user_idx on public.funnel_events (tg_id, created_at desc);
create index if not exists funnel_events_event_idx on public.funnel_events (event, created_at desc);
alter table public.funnel_events enable row level security;
