#!/bin/zsh
# Double-clickable fallback launcher for the Rama Launchpad GUI.
ROOT="$(cd "$(dirname "$0")" && pwd)"
export RAMA_ROOT="$ROOT"
PYTHON="/opt/anaconda3/bin/python3"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="$(command -v python3)"
fi
exec "$PYTHON" "$ROOT/tools/rama_launchpad/main.py"
