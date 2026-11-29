"""Daily agent run: closes -> your strategy's plan -> orders on the bound Robinhood agent account.

  python run.py            # trade: weekdays ~09:40 ET, uses yesterday's closes
  python run.py --scan     # read-only: after the close, tomorrow's plan + history for the dashboard
  python run.py --dry-run  # trade path without review/place

Orders: sells first (whole position). Buys only once no orders are in flight and every
planned sale has actually left the account, funded only from settled cash. With trade
approvals on, every order waits for the owner's tap in the Robinhood app.
"""
from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import sys
import uuid
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from decimal import ROUND_DOWN, Decimal
from zoneinfo import ZoneInfo

import holidays
import pandas as pd
import yfinance as yf

import rh
import strategy_loader

STRATEGY = strategy_loader.load()
UNIVERSE, decide = tuple(STRATEGY.UNIVERSE), STRATEGY.decide
LIMITS = strategy_loader.limits()

ET = ZoneInfo('America/New_York')
WINDOW = (time(9, 35), time(11, 30))
CLOSE_FINAL = time(16, 30)
MAX_WEIGHT = Decimal(str(LIMITS['max_position_weight']))
MAX_HOLDINGS = int(LIMITS['max_holdings'])
OPEN_STATES = {'new', 'queued', 'confirmed', 'unconfirmed', 'partially_filled'}
SELL_WAIT = (30, 40)  # poll every 30 s, up to 40 times (20 min) for approved sells to fill
NS = uuid.UUID('6f1c0d3e-5b0a-4c55-9a8e-2f7c4d1e9b10')


def is_session(d: date):
    return d.weekday() < 5 and d not in holidays.NYSE(years=d.year)


def session_before(d: date):
    x = d - timedelta(days=1)
    while not is_session(x):
        x -= timedelta(days=1)
    return x


def session_after(d: date):
    x = d + timedelta(days=1)
    while not is_session(x):
        x += timedelta(days=1)
    return x


def load_prices(through: date, state):
    """Completed daily closes through `through`, reaching back past every entry date."""
    dates = [date.fromisoformat(h['entry_date']) for h in state.get('holdings', {}).values() if h.get('entry_date')]
    start = min([through - timedelta(days=3 * 366)] + [d - timedelta(days=10) for d in dates])
    raw = yf.download(list(UNIVERSE), start=start.isoformat(), end=(through + timedelta(days=1)).isoformat(),
                      interval='1d', auto_adjust=False, actions=False, progress=False, threads=False)
    adj, close = raw['Adj Close'][list(UNIVERSE)], raw['Close'][list(UNIVERSE)]
    return adj.dropna(how='all'), close.dropna(how='all')


def et_date(ts):
    return datetime.fromisoformat(ts.replace('Z', '+00:00')).astimezone(ET).date().isoformat()


def qty_str(q):
    return str(Decimal(str(q)).quantize(Decimal('0.000001'), rounding=ROUND_DOWN))


async def recent_orders(s, acct, days=120):
    since = (datetime.now(ET) - timedelta(days=days)).date().isoformat()
    return await rh.pages(s, 'get_equity_orders', {'account_number': acct, 'created_at_gte': since}, 'orders')


def last_fill(orders, symbol, side):
    """Newest order on this side with any executed quantity (covers partial fills then cancel)."""
    for o in orders:  # newest first
        if o.get('symbol') == symbol and o.get('side') == side and o.get('average_price') \
                and Decimal(o.get('cumulative_quantity') or '0') > 0:
            return et_date(o['last_transaction_at']), float(o['average_price'])
    return None


