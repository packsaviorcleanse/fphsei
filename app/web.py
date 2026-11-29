# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Private dashboard + LVL-style Robinhood connect flow. Served on 127.0.0.1 behind Caddy basic auth."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

import rh
import strategy_loader

KILL = rh.STATE / 'KILL'
HINTS = {
    'bad_url': "That isn't a web address. Copy the whole address bar from the page you landed on after Allow.",
    'missing_code': 'That address has no connection code. Copy it from the page that says it can\'t connect (it starts with http://localhost).',
    'robinhood_page': "That's a Robinhood page, not the one after Allow. Finish Robinhood's steps until it sends you to a page that won't load.",
    'state_mismatch': 'That address is from an earlier try. Tap Reopen, Allow again, and paste the newest address.',
    'robinhood_error': 'Robinhood reported the connection was declined or failed. Start again.',
    'no_pending_handshake': 'No connection in progress. Tap Connect Robinhood first.',
    'already_submitted': 'That connection is already being finished. Wait a moment and refresh.',
}
pending: dict = {}
scanning: dict = {}


def recent_runs(n=30):
    p = rh.STATE / 'runs.jsonl'
    if not p.exists():
        return []
    rows = [json.loads(x) for x in p.read_text().splitlines()[-n:] if x.strip()]
    return [{k: r.get(k) for k in ('ran_at', 'result', 'orders', 'signal_date')} for r in reversed(rows)]


async def scan_now(request):
    p = scanning.get('p')
    if p and p.returncode is None:
        return JSONResponse({'started': False, 'note': 'scan already running'})
    scanning['p'] = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).with_name('run.py')), '--scan',
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, cwd=str(Path(__file__).parent))
    return JSONResponse({'started': True})


def equity_series(max_points=600):
    p = rh.STATE / 'equity.jsonl'
    rows = [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []
    step = max(1, len(rows) // max_points)
    return rows[::step] + (rows[-1:] if rows and (len(rows) - 1) % step else [])


async def series(request):
    return JSONResponse({'equity': equity_series(), 'prices': rh.read_json('prices.json'),
                         'backtest': strategy_loader.backtest(), 'meta': strategy_loader.meta()})


async def index(request):
    return FileResponse(Path(__file__).with_name('index.html'))


async def status(request):
    return JSONResponse({
        'connection': rh.read_json('connection.json', {'status': 'not_connected'}),
        'account': rh.read_json('account.json'),
        'strategy_state': rh.read_json('strategy_state.json', {'holdings': {}, 'cooldown': {}}),
        'last_run': rh.read_json('last_run.json'),
        'scan': rh.read_json('scan.json'),
        'pulse': rh.read_json('pulse.json'),
        'history': rh.read_json('history.json', {}).get('orders', []),
        'runs': recent_runs(),
        'scan_running': bool(scanning.get('p') and scanning['p'].returncode is None),
        'killed': KILL.exists(),
        'connect_in_progress': bool(pending.get('h') and not pending['h'].task.done()),
    })


async def connect_start(request):
    old = pending.pop('h', None)
    if old and not old.task.done():
        old.task.cancel()
    h = rh.Handshake()
    h.task = asyncio.create_task(h.run())
    pending['h'] = h
    try:
        await asyncio.wait_for(h.url_ready.wait(), timeout=45)
    except asyncio.TimeoutError:
        return JSONResponse({'error': 'Robinhood did not respond. Try again.'}, status_code=504)
    if not h.url:
        return JSONResponse({'error': rh.read_json('connection.json', {}).get('error', 'connect_failed')},
                            status_code=502)
    return JSONResponse({'url': h.url})


async def connect_finish(request):
    h = pending.get('h')
    if not h or h.task.done():
        return JSONResponse({'error': HINTS['no_pending_handshake']}, status_code=409)
    body = await request.json()
    err = h.submit(str(body.get('url', '')))
    if err and err != 'robinhood_error':
        return JSONResponse({'error': HINTS[err]}, status_code=400)
    try:
        await asyncio.wait_for(asyncio.shield(h.task), timeout=90)
    except asyncio.TimeoutError:
        return JSONResponse({'error': 'Still finishing; refresh in a minute.'}, status_code=504)
    conn = rh.read_json('connection.json', {})
    if err:
        return JSONResponse({'error': HINTS[err], 'connection': conn}, status_code=400)
    return JSONResponse({'connection': conn, 'account': rh.read_json('account.json')})


async def kill(request):
    on = bool((await request.json()).get('on'))
    KILL.touch(mode=0o600) if on else KILL.unlink(missing_ok=True)
    return JSONResponse({'killed': KILL.exists()})


app = Starlette(routes=[
    Route('/', index), Route('/api/status', status), Route('/api/series', series),
    Route('/api/connect/start', connect_start, methods=['POST']),
    Route('/api/connect/finish', connect_finish, methods=['POST']),
    Route('/api/kill', kill, methods=['POST']),
    Route('/api/scan', scan_now, methods=['POST']),
])
