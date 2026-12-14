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

-- ═══ v56 storefront upgrade (existing v55 databases run from here to EOF) ═══
begin;

-- Email account and initial wallet are a single unit.
create or replace function public.web_create_account(p_email text, p_name text, p_hash text)
returns bigint language plpgsql security invoker set search_path = public as $$
declare aid bigint;
begin
  insert into web_accounts(email,name,pass_hash)
    values(p_email,p_name,p_hash) returning id into aid;
  insert into users(tg_id,first_name) values(-aid,p_name);
  update web_accounts set tg_id=-aid where id=aid;
  return aid;
end $$;

-- Serialize links on both wallets. Do not move a live reservation.
create or replace function public.web_link_wallet(p_account bigint, p_telegram bigint)
returns void language plpgsql security invoker set search_path = public as $$
declare old_id bigint; w users%rowtype;
begin
  select tg_id into old_id from web_accounts where id=p_account for update;
  if old_id is distinct from -p_account or p_telegram <= 0 then
    raise exception 'link_conflict';
  end if;
  select * into strict w from users where tg_id=old_id and not is_banned for update;
  perform 1 from users where tg_id=p_telegram and not is_banned for update;
  if not found or exists(select from web_accounts where tg_id=p_telegram) then
    raise exception 'link_conflict';
  end if;
  if exists(select from orders where tg_id=old_id and status in ('pending','review')) then
    raise exception 'order_in_progress';
  end if;
  update users set balance=balance+w.balance, total_spent=total_spent+w.total_spent
    where tg_id=p_telegram;
  update users set balance=0,total_spent=0 where tg_id=old_id;
  update orders set tg_id=p_telegram where tg_id=old_id;
  update deposits set tg_id=p_telegram where tg_id=old_id;
  update web_accounts set tg_id=p_telegram where id=p_account;
end $$;

-- Also used when opening a top-up. Protects in-flight requests during account linking.
create or replace function public.web_lock_wallet(p_uid bigint)
returns void language plpgsql security invoker set search_path = public as $$
begin
  perform 1 from users where tg_id=p_uid and not is_banned for update;
  if not found or (p_uid < 0 and not exists
    (select from web_accounts where id=-p_uid and tg_id=p_uid)) then
    raise exception 'wallet_changed';
  end if;
end $$;

create or replace function public.web_reserve_order(
  p_uid bigint, p_id text, p_idem text, p_key text, p_name text, p_qty int, p_held numeric
) returns jsonb language plpgsql security invoker set search_path = public as $$
declare o orders%rowtype;
begin
  perform web_lock_wallet(p_uid);
  select * into o from orders where idem_key=p_idem;
  if found then
    if o.tg_id<>p_uid or o.product_key<>p_key or o.quantity<>p_qty then
      raise exception 'ref_conflict';
    end if;
    return jsonb_build_object('created',false,'order',to_jsonb(o));
  end if;
  if p_qty<1 or p_held<=0 or p_held='NaN'::numeric then raise exception 'invalid_amount'; end if;
  insert into orders(tg_id,order_id,idem_key,product_key,product_name,quantity,held)
    values(p_uid,p_id,p_idem,p_key,p_name,p_qty,p_held) returning * into o;
  perform adjust_balance(p_uid,-o.held,0);
  return jsonb_build_object('created',true,'order',to_jsonb(o));
end $$;

-- The supplier is called outside SQL. Replaying settlement can never refund or charge twice.
create or replace function public.web_finish_order(
  p_id text, p_status text, p_error text default null, p_items jsonb default null,
  p_cost numeric default null, p_charge numeric default null, p_supplier text default null
) returns jsonb language plpgsql security invoker set search_path = public as $$
declare o orders%rowtype; nb numeric;
begin
  select * into strict o from orders where order_id=p_id and order_id like 'WB%' for update;
  if o.status <> 'pending' then
    return jsonb_build_object('changed',false,'order',to_jsonb(o));
  end if;
  if p_status='completed' then
    if p_charge is null or p_charge<0 or p_charge>o.held or p_cost is null or p_cost<0
        or jsonb_typeof(p_items) is distinct from 'array' then raise exception 'invalid_settlement'; end if;
    nb := adjust_balance(o.tg_id,o.held-p_charge,p_charge);
    update orders set status=p_status,items=p_items,cost_usdt=p_cost,charged=p_charge,
      api_order_id=p_supplier,completed_at=now() where id=o.id returning * into o;
  elsif p_status in ('failed','review') then
    if p_status='failed' then nb := adjust_balance(o.tg_id,o.held,0); end if;
    update orders set status=p_status,error=p_error where id=o.id returning * into o;
  else raise exception 'invalid_status';
  end if;
  return jsonb_build_object('changed',true,'order',to_jsonb(o),'balance',nb);
end $$;

create or replace function public.web_open_deposit(
  p_uid bigint,p_ref text,p_inr numeric,p_usd numeric,p_exp timestamptz
) returns void language plpgsql security invoker set search_path = public as $$
begin
  perform web_lock_wallet(p_uid);
  if p_inr<=0 or p_usd<=0 then raise exception 'invalid_amount'; end if;
  insert into deposits(payment_ref,tg_id,method,status,inr_amount,amount,expires_at)
    values(p_ref,p_uid,'razorpay','creating',p_inr,p_usd,p_exp);
