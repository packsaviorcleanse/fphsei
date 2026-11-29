"""Offline signal, live sizing, and frozen research accounting regression tests."""

from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sys
import os
import unittest

import numpy as np
import pandas as pd

from .strategy import CASH_SKIP, UNIVERSE, decide, decision_layer, size_orders


class StrategyTests(unittest.TestCase):
    def setUp(self):
        self.dates = pd.bdate_range('2020-01-01', periods=280)
        self.adj = pd.DataFrame(50., index=self.dates, columns=UNIVERSE)
        self.adj['SPY'] = np.linspace(50, 100, len(self.dates))
        self.adj['QQQ'] = np.linspace(50, 90, len(self.dates))
        self.raw = self.adj * 2
        self.state = dict(holdings={}, cooldown={})
        self.account = dict(settled_cash=500., unsettled_cash=0., positions_value_prior_close={})

    def run_plan(self, index=270, **kwargs):
        return decide(self.adj, self.raw, self.dates[index], self.state, self.account, **kwargs)

    def hold(self, symbol='SPY', entry=260, fill=None):
        self.state['holdings'][symbol] = dict(
            entry_date=str(self.dates[entry].date()),
            entry_fill=float(self.raw.iloc[entry][symbol]) if fill is None else fill)
        self.account['positions_value_prior_close'][symbol] = 225.

    def test_no_lookahead_and_no_input_mutation(self):
        self.hold()
        state, account = deepcopy(self.state), deepcopy(self.account)
        adj, raw = self.adj.copy(), self.raw.copy()
        expected = self.run_plan()
        self.adj.iloc[271:] = np.nan
        self.raw.iloc[271:] = -100000.
        self.assertEqual(self.run_plan(), expected)
        self.assertEqual(decide(adj.iloc[:271], raw.iloc[:271], self.dates[270],
                                state, account), expected)
        self.assertEqual(self.state, state)
        self.assertEqual(self.account, account)
        expected['new_state_preview']['holdings']['SPY']['entry_fill'] = -1
        self.assertEqual(self.state, state)

    def test_momentum_sma_and_symbol_tiebreak(self):
        self.adj['QQQ'] = self.adj['SPY']
        result = self.run_plan(252)
        d = result['diagnostics']
        self.assertEqual(d['QQQ']['rank'], 1)
        self.assertEqual(d['SPY']['rank'], 2)
        self.assertAlmostEqual(d['SPY']['momentum'], self.adj.SPY.iloc[252] / self.adj.SPY.iloc[0] - 1)
        self.assertAlmostEqual(d['SPY']['sma200'], self.adj.SPY.iloc[53:253].mean())
        self.assertFalse(d['GLD']['eligible'])
        self.assertIsNone(d['GLD']['rank'])
        self.assertEqual(result['execution_session_index'], 253)

    def test_cooldown_blocks_five_sessions(self):
        self.state['cooldown']['SPY'] = str(self.dates[260].date())
        for execution in range(261, 265):
            with self.subTest(execution=execution):
                result = self.run_plan(execution - 1)
                self.assertIn(dict(symbol='SPY', reason='cooldown'), result['skips'])
                self.assertNotIn('SPY', [b['symbol'] for b in result['buys']])
        self.assertIn('SPY', [b['symbol'] for b in self.run_plan(264)['buys']])

    def test_trailing_exit_exactly_eight_percent_and_same_day_cooldown(self):
        self.adj.loc[self.dates[260]:, 'SPY'] = 95.
        # Raw slipped fill 200 converts to adjusted peak 100, above every close.
        self.raw.loc[self.dates[260], 'SPY'] = 190.
        self.hold(fill=200.)
        self.adj.loc[self.dates[270], 'SPY'] = 92.000001
        self.assertEqual(self.run_plan()['sells'], [])
        self.adj.loc[self.dates[270], 'SPY'] = 100 * (1 - .08)
        result = self.run_plan(execution_date=str(self.dates[271].date()))
        self.assertEqual(result['sells'], [dict(symbol='SPY', reason='trailing_close_exit')])
        self.assertEqual(result['diagnostics']['SPY']['peak'], 100.)
        self.assertIn(dict(symbol='SPY', reason='cooldown'), result['skips'])
        self.assertNotIn('SPY', result['new_state_preview']['holdings'])
        self.assertEqual(result['new_state_preview']['cooldown']['SPY'], str(self.dates[271].date()))

    def test_peak_uses_all_closes_since_entry_only(self):
        self.hold()
        self.adj.loc[self.dates[259], 'SPY'] = 1000.
        self.adj.loc[self.dates[265], 'SPY'] = 110.
        self.assertEqual(self.run_plan()['diagnostics']['SPY']['peak'], 110.)

    def test_exit_precedence_and_minimum_rank_hold(self):
        for s, end in [('QQQ', 160), ('IWM', 150), ('EFA', 140)]:
            self.adj[s] = np.linspace(50, end, len(self.dates))
        self.hold(entry=266)
        self.assertEqual(self.run_plan(269)['sells'], [])  # execution 270, held four
        self.assertEqual(self.run_plan(270)['sells'][0]['reason'], 'rank_below_retention_band')
        self.state['holdings']['SPY']['entry_fill'] = 240.
        self.assertEqual(self.run_plan(269)['sells'][0]['reason'], 'trailing_close_exit')
        self.adj.loc[self.dates[269], 'SPY'] = 40.
        self.assertEqual(self.run_plan(269)['sells'][0]['reason'], 'trend_or_positive_momentum_failed')

    def test_live_sizing_rounds_down_and_sorts_buys(self):
        self.account['settled_cash'] = 500.019
        result = self.run_plan()
        self.assertEqual([(b['symbol'], b['dollar_amount']) for b in result['buys']],
                         [('QQQ', '225.00'), ('SPY', '225.00')])
        for cash in [0, .99, 1, 1.99, 2.01, 10.009, 500.019]:
            with self.subTest(cash=cash):
                self.account.update(settled_cash=cash, unsettled_cash=1000.)
                buys = self.run_plan()['buys']
                spent = sum(Decimal(b['dollar_amount']) for b in buys)
                self.assertLessEqual(spent, Decimal(str(cash)))
                self.assertTrue(all(Decimal(b['dollar_amount']) >= 1 for b in buys))
        self.account.update(settled_cash=.99, unsettled_cash=1000.)
        self.assertEqual(self.run_plan()['skips'], [dict(symbol=s, reason=CASH_SKIP) for s in ['QQQ', 'SPY']])

    def test_live_gross_limit_and_no_topups(self):
        self.hold()
        self.account.update(settled_cash=100., unsettled_cash=0., positions_value_prior_close={'SPY': 900.})
        result = self.run_plan()
        self.assertEqual(result['buys'], [])
        self.assertEqual(result['skips'], [dict(symbol='QQQ', reason=CASH_SKIP)])
        self.assertEqual(result['holds'], [dict(symbol='SPY', reason='hold_trend_and_rank')])
        self.account.update(settled_cash=200., positions_value_prior_close={'SPY': 800.})
        self.assertEqual(self.run_plan()['buys'][0]['dollar_amount'], '100.00')

    def test_live_and_research_equity_and_sale_cash(self):
        plan = dict(sells=[dict(symbol='SPY')], buys=[dict(symbol='QQQ', reason='test')])
        state = dict(holdings={'SPY': {}})
        account = dict(settled_cash=1000., unsettled_cash=50.,
                       positions_value_prior_close={'SPY': 200.}, sell_proceeds={'SPY': 400.123})
        self.assertEqual(size_orders(plan, state, account)[0][0]['dollar_amount'], '562.50')
        self.assertEqual(size_orders(plan, state, account, 'research')[0][0]['dollar_amount'], .45 * 1450.123)
        account['settled_cash'] = .99
        for mode in ['live', 'research']:
            self.assertEqual(size_orders(plan, state, account, mode),
                             ([], [dict(symbol='QQQ', reason=CASH_SKIP)]))

    def test_preview_placeholders(self):
        result = self.run_plan()
        self.assertEqual(result['new_state_preview']['holdings']['SPY'], dict(entry_date=None, entry_fill=None))
        date = str(self.dates[271].date())
        result = self.run_plan(execution_date=date)
        self.assertEqual(result['new_state_preview']['holdings']['SPY'], dict(entry_date=date, entry_fill=None))
        with self.assertRaises(ValueError):
            decide(self.adj, self.raw, self.dates[271], result['new_state_preview'], self.account)

    def test_guards(self):
        for frame_name in ['adj', 'raw']:
            for symbol in UNIVERSE:
                with self.subTest(frame=frame_name, symbol=symbol):
                    frame = getattr(self, frame_name)
                    value = frame.at[self.dates[270], symbol]
                    frame.at[self.dates[270], symbol] = np.nan
                    with self.assertRaises(ValueError):
                        self.run_plan()
                    frame.at[self.dates[270], symbol] = value
        with self.assertRaises(ValueError):
            self.run_plan(251)  # future rows cannot satisfy minimum history
        for field in ['holdings', 'cooldown']:
            self.state[field]['INVALID'] = {}
            with self.assertRaises(ValueError):
                self.run_plan()
            del self.state[field]['INVALID']
        with self.assertRaises(ValueError):
            self.run_plan(mode='invalid')
        with self.assertRaises(ValueError):
            self.run_plan(execution_date=str(self.dates[270].date()))
        with self.assertRaises(ValueError):
            decide(self.adj.iloc[::-1], self.raw, self.dates[270], self.state, self.account)
        with self.assertRaises(ValueError):
            decide(self.adj.drop(columns='SPY'), self.raw, self.dates[270], self.state, self.account)
        self.state['cooldown']['SPY'] = None
        with self.assertRaises(ValueError):
            self.run_plan()


