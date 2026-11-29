# Momentum Shift (example strategy)

Daily ETF momentum with an 8% closing-price trailing exit.

## Rules

- **Universe:** SPY, QQQ, IWM, EFA, EEM, IEF, TLT, GLD, VNQ.
- **Signal:** after each close. Orders go out at the next session's 9:40 ET run.
- **Eligible:** 252-session total return above zero and close above its 200-session moving average (adjusted closes).
- **Entries:** the top two eligible ETFs by 252-session return, 45% of account equity each, at most 90% invested at entry, settled cash only. No topping up.
- **Exits:** trend or positive momentum fails; or the close is 8% or more below the highest close since entry (the entry fill seeds the peak); or the ETF ranks below third after at least 5 sessions held.
- **Cooldown:** no re-entry for 5 sessions after an exit.

Close-based exits don't cap a loss at 8%: overnight gaps can be larger.

## Backtest (hypothetical)

January 2023 to December 2025, $500 start, 5 bps slippage, after fees:

| | Momentum Shift | S&P 500 total return |
|---|---|---|
| Ending value | $743.66 (+48.7%) | $930.57 (+86.1%) |
| Max drawdown | -10.0% | deeper |
| Trades | 37, 49% winners | |

It trailed the index over this bull market, with much smaller drawdowns. The rules were chosen after seeing earlier data, so treat this as exploratory, not proof of future results.

## Tests

`./run_local.sh test` runs the rule tests. The full research replay (which matches the original research orders row for row) needs the research snapshot; set `MOMENTUM_RESEARCH_DIR` to it to run that test.


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
