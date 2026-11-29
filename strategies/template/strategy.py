"""Template strategy: copy this folder, rename it, and replace the rules with yours.

The example rule (deliberately simple, not a recommendation):
  hold SPY while it closes above its 200-day average, sell when it closes below.

The kit calls decide() once per trading day with closes through the last completed session.
It handles Robinhood, scheduling, approvals and the hard limits. Your job: say what to sell,
what to buy, how much, and why. See docs/STRATEGY_CONTRACT.md.
"""
from decimal import ROUND_DOWN, Decimal

import pandas as pd

UNIVERSE = ('SPY',)          # tickers your strategy may trade (the kit refuses anything else)
WEIGHT = 0.90                # fraction of the account per buy


def decide(adj_close: pd.DataFrame, raw_close: pd.DataFrame, signal_date, state: dict, account: dict,
           execution_date=None, mode='live') -> dict:
    close = adj_close.loc[:pd.Timestamp(signal_date), list(UNIVERSE)]
    if len(close) < 200:
        raise ValueError('Need at least 200 sessions of history')
    sma = close.rolling(200).mean().iloc[-1]
    last = close.iloc[-1]
    holdings = state.get('holdings', {})

    sells, buys, holds, skips, diagnostics = [], [], [], [], {}
    for s in UNIVERSE:
        above = bool(last[s] > sma[s])
        diagnostics[s] = {'momentum': float(last[s] / close[s].iloc[-min(253, len(close))] - 1),
                          'sma200': float(sma[s]), 'adj_close': float(last[s]), 'eligible': above,
                          'rank': 1 if above else None, 'peak': None}
        if s in holdings:
            (holds if above else sells).append({'symbol': s, 'reason': 'above_200_day' if above else 'closed_below_200_day'})
        elif above:
            equity = account['settled_cash'] + account['unsettled_cash'] + sum(account['positions_value_prior_close'].values())
            budget = min(WEIGHT * equity, account['settled_cash'])
            if budget >= 1:
                amount = Decimal(str(budget)).quantize(Decimal('.01'), rounding=ROUND_DOWN)
                buys.append({'symbol': s, 'dollar_amount': f'{amount:.2f}', 'reason': 'closed_above_200_day'})
            else:
                skips.append({'symbol': s, 'reason': 'insufficient_settled_cash_or_allocation'})
    return {'signal_date': str(pd.Timestamp(signal_date).date()), 'sells': sells, 'buys': buys,
            'holds': holds, 'skips': skips, 'diagnostics': diagnostics}