def reconcile(orders, held, state, fallback_day):
    """Broker positions are the truth for what is held; fills supply entry dates/prices."""
    holdings, cooldown = dict(state.get('holdings', {})), dict(state.get('cooldown', {}))
    closed = list(state.get('closed', []))
    for sym in list(holdings):
        if sym not in held:
            fill = last_fill(orders, sym, 'sell')
            cooldown[sym] = fill[0] if fill else fallback_day
            h = holdings.pop(sym)
            if fill and h.get('quantity'):
                q = float(h['quantity'])
                closed.append({'symbol': sym, 'entry_date': h['entry_date'], 'entry_fill': h['entry_fill'],
                               'exit_date': fill[0], 'exit_price': fill[1], 'quantity': q,
                               'pnl': round((fill[1] - h['entry_fill']) * q, 2),
                               'pnl_pct': fill[1] / h['entry_fill'] - 1})
    for sym, pos in held.items():
        if sym not in holdings:
            fill = last_fill(orders, sym, 'buy')
            holdings[sym] = ({'entry_date': fill[0], 'entry_fill': fill[1]} if fill else
                             {'entry_date': fallback_day, 'entry_fill': float(pos['average_buy_price']),
                              'entry_source': 'position_average_cost'})
        holdings[sym]['quantity'] = float(pos['quantity'])
    oldest = (date.fromisoformat(fallback_day) - timedelta(days=30)).isoformat()  # cooldown is 5 sessions
    return {'holdings': holdings, 'cooldown': {k: v for k, v in cooldown.items() if v >= oldest},
            'closed': closed[-200:]}


def eval_view(state, signal_day):
    """Same-day fills (after the signal close) are not in the price index yet. Evaluate them as of
    the signal session; persisted state keeps the true dates. Returns (view, fresh symbols)."""
    view, fresh = deepcopy(state), set()
    for sym, h in view['holdings'].items():
        if h['entry_date'] > signal_day:
            h['entry_date'], fresh = signal_day, fresh | {sym}
    for sym, d in view['cooldown'].items():
        if d > signal_day:
            view['cooldown'][sym] = signal_day
    return view, fresh


async def snapshot(s, acct_row):
    acct = acct_row['account_number']
    positions = await rh.pages(s, 'get_equity_positions', {'account_number': acct}, 'positions')
    held = {p['symbol']: p for p in positions if p.get('symbol') in UNIVERSE and Decimal(p['quantity']) > 0}
    port = await rh.call(s, 'get_portfolio', {'account_number': acct})
    approvals = (await rh.call(s, 'get_trade_approvals',
                               {'account_number': acct, 'asset_class': 'ASSET_CLASS_EQUITY'})).get('approvals') or []
    orders = await recent_orders(s, acct)
    in_flight = {o['symbol'] for o in orders if o.get('state') in OPEN_STATES}
    for ap in approvals:
        in_flight.add(ap.get('symbol') or '*unknown*')
    cash = Decimal(port['cash'])
    if acct_row.get('unsettled_funds') is None:  # unknown, not zero: never spend possibly unsettled cash
        settled, unsettled, note = Decimal('0'), cash, 'unsettled funds unknown; buys disabled'
    else:
        unsettled = Decimal(acct_row['unsettled_funds'])
        settled = max(Decimal('0'), min(Decimal(port['buying_power']['unleveraged_buying_power']), cash - unsettled))
        note = None
    return dict(held=held, orders=orders, in_flight=in_flight, approvals=len(approvals), cash=cash,
                settled=settled, unsettled=unsettled, note=note, total_value=port.get('total_value'))


def plan_for(adj, close, signal, state, snap, execution_day):
    view, fresh = eval_view(state, signal.date().isoformat())
    marks = {sym: float(Decimal(p['quantity']) * Decimal(str(close.loc[signal, sym]))) for sym, p in snap['held'].items()}
    equity = snap['settled'] + snap['unsettled'] + sum(Decimal(str(v)) for v in marks.values())
    plan = decide(adj, close, signal, view, {'settled_cash': float(snap['settled']),
                  'unsettled_cash': float(snap['unsettled']), 'positions_value_prior_close': marks},
                  execution_date=execution_day, mode='live')
    for x in [x for x in plan['sells'] if x['symbol'] in fresh]:  # bought this session: judge it tomorrow
        plan['sells'].remove(x)
        plan['skips'].append({'symbol': x['symbol'], 'reason': f"bought today; {x['reason']} re-checked next session"})
    check_plan(plan, snap['held'], equity, snap['settled'])
    return plan, equity


