# Strategy contract

A strategy is a folder in `strategies/` with a `strategy.py`. Set its folder name in `config.json`:

```json
{ "strategy": "my_strategy" }
```

## `strategy.py`

```python
UNIVERSE = ('SPY', 'QQQ')   # tuple of up to 20 uppercase tickers. The kit refuses to trade anything else.

def decide(adj_close, raw_close, signal_date, state, account, execution_date=None, mode='live') -> dict:
    ...
```

### Inputs

| Argument | What it is |
|---|---|
| `adj_close` | pandas DataFrame of daily adjusted closes (dividends included), one column per ticker in `UNIVERSE`, about 3 years, oldest first. Only completed sessions. |
| `raw_close` | Same shape, unadjusted closes. Use it to compare against real fill prices. |
| `signal_date` | The last completed session (a `pd.Timestamp`). Orders go out at the next session's 9:40 ET run. Never look past this date. |
| `state` | `{"holdings": {SYM: {"entry_date": "YYYY-MM-DD", "entry_fill": float, "quantity": float}}, "cooldown": {SYM: "YYYY-MM-DD"}}`. The kit rebuilds holdings from the broker every run; entry dates and prices come from your fills. `cooldown` holds the date each symbol was last sold. |
| `account` | `{"settled_cash": float, "unsettled_cash": float, "positions_value_prior_close": {SYM: float}}`. Only `settled_cash` can be spent. |
| `execution_date` | The date orders will go out, as `"YYYY-MM-DD"`. |
| `mode` | Always `"live"` from the kit. |

### Output

```python
{
  "sells": [{"symbol": "QQQ", "reason": "trailing_close_exit"}],             # sells the whole position
  "buys":  [{"symbol": "SPY", "dollar_amount": "450.00", "reason": "..."}],   # string, 2 decimals
  "holds": [{"symbol": "...", "reason": "..."}],                              # optional, shown on the dashboard
  "skips": [{"symbol": "...", "reason": "..."}],                              # optional
  "diagnostics": {SYM: {"momentum": float, "sma200": float, "adj_close": float,
                        "eligible": bool, "rank": int | None, "peak": float | None}}
}
```

`diagnostics` feeds the scan table on the dashboard. Fill what makes sense for your rules; `momentum` is shown as the 12-month column and `rank` orders the list. `peak` drives the trailing-stop bar if your `strategy.json` sets `trailing_stop`.

`reason` strings show on the dashboard and in the run log. Any text works.

## `strategy.json` (optional)

```json
{
  "name": "My Strategy",
  "tagline": "One line about it",
  "trailing_stop": 0.08,
  "limits": {"max_position_weight": 0.45, "max_holdings": 2},
  "names": {"SPY": "S&P 500"},
  "rules": [{"label": "Buy", "title": "Short headline", "text": "One or two sentences."}],
  "disclosure": "Footer text: backtest summary and risks."
}
```

## `backtest.json` (optional)

Adds the BACKTEST tab: `{"label", "dates": [...], "strategy": [...], "benchmark": [...] (optional), "benchmark_label", "note", "trades": [{"symbol","entry","exit","pnl","pnl_pct","days"}]}`.

## What the kit enforces no matter what your strategy says

- Only tickers in `UNIVERSE`, only in the connected agent account.
- No buy above `max_position_weight` of the account, never more than `max_holdings` positions.
- Buys spend settled cash only. No margin. If Robinhood can't confirm what's settled, no buys.
- Sells go first; buys wait until those sells have actually filled.
- No new orders for a ticker while an earlier order or approval for it is still open.
- One run per day (with a 10:30 ET retry if something was waiting on you), a pause switch, and every run logged.
- With trade approvals on in the Robinhood app, nothing executes until you tap approve.

## Test it before it trades

1. `./run_local.sh test`
2. `./run_local.sh scan` and look at "Next session plan" on the dashboard.
3. `./run_local.sh dry-run` runs the whole trading path without placing orders.


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
