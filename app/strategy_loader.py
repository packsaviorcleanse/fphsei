# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Load the strategy named in config.json from strategies/<name>/.

A strategy folder holds:
  strategy.py    UNIVERSE (tuple of tickers) and decide(...)  -- see docs/STRATEGY_CONTRACT.md
  strategy.json  name, tagline, rules, limits, trailing_stop (optional, shown on the dashboard)
  backtest.json  optional; enables the BACKTEST tab
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
DEFAULT_LIMITS = {'max_position_weight': 0.45, 'max_holdings': 2}


def config():
    p = KIT / 'config.json'
    return json.loads(p.read_text()) if p.exists() else {'strategy': 'momentum_shift'}


def valid_name(name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_]{1,64}', name):
        raise ValueError(f'Strategy name {name!r} must be letters, digits and underscores')
    return name


def strategy_name():
    return valid_name(os.environ.get('KIT_STRATEGY') or config().get('strategy') or 'momentum_shift')


def strategy_dir(name=None):
    d = KIT / 'strategies' / (valid_name(name) if name else strategy_name())
    if not (d / 'strategy.py').is_file():
        raise FileNotFoundError(f'No strategy.py in {d}. Check "strategy" in config.json.')
    return d


def load(name=None):
    d = strategy_dir(name)
    spec = importlib.util.spec_from_file_location(f'kit_strategy_{d.name}', d / 'strategy.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    universe = getattr(module, 'UNIVERSE', None)
    if not isinstance(universe, (tuple, list)) or not universe or not all(
            isinstance(s, str) and re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,9}', s) for s in universe):
        raise ValueError(f'{d.name}: UNIVERSE must be a non-empty tuple of uppercase tickers')
    if len(universe) > 20:
        raise ValueError(f'{d.name}: keep UNIVERSE to 20 tickers or fewer (Robinhood quote batch size)')
    if not callable(getattr(module, 'decide', None)):
        raise ValueError(f'{d.name}: strategy.py must define decide(...)')
    return module


def meta(name=None):
    d = strategy_dir(name)
    p = d / 'strategy.json'
    m = json.loads(p.read_text()) if p.exists() else {}
    m.setdefault('name', d.name.replace('_', ' ').title())
    m.setdefault('tagline', '')
    m.setdefault('rules', [])
    m.setdefault('names', {})
    m['limits'] = {**DEFAULT_LIMITS, **m.get('limits', {})}
    m['has_backtest'] = (d / 'backtest.json').is_file()
    return m


def limits(name=None):
    return meta(name)['limits']


def backtest(name=None):
    p = strategy_dir(name) / 'backtest.json'
    return json.loads(p.read_text()) if p.is_file() else None