def check_plan(plan, held, equity, settled):
    """Hard limits, independent of the strategy module."""
    spend = Decimal('0')
    for b in plan['buys']:
        amt = Decimal(b['dollar_amount'])
        if b['symbol'] not in UNIVERSE or b['symbol'] in held:
            raise ValueError(f'Illegal buy {b}')
        if amt > MAX_WEIGHT * equity + Decimal('0.01'):
            raise ValueError(f'Buy exceeds {MAX_WEIGHT:.0%} of equity: {b}')
        spend += amt
    if spend > settled + Decimal('0.005'):
        raise ValueError('Buys exceed settled cash')
    for x in plan['sells']:
        if x['symbol'] not in held:
            raise ValueError(f'Sell of a symbol not held: {x}')
    if len(held) - len(plan['sells']) + len(plan['buys']) > MAX_HOLDINGS:
        raise ValueError(f'More than {MAX_HOLDINGS} holdings after plan')


async def submit(s, acct, day, side, symbol, **size):
    args = {'account_number': acct, 'symbol': symbol, 'side': side, 'type': 'market',
            'market_hours': 'regular_hours', 'time_in_force': 'gfd', **size}
    review = await rh.call(s, 'review_equity_order', args, allow_orders=True)
    if review.get('order_checks'):
        return {'status': 'blocked_by_review', 'checks': review['order_checks']}
    ref = str(uuid.uuid5(NS, f'{day}:{symbol}:{side}'))
    placed = await rh.call(s, 'place_equity_order', {**args, 'ref_id': ref}, allow_orders=True)
    return {'status': 'sent_for_approval' if review.get('customer_approval_required') else 'placed',
            'ref_id': ref, 'response': placed}


async def wait_until_sold(s, acct, symbols):
    for _ in range(SELL_WAIT[1]):
        positions = await rh.pages(s, 'get_equity_positions', {'account_number': acct}, 'positions')
        still = {p['symbol'] for p in positions if p.get('symbol') in symbols and Decimal(p['quantity']) > 0}
        if not still:
            return True
        await asyncio.sleep(SELL_WAIT[0])
    return False


def summarize(plan, snap, equity):
    return dict(equity=str(equity), settled_cash=str(snap['settled']), unsettled_cash=str(snap['unsettled']),
                cash_note=snap['note'], in_flight=sorted(snap['in_flight']), diagnostics=plan['diagnostics'],
                holds=plan['holds'], skips=plan['skips'],
                planned=[{'side': 'sell', **x} for x in plan['sells']] + [{'side': 'buy', **b} for b in plan['buys']])


def live_since():
    v = rh.read_json('live_since.json')
    if not v:
        v = {'t': rh.now()}
        rh.atomic_json(rh.STATE / 'live_since.json', v)
    return v['t']


def history(orders):
    since = live_since()
    orders = [o for o in orders if (o.get('created_at') or '') >= since]
    keep = ('symbol', 'side', 'state', 'quantity', 'cumulative_quantity', 'average_price', 'created_at',
            'last_transaction_at', 'agent_initiated')
    rows = [{k: o.get(k) for k in keep} | {'dollar_amount': (o.get('dollar_based_amount') or {}).get('amount')}
            for o in orders if o.get('agent_initiated')]
    return rows[:100]


def log_equity(value, cash):
    with open(rh.STATE / 'equity.jsonl', 'a') as f:
        f.write(json.dumps({'t': rh.now(), 'v': float(value), 'cash': float(cash)}) + '\n')


async def pulse():
    """Read-only live snapshot for the dashboard: account value, positions, quotes. Never orders."""
    async with rh.session() as s:
        a = rh.bound_account((await rh.call(s, 'get_accounts', {}))['accounts'])
        acct = a['account_number']
        port = await rh.call(s, 'get_portfolio', {'account_number': acct})
        positions = await rh.pages(s, 'get_equity_positions', {'account_number': acct}, 'positions')
        q = await rh.call(s, 'get_equity_quotes', {'symbols': list(UNIVERSE)})
    quotes = {}
    for r in q.get('results') or []:
        x = r.get('quote') or {}
        if x.get('symbol') and x.get('last_trade_price'):
            last, prev = float(x['last_trade_price']), float(x.get('adjusted_previous_close') or 0)
            quotes[x['symbol']] = {'last': last, 'prev_close': prev, 'change': last / prev - 1 if prev else None,
                                   'as_of': x.get('venue_last_trade_time')}
    pos = []
    for p in positions:
        qty = float(p.get('quantity') or 0)
        if qty <= 0:
            continue
        last = quotes.get(p['symbol'], {}).get('last') or float(p.get('average_buy_price') or 0)
        cost = float(p.get('average_buy_price') or 0)
        pos.append({'symbol': p['symbol'], 'quantity': qty, 'avg_cost': cost, 'last': last,
                    'value': qty * last, 'unrealized': (last - cost) * qty,
                    'unrealized_pct': last / cost - 1 if cost else None})
    log_equity(port['total_value'], port['cash'])
    return {'t': rh.now(), 'total_value': float(port['total_value']), 'cash': float(port['cash']),
            'positions': pos, 'quotes': quotes, 'result': 'ok'}