end $$;

-- Only after a server-side Razorpay check for a captured payment of the exact amount.
create or replace function public.web_credit_deposit(p_ref text,p_utr text,p_bonus numeric,p_uid bigint)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare d deposits%rowtype; nb numeric;
begin
  perform 1 from users where tg_id=p_uid for update;
  select * into strict d from deposits where payment_ref=p_ref and method='razorpay' for update;
  if d.credited then return null; end if;
  if d.tg_id<>p_uid then raise exception 'wallet_changed'; end if;
  if p_bonus<0 or coalesce(p_utr,'')='' then raise exception 'invalid_credit'; end if;
  update deposits set credited=true,credited_at=now(),status='finished',utr=p_utr
    where payment_ref=p_ref returning * into d;
  nb := adjust_balance(d.tg_id,d.amount+p_bonus,0);
  return jsonb_build_object('deposit',to_jsonb(d),'balance',nb);
end $$;

revoke all on function web_create_account(text,text,text), web_link_wallet(bigint,bigint),
  web_lock_wallet(bigint), web_reserve_order(bigint,text,text,text,text,int,numeric),
  web_finish_order(text,text,text,jsonb,numeric,numeric,text),
  web_open_deposit(bigint,text,numeric,numeric,timestamptz),
  web_credit_deposit(text,text,numeric,bigint) from public,anon,authenticated;
grant execute on function web_create_account(text,text,text), web_link_wallet(bigint,bigint),
  web_lock_wallet(bigint), web_reserve_order(bigint,text,text,text,text,int,numeric),
  web_finish_order(text,text,text,jsonb,numeric,numeric,text),
  web_open_deposit(bigint,text,numeric,numeric,timestamptz),
  web_credit_deposit(text,text,numeric,bigint) to service_role;
grant execute on function public.adjust_balance(bigint,numeric,numeric) to service_role;
notify pgrst, 'reload schema';
commit;
-- Run after v56. Only the server may submit a verified incoming Binance Pay transfer.
begin;
create or replace function public.web_credit_binance(
  p_uid bigint, p_ref text default null, p_utr text default null,
  p_usd numeric default null, p_bonus numeric default 0
) returns jsonb language plpgsql security invoker set search_path = public as $$
declare d deposits%rowtype; nb numeric;
begin
  perform web_lock_wallet(p_uid);
  -- Check wallet eligibility and migration availability before displaying a Pay ID.
  if p_ref is null and p_utr is null and p_usd is null then
    return jsonb_build_object('ready',true);
  end if;
  if coalesce(p_ref,'')='' or coalesce(p_utr,'')='' or p_usd is null or p_usd<=0
     or p_bonus is null or p_bonus<0 or p_usd<>round(p_usd,6) then
    raise exception 'invalid_credit';
  end if;
  -- The existing deposits_utr_uq index covers both Telegram and web transfers.
  insert into deposits(payment_ref,tg_id,method,status,amount,utr,credited,credited_at)
    values(p_ref,p_uid,'binancepay','finished',p_usd,p_utr,true,now()) returning * into d;
  nb := adjust_balance(p_uid,p_usd+p_bonus,0);
  return jsonb_build_object('deposit',to_jsonb(d),'balance',nb);
end $$;
revoke all on function web_credit_binance(bigint,text,text,numeric,numeric) from public,anon,authenticated;
grant execute on function web_credit_binance(bigint,text,text,numeric,numeric) to service_role;
commit;

-- V60. Run after the existing V59 schema, before switching application workers.
begin;
create or replace function public.store_consume_bonus(p_uid bigint,p_bonus numeric)
returns numeric language plpgsql security invoker set search_path = public as $$
declare ids jsonb;
begin
  if p_bonus is null or p_bonus<=0 then return 0; end if;
  select value::jsonb into ids from settings where key='deposit_bonus_elig' for update;
  if ids is null or not ids @> jsonb_build_array(p_uid) then return 0; end if;
  update settings set value=coalesce((select jsonb_agg(x) from jsonb_array_elements(ids) as a(x)
    where x<>to_jsonb(p_uid)), '[]'::jsonb)::text where key='deposit_bonus_elig';
  return p_bonus;
end $$;

create or replace function public.store_offer_bonus(p_uid bigint)
returns void language plpgsql security invoker set search_path = public as $$
begin
  insert into settings(key,value) values('deposit_bonus_elig',jsonb_build_array(p_uid)::text)
    on conflict(key) do update set value=(settings.value::jsonb || excluded.value::jsonb)::text
    where not settings.value::jsonb @> excluded.value::jsonb;
end $$;

