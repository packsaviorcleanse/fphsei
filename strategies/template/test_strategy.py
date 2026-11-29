import unittest

import numpy as np
import pandas as pd

from .strategy import UNIVERSE, decide


class TemplateTests(unittest.TestCase):
    def setUp(self):
        dates = pd.bdate_range('2024-01-01', periods=260)
        self.up = pd.DataFrame({'SPY': np.linspace(400, 500, len(dates))}, index=dates)
        self.account = {'settled_cash': 1000.0, 'unsettled_cash': 0.0, 'positions_value_prior_close': {}}

    def test_buys_in_uptrend(self):
        plan = decide(self.up, self.up, self.up.index[-1], {'holdings': {}, 'cooldown': {}}, self.account)
        self.assertEqual([b['symbol'] for b in plan['buys']], ['SPY'])
        self.assertEqual(plan['buys'][0]['dollar_amount'], '900.00')
        for key in ('sells', 'buys', 'holds', 'skips', 'diagnostics'):
            self.assertIn(key, plan)

    def test_sells_below_average(self):
        down = self.up.iloc[::-1].set_axis(self.up.index)
        state = {'holdings': {'SPY': {'entry_date': str(down.index[0].date()), 'entry_fill': 500.0}}, 'cooldown': {}}
        account = {**self.account, 'positions_value_prior_close': {'SPY': 900.0}}
        plan = decide(down, down, down.index[-1], state, account)
        self.assertEqual([s['symbol'] for s in plan['sells']], ['SPY'])
        self.assertEqual(plan['buys'], [])

    def test_universe_is_tickers(self):
        self.assertTrue(all(s.isupper() for s in UNIVERSE))


if __name__ == '__main__':
    unittest.main()
