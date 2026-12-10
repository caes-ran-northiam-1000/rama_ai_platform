#!/usr/bin/env bash
# macOS / Linux launcher. Creates a Python 3.14 venv on first run, builds the web app if Node is present,
# then serves on the LAN. Usage:  ./deploy/start.sh [--lan]
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3.14}"
command -v "$PY" >/dev/null || { echo "Python 3.14 not found. Install from python.org or: brew install python@3.14"; exit 1; }
if [ ! -x .venv/bin/python ]; then
  "$PY" -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -e ".[epub,xlsx]"
fi
if [ ! -f frontend/dist/index.html ]; then
  if command -v npm >/dev/null; then (cd frontend && npm install --no-audit --no-fund && npm run build)
  else echo "Node.js not found and frontend/dist is missing: install Node 20+ or copy a prebuilt dist/."; exit 1; fi
fi
export RAMA_PROJECT_ROOT="${RAMA_PROJECT_ROOT:-$PWD/runtime}"
mkdir -p "$RAMA_PROJECT_ROOT"
[ -f "$RAMA_PROJECT_ROOT/config.json" ] || cp deploy/config.example.json "$RAMA_PROJECT_ROOT/config.json"
if [ "${1:-}" = "--lan" ]; then
  IP=$( (ipconfig getifaddr en0 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}') )
  export RAMA_HOST=0.0.0.0 RAMA_ALLOWED_HOSTS="${RAMA_ALLOWED_HOSTS:-localhost,127.0.0.1,$IP,$(hostname)}"
  echo "LAN mode: open http://$IP:8767 on other devices. Use TLS (see README) before real passwords cross the network."
fi
exec .venv/bin/rama-server serve