def save_prices(adj, signal):
    last = adj.loc[:signal].tail(260)
    rh.atomic_json(rh.STATE / 'prices.json', {
        'dates': [d.date().isoformat() for d in last.index],
        'series': {s: [round(float(v), 4) for v in last[s]] for s in UNIVERSE}})


async def scan():
    """After-close preview: tomorrow's plan, holdings detail and agent order history. Never orders."""
    now = datetime.now(ET)
    through = now.date() if is_session(now.date()) and now.time() >= CLOSE_FINAL else session_before(now.date())
    state = rh.read_json('strategy_state.json', {'holdings': {}, 'cooldown': {}})
    adj, close = load_prices(through, state)
    signal = adj.index[-1]
    if signal.date() != through:
        return {'scanned_at': now.isoformat(timespec='seconds'), 'result': f'stale data: last close {signal.date()}'}
    async with rh.session() as s:
        a = rh.bound_account((await rh.call(s, 'get_accounts', {}))['accounts'])
        snap = await snapshot(s, a)
        state = reconcile(snap['orders'], snap['held'], state, signal.date().isoformat())
        rh.atomic_json(rh.STATE / 'strategy_state.json', state)
        plan, equity = plan_for(adj, close, signal, state, snap, session_after(through).isoformat())
        rh.atomic_json(rh.STATE / 'history.json', {'updated_at': rh.now(), 'orders': history(snap['orders'])})
    save_prices(adj, signal)
    log_equity(snap['total_value'], snap['cash'])
    trail = strategy_loader.meta().get('trailing_stop')
    holdings = {}
    for sym, h in state['holdings'].items():
        peak = (plan['diagnostics'].get(sym) or {}).get('peak')
        holdings[sym] = {**h, 'quantity': snap['held'][sym]['quantity'], 'close': float(close.loc[signal, sym]),
                         'peak': peak, 'trail_level': peak * (1 - trail) if peak and trail else None}
    return {'scanned_at': now.isoformat(timespec='seconds'), 'signal_date': signal.date().isoformat(),
            'next_session': session_after(through).isoformat(), 'total_value': snap['total_value'],
            'holdings': holdings, 'result': 'ok', **summarize(plan, snap, equity)}


