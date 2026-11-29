#!/usr/bin/env bash
# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
# Run the kit on your own computer.
#   ./run_local.sh            dashboard at http://127.0.0.1:8780
#   ./run_local.sh scan       after-close scan (read-only)
#   ./run_local.sh pulse      live snapshot (read-only)
#   ./run_local.sh dry-run    full trading run without placing orders
#   ./run_local.sh trade      real trading run (orders go to your phone for approval)
#   ./run_local.sh test       run the tests
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
  || { echo "Python 3.10+ is required (found $("$PY" --version 2>&1)). Set PYTHON=/path/to/python3.12"; exit 1; }

if [ ! -x .venv/bin/python ]; then
  echo "Creating .venv ..."
  "$PY" -m venv .venv
fi
if [ ! -f .venv/.installed ] || [ requirements.txt -nt .venv/.installed ]; then
  echo "Installing requirements ..."
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
  touch .venv/.installed
fi
[ -f config.json ] || cp config.example.json config.json
mkdir -p state && chmod 700 state

case "${1:-web}" in
  web)     exec .venv/bin/uvicorn --app-dir app web:app --host 127.0.0.1 --port "${PORT:-8780}" ;;
  scan)    exec .venv/bin/python app/run.py --scan ;;
  pulse)   exec .venv/bin/python app/run.py --pulse ;;
  dry-run) exec .venv/bin/python app/run.py --dry-run ;;
  trade)   exec .venv/bin/python app/run.py ;;
  test)    exec .venv/bin/python -m unittest discover -s . -p 'test_*.py' -t . ;;
  *) sed -n '2,8p' "$0"; exit 1 ;;
esac
