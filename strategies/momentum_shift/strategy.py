# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Stateless frozen momentum rules; all market observations end at signal_date.

Live sizing is the default. Research sizing needs account['sell_proceeds'], a
symbol -> net execution proceeds mapping for every planned sale (supplied by
the replay broker, never inferred from future prices here). Research buy
amounts are floats; live amounts are downward-rounded two-decimal strings.

Previews are not execution records: new entry_fill is always None. Entry dates
and new cooldown dates are execution_date, or None when it is omitted. Replace
placeholders with confirmed fills/dates before using a preview as input state.
Keep all sessions back through each entry/cooldown date in the input history.
"""

from copy import deepcopy
from decimal import Decimal, ROUND_DOWN

import numpy as np
import pandas as pd


UNIVERSE = ('SPY', 'QQQ', 'IWM', 'EFA', 'EEM', 'IEF', 'TLT', 'GLD', 'VNQ')
ENTRY = 'enter_top_two_eligible'
CASH_SKIP = 'insufficient_settled_cash_or_allocation'


def _session(index, value, label):
    if value is None or pd.isna(value) or pd.Timestamp(value) not in index:
        raise ValueError(f'{label} must be a session in the supplied history')
    return int(index.get_loc(pd.Timestamp(value)))


def decision_layer(adj_close, raw_close, signal_date, state):
    """Return unsized proposals and diagnostics, without modifying any inputs."""
    holdings, cooldown = state.get('holdings', {}), state.get('cooldown', {})
    if (set(holdings) | set(cooldown)) - set(UNIVERSE):
        raise ValueError('State contains a symbol outside the universe')
    for frame in (adj_close, raw_close):
        if (not isinstance(frame.index, pd.DatetimeIndex)
                or not frame.index.is_monotonic_increasing
                or frame.index.has_duplicates or frame.columns.has_duplicates
                or set(frame.columns) != set(UNIVERSE)):
            raise ValueError('Prices need unique ascending sessions and the ETF universe')
    signal_date = pd.Timestamp(signal_date)
    i = _session(adj_close.index, signal_date, 'signal_date') + 1
    close = adj_close.loc[:signal_date, list(UNIVERSE)]
    raw = raw_close.loc[:signal_date, list(UNIVERSE)]
    if not close.index.equals(raw.index):
        raise ValueError('Adjusted and raw historical sessions must match')
    if len(close) < 253:
        raise ValueError('At least 253 sessions through signal_date are required')
    for frame in (close, raw):
        if not np.isfinite(frame.iloc[-1]).all() or (frame.iloc[-1] <= 0).any():
            raise ValueError('Missing/nonpositive price at signal_date')
    # Missing historical observations must not silently turn into trading signals.
    if not np.isfinite(close.to_numpy()).all() or (close <= 0).any().any():
        raise ValueError('Adjusted history must contain finite positive prices')
    mom = close.iloc[-1] / close.iloc[-253] - 1
    sma = close.rolling(200, min_periods=200).mean().iloc[-1]
    eligible = (mom > 0) & (close.iloc[-1] > sma)
    ranking = sorted((s for s in UNIVERSE if eligible[s]), key=lambda s: (-mom[s], s))
    ranks = {s: j + 1 for j, s in enumerate(ranking)}
    cooldown_i = {s: _session(close.index, d, f'{s} cooldown') for s, d in cooldown.items()}
    diagnostics = {
        s: dict(momentum=float(mom[s]), sma200=float(sma[s]),
                adj_close=float(close.iloc[-1][s]), eligible=bool(eligible[s]),
                rank=ranks.get(s), peak=None) for s in UNIVERSE
    }
    sells, buys, skips, holds, desired = [], [], [], [], set()
    for s, position in holdings.items():
        entry_i = _session(close.index, position.get('entry_date'), f'{s} entry_date')
        fill = position.get('entry_fill')
        entry_raw = float(raw.iloc[entry_i][s])
        if fill is None or not np.isfinite(fill) or fill <= 0 or not np.isfinite(entry_raw) or entry_raw <= 0:
            raise ValueError(f'{s} needs a confirmed positive raw entry fill and close')
        peak = max(float(fill * close.iloc[entry_i][s] / entry_raw),
                   float(close.iloc[entry_i:][s].max()))
        diagnostics[s]['peak'] = peak
        reason = None
        if not eligible[s]:
            reason = 'trend_or_positive_momentum_failed'
        elif close.iloc[-1][s] <= peak * (1 - .08):
            reason = 'trailing_close_exit'
        elif ranks[s] > 3 and i - entry_i >= 5:
            reason = 'rank_below_retention_band'
        if reason:
            sells.append(dict(symbol=s, reason=reason))
            cooldown_i[s] = i
        else:
            holds.append(dict(symbol=s, reason='hold_trend_and_rank'))
            desired.add(s)
    for s in ranking[:2]:
        if s in desired or len(desired) >= 2:
            continue
        if s in cooldown_i and i < cooldown_i[s] + 5:
            skips.append(dict(symbol=s, reason='cooldown'))
            continue
        desired.add(s)
        buys.append(dict(symbol=s, reason=ENTRY))
    return dict(signal_date=signal_date.date().isoformat(), execution_session_index=i,
                sells=sells, buys=buys, skips=skips, holds=holds, diagnostics=diagnostics)


def size_orders(plan, state, account, mode='live'):
    """Size proposals using prior marks; same-day sales never increase cash.

    Research equity replaces sold positions' prior marks with their net proceeds,
    matching engine.run_equity. Live equity includes every position's prior mark.
    """
    if mode not in ('live', 'research'):
        raise ValueError('mode must be live or research')
    values = account['positions_value_prior_close']
    holdings = state.get('holdings', {})
    if set(values) != set(holdings):
        raise ValueError('Prior-close values must cover exactly the holdings')
    cash, unsettled = float(account['settled_cash']), float(account['unsettled_cash'])
    numbers = [cash, unsettled, *values.values()]
    if not np.isfinite(numbers).all() or any(v < 0 for v in numbers):
        raise ValueError('Account amounts must be finite and nonnegative')
    sold = {o['symbol'] for o in plan['sells']}
    deployed = sum(v for s, v in values.items() if s not in sold)
    equity = cash + unsettled + sum(values.values())
    if mode == 'research':
        proceeds = account.get('sell_proceeds', {})
        if not sold <= proceeds.keys():
            raise ValueError('Research sizing requires net sell_proceeds for every sale')
        amounts = [proceeds[s] for s in sold]
        if not np.isfinite(amounts).all() or any(v < 0 for v in amounts):
            raise ValueError('Net sell proceeds must be finite and nonnegative')
        equity = cash + (unsettled + sum(amounts)) + deployed
    buys, skips = [], []
    for proposal in sorted(plan['buys'], key=lambda o: o['symbol']):
        budget = min(.45 * equity, max(0, .90 * equity - deployed), cash)
        if budget < 1:
            skips.append(dict(symbol=proposal['symbol'], reason=CASH_SKIP))
            continue
        amount = budget
        if mode == 'live':
            amount = format(Decimal(str(budget)).quantize(Decimal('.01'), rounding=ROUND_DOWN), '.2f')
            budget = float(amount)
        buys.append(dict(proposal, dollar_amount=amount))
        cash -= budget
        deployed += budget
    return buys, skips


def decide(adj_close: pd.DataFrame, raw_close: pd.DataFrame,
           signal_date: pd.Timestamp, state: dict, account: dict,
           execution_date: str | None = None, mode: str = 'live') -> dict:
    """Plan next-open trades. execution_date is caller-supplied session metadata."""
    if execution_date is not None:
        date = pd.Timestamp(execution_date)
        if pd.isna(date) or date <= pd.Timestamp(signal_date):
            raise ValueError('execution_date must be after signal_date')
        execution_date = date.date().isoformat()
    plan = decision_layer(adj_close, raw_close, signal_date, state)
    plan['buys'], sizing_skips = size_orders(plan, state, account, mode)
    plan['skips'].extend(sizing_skips)
    preview = deepcopy(state)
    preview.setdefault('holdings', {})
    preview.setdefault('cooldown', {})
    for sale in plan['sells']:
        s = sale['symbol']
        del preview['holdings'][s]
        preview['cooldown'][s] = execution_date
    for buy in plan['buys']:
        preview['holdings'][buy['symbol']] = dict(entry_date=execution_date, entry_fill=None)
    plan['new_state_preview'] = preview
    return plan