async def trade(dry, force):
    now = datetime.now(ET)
    today = now.date()
    out = {'ran_at': now.isoformat(timespec='seconds'), 'run_date': today.isoformat(), 'dry_run': dry,
           'complete': False, 'orders': []}
    if (rh.STATE / 'KILL').exists():
        return {**out, 'result': 'paused (kill switch on)'}
    if not is_session(today):
        return {**out, 'result': 'market closed today'}
    if not dry and not (WINDOW[0] <= now.time() <= WINDOW[1]):
        return {**out, 'result': f'outside {WINDOW[0]}-{WINDOW[1]} ET window'}
    prev = rh.read_json('last_run.json') or {}
    if not dry and not force and prev.get('run_date') == today.isoformat() and prev.get('complete') \
            and not prev.get('dry_run'):
        return None  # finished today; keep the dashboard showing that run

    state = rh.read_json('strategy_state.json', {'holdings': {}, 'cooldown': {}})
    adj, close = load_prices(session_before(today), state)
    signal = adj.index[-1]
    if signal.date() != session_before(today):
        return {**out, 'result': f'stale data: last close {signal.date()} expected {session_before(today)}'}

    async with rh.session() as s:
        a = rh.bound_account((await rh.call(s, 'get_accounts', {}))['accounts'])
        acct = a['account_number']
        snap = await snapshot(s, a)
        state = reconcile(snap['orders'], snap['held'], state, signal.date().isoformat())
        rh.atomic_json(rh.STATE / 'strategy_state.json', state)  # persist before anything can fail
        plan, equity = plan_for(adj, close, signal, state, snap, today.isoformat())
        out.update(signal_date=signal.date().isoformat(), account_last4=acct[-4:], **summarize(plan, snap, equity))

        sells = [x for x in plan['sells'] if x['symbol'] not in snap['in_flight']]
        for x in sells:
            row = {'side': 'sell', 'symbol': x['symbol'], 'reason': x['reason'],
                   'quantity': qty_str(snap['held'][x['symbol']]['quantity'])}
            row.update({'status': 'dry_run'} if dry else
                       await submit(s, acct, today, 'sell', x['symbol'], quantity=row['quantity']))
            out['orders'].append(row)
        sent = all(o['status'] in ('sent_for_approval', 'placed', 'dry_run') for o in out['orders'])

        buys, wait = plan['buys'], None
        if buys and snap['in_flight']:
            wait = f"orders still in flight ({', '.join(sorted(snap['in_flight']))})"
        elif buys and plan['sells'] and not dry:
            if not sent or not await wait_until_sold(s, acct, {x['symbol'] for x in plan['sells']}):
                wait = 'sales not filled yet (approve them in the app)'
        if wait:
            out['orders'] += [{'side': 'buy', 'symbol': b['symbol'], 'reason': b['reason'],
                               'dollar_amount': b['dollar_amount'], 'status': f'deferred: {wait}'} for b in buys]
        else:
            for b in buys:
                row = {'side': 'buy', 'symbol': b['symbol'], 'reason': b['reason'], 'dollar_amount': b['dollar_amount']}
                row.update({'status': 'dry_run'} if dry else
                           await submit(s, acct, today, 'buy', b['symbol'], dollar_amount=b['dollar_amount']))
                out['orders'].append(row)

    ok = all(o['status'] in ('sent_for_approval', 'placed', 'dry_run') for o in out['orders'])
    out['complete'] = ok and not snap['in_flight']
    n = sum(o['status'] in ('sent_for_approval', 'placed') for o in out['orders'])
    if dry:
        out['result'] = f"dry run: would send {len(out['orders'])} order(s)" if out['orders'] else 'dry run: no orders needed'
        return out
    out['result'] = (
        'no orders needed' if not out['orders'] and not snap['in_flight'] else
        f'sent {n} order(s) to your phone for approval' if ok and not wait else
        f'sent {n} order(s); {wait or "some orders blocked by Robinhood review"}; will retry at 10:30 ET')
    return out


def leaf(e):
    """First real exception inside (possibly nested) ExceptionGroups from the MCP client."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--scan', action='store_true')
    ap.add_argument('--pulse', action='store_true')
    args = ap.parse_args()
    rh.STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = lambda: datetime.now(ET).isoformat(timespec='seconds')
    with open(rh.STATE / 'run.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # scan and trade never overlap
        try:
            out = asyncio.run(pulse() if args.pulse else scan() if args.scan else trade(args.dry_run, args.force))
        except Exception as e:
            root = leaf(e)
            if isinstance(root, rh.ReauthRequired):
                rh.set_status('needs_reauth')
                out = {'ran_at': stamp(), 'result': 'Robinhood needs you to reconnect'}
            else:
                out = {'ran_at': stamp(), 'result': f'error: {type(root).__name__}: {root}'[:400]}
        if out is None:
            print('already finished today')
            return 0
        if args.pulse:
            if out['result'] == 'ok' or not (rh.STATE / 'pulse.json').exists():
                rh.atomic_json(rh.STATE / 'pulse.json', out)
            print(out['result'])
            return 0 if out['result'] == 'ok' else 1
        if args.scan:
            out.setdefault('scanned_at', stamp())
            rh.atomic_json(rh.STATE / 'scan.json', out)
        else:
            rh.atomic_json(rh.STATE / 'last_run.json', out)
            with open(rh.STATE / 'runs.jsonl', 'a') as f:
                f.write(json.dumps({k: v for k, v in out.items() if k != 'diagnostics'}, default=str) + '\n')
        print(json.dumps({k: v for k, v in out.items() if k not in ('diagnostics', 'holdings')}, indent=2, default=str))
        return 1 if out['result'].startswith('error') else 0


if __name__ == '__main__':
    sys.exit(main())
