# free signals: https://194-242-56-10.sslip.io/m/gh
import shutil
import sys
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / 'app'))
import strategy_loader  # noqa: E402


class LoaderTests(unittest.TestCase):
    def test_bundled_strategies_load(self):
        for name in ('momentum_shift', 'template'):
            m = strategy_loader.load(name)
            self.assertTrue(callable(m.decide))
            meta = strategy_loader.meta(name)
            self.assertIn('max_holdings', meta['limits'])
        self.assertTrue(strategy_loader.meta('momentum_shift')['has_backtest'])
        self.assertFalse(strategy_loader.meta('template')['has_backtest'])

    def test_missing_strategy_is_clear(self):
        with self.assertRaises(FileNotFoundError):
            strategy_loader.load('does_not_exist')

    def test_bad_name_rejected(self):
        with self.assertRaises(ValueError):
            strategy_loader.load('../etc')

    def test_strategy_without_decide_rejected(self):
        d = KIT / 'strategies' / '_tmp_broken'
        d.mkdir(exist_ok=True)
        try:
            (d / 'strategy.py').write_text("UNIVERSE = ('SPY',)\n")
            with self.assertRaises(ValueError):
                strategy_loader.load('_tmp_broken')
            (d / 'strategy.py').write_text("UNIVERSE = ('spy lower',)\ndef decide(*a, **k): pass\n")
            with self.assertRaises(ValueError):
                strategy_loader.load('_tmp_broken')
        finally:
            shutil.rmtree(d)


if __name__ == '__main__':
    unittest.main()