RESEARCH = Path(os.environ.get('MOMENTUM_RESEARCH_DIR', ''))


@unittest.skipUnless(os.environ.get('MOMENTUM_RESEARCH_DIR') and (RESEARCH / 'research_snapshot').is_dir(),
                     'set MOMENTUM_RESEARCH_DIR to the daily_momentum_trailing research folder to run the replay')
class ResearchReplayTests(unittest.TestCase):
    def test_replay_frozen_orders_and_final_equity(self):
        root = RESEARCH
        research = root / 'research_snapshot'
        # The frozen tree is read-only, including Python bytecode caches.
        old_bytecode, old_path = sys.dont_write_bytecode, sys.path[:]
        try:
            sys.dont_write_bytecode = True
            sys.path.insert(0, str(research))
            from tournament.data import Market
            from tournament.engine import settlement_lag, cash_settlement_index
        finally:
            sys.path[:] = old_path
            sys.dont_write_bytecode = old_bytecode
        cfg = json.loads((research / 'config.json').read_text())
        market = Market(research, cfg)
        adj = market.close.loc[:, list(UNIVERSE)]
        raw = pd.DataFrame({s: market.frames[s]['Close'] for s in UNIVERSE})
        ids = np.flatnonzero((market.calendar >= '2023-01-01') & (market.calendar <= '2025-12-31'))
        cash, holdings, pending, orders = cfg['initial_cash'], {}, [], []
        state = dict(holdings={}, cooldown={})
        slip, fee = cfg['equity_slippage_bps'] / 10000, cfg['sell_fee_bps'] / 10000
        self.assertEqual(cfg['equity_commission'], 0)
        self.assertEqual(cfg['minimum_order_dollars'], 1)
        for i in ids:
            date, prev = market.calendar[i], market.calendar[i - 1]
            date_string = date.date().isoformat()
            cash += sum(value for settle, value in pending if settle <= i)
            pending = [(settle, value) for settle, value in pending if settle > i]
            # Broker quotes net sale proceeds; no open prices enter the signals.
            signals = decision_layer(adj, raw, prev, state)
            sale_symbols = [o['symbol'] for o in signals['sells']]
            account = dict(settled_cash=cash, unsettled_cash=sum(v for _, v in pending),
                           positions_value_prior_close={s: p['units'] * market.price(s, prev, 'aclose')
                                                       for s, p in holdings.items()},
                           sell_proceeds={})

            def proceeds(symbol):
                gross = holdings[symbol]['units'] * (market.price(symbol, date, 'aopen') * (1 - slip))
                return gross - gross * fee

            account['sell_proceeds'] = {s: proceeds(s) for s in sale_symbols}
            plan = decide(adj, raw, prev, state, account, execution_date=date_string, mode='research')
            if i == ids[-1]:
                # Predeclared engine terminal liquidation overrides strategy orders.
                plan['sells'] = [dict(symbol=s, reason='scheduled_terminal_liquidation') for s in holdings]
                plan['buys'], plan['skips'] = [], []
            for order in plan['sells']:
                s = order['symbol']
                pending.append((cash_settlement_index(market, i, settlement_lag(date)), proceeds(s)))
                del holdings[s]
                del state['holdings'][s]
                state['cooldown'][s] = date_string
                orders.append((date_string, s, 'sell'))
            # The research ledger records allocation skips, but not cooldowns.
            allocations = [(b['symbol'], 'buy', b) for b in plan['buys']]
            allocations += [(s['symbol'], 'skip', s) for s in plan['skips'] if s['reason'] == CASH_SKIP]
            for s, side, order in sorted(allocations):
                orders.append((date_string, s, side))
                if side == 'skip':
                    continue
                budget = order['dollar_amount']
                fill = market.price(s, date, 'aopen') * (1 + slip)
                cash -= budget
                holdings[s] = dict(units=budget / fill)
                state['holdings'][s] = dict(entry_date=date_string,
                                            entry_fill=fill / market.frames[s].at[date, 'factor'])
            self.assertGreaterEqual(cash, -1e-7)
        expected = pd.read_csv(root / 'runs/orders.csv')
        self.assertEqual(orders, list(expected[['date', 'symbol', 'side']].itertuples(index=False, name=None)))
        self.assertEqual(holdings, {})
        final_equity = cash + sum(value for _, value in pending)
        self.assertAlmostEqual(final_equity, 743.661926, delta=1e-6)


if __name__ == '__main__':
    unittest.main()