create or replace function public.store_finish_order(
  p_id text, p_status text, p_error text default null, p_items jsonb default null,
  p_cost numeric default null, p_charge numeric default null, p_supplier text default null
) returns jsonb language plpgsql security invoker set search_path = public as $$
declare o orders%rowtype; nb numeric;
begin
  select * into strict o from orders where order_id=p_id and left(order_id,2) in ('AP','CH') for update;
  if o.status <> 'pending' then
    return jsonb_build_object('changed',false,'order',to_jsonb(o));
  end if;
  if p_status='completed' then
    if p_charge is null or p_charge<0 or p_charge>o.held or p_cost is null or p_cost<0
        or jsonb_typeof(p_items) is distinct from 'array' or jsonb_array_length(p_items)<>o.quantity then raise exception 'invalid_settlement'; end if;
    nb := adjust_balance(o.tg_id,o.held-p_charge,p_charge);
    update orders set status=p_status,items=p_items,cost_usdt=p_cost,charged=p_charge,
      api_order_id=p_supplier,completed_at=now() where id=o.id returning * into o;
  elsif p_status in ('failed','review') then
    if p_status='failed' then nb := adjust_balance(o.tg_id,o.held,0); end if;
    update orders set status=p_status,error=p_error where id=o.id returning * into o;
  else raise exception 'invalid_status';
  end if;
  return jsonb_build_object('changed',true,'order',to_jsonb(o),'balance',nb);
end $$;

create or replace function public.store_credit_deposit(p_ref text,p_utr text,p_bonus numeric,p_uid bigint)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare d deposits%rowtype; nb numeric;
begin
  perform 1 from users where tg_id=p_uid for update;
  select * into strict d from deposits where payment_ref=p_ref for update;
  if d.credited then return null; end if;
  if d.tg_id<>p_uid then raise exception 'wallet_changed'; end if;
  if p_bonus<0 or coalesce(p_utr,'')='' then raise exception 'invalid_credit'; end if;
  p_bonus := store_consume_bonus(p_uid,p_bonus);
  update deposits set credited=true,credited_at=now(),status='finished',utr=p_utr
    where payment_ref=p_ref returning * into d;
  nb := adjust_balance(d.tg_id,d.amount+p_bonus,0);
  return jsonb_build_object('deposit',to_jsonb(d),'balance',nb,'bonus',p_bonus);
end $$;

create or replace function public.web_credit_binance(
  p_uid bigint, p_ref text default null, p_utr text default null,
  p_usd numeric default null, p_bonus numeric default 0
) returns jsonb language plpgsql security invoker set search_path = public as $$
declare d deposits%rowtype; nb numeric;
begin
  perform web_lock_wallet(p_uid);
  -- Check wallet eligibility and migration availability before displaying a Pay ID.
  if p_ref is null and p_utr is null and p_usd is null then
    return jsonb_build_object('ready',true);
  end if;
  if coalesce(p_ref,'')='' or coalesce(p_utr,'')='' or p_usd is null or p_usd<=0
     or p_bonus is null or p_bonus<0 or p_usd<>round(p_usd,6) then
    raise exception 'invalid_credit';
  end if;
  -- The existing deposits_utr_uq index covers both Telegram and web transfers.
  insert into deposits(payment_ref,tg_id,method,status,amount,utr,credited,credited_at)
    values(p_ref,p_uid,'binancepay','finished',p_usd,p_utr,true,now()) returning * into d;
  p_bonus := store_consume_bonus(p_uid,p_bonus);
  nb := adjust_balance(p_uid,p_usd+p_bonus,0);
  return jsonb_build_object('deposit',to_jsonb(d),'balance',nb,'bonus',p_bonus);
end $$;

revoke all on function store_finish_order(text,text,text,jsonb,numeric,numeric,text),
 store_credit_deposit(text,text,numeric,bigint), store_consume_bonus(bigint,numeric),
 store_offer_bonus(bigint),web_credit_binance(bigint,text,text,numeric,numeric) from public,anon,authenticated;
grant execute on function store_finish_order(text,text,text,jsonb,numeric,numeric,text),
 store_credit_deposit(text,text,numeric,bigint), store_consume_bonus(bigint,numeric),
 store_offer_bonus(bigint),web_credit_binance(bigint,text,text,numeric,numeric) to service_role;
create or replace function public.web_reset_password(p_id bigint,p_old text,p_new text)
returns boolean language plpgsql security invoker set search_path = public as $$
begin
  update web_accounts set pass_hash=p_new where id=p_id and pass_hash=p_old;
  return found;
end $$;
revoke all on function web_reset_password(bigint,text,text) from public,anon,authenticated;
grant execute on function web_reset_password(bigint,text,text) to service_role;
-- Startup guard: never accept a payment with only the old settlement functions installed.
create or replace function public.store_ready_v60()
returns boolean language sql security invoker set search_path=public as $$
 select to_regprocedure('public.web_reserve_order(bigint,text,text,text,text,integer,numeric)') is not null
    and to_regprocedure('public.store_credit_deposit(text,text,numeric,bigint)') is not null
    and to_regprocedure('public.store_finish_order(text,text,text,jsonb,numeric,numeric,text)') is not null;
$$;
revoke all on function store_ready_v60() from public,anon,authenticated;
grant execute on function store_ready_v60() to service_role;
notify pgrst, 'reload schema';
commit;
