#!/usr/bin/env sh
# Start the optional reranker sidecar. Vector storage and generation are
# managed by Rama Vector Store Manager, not by RMS.
set -eu
cd "$(dirname "$0")"
mkdir -p logs

rerank_ok() { curl -fsS -m 3 http://127.0.0.1:8800/health >/dev/null 2>&1; }

if rerank_ok; then
  echo "rerank already running on :8800"
else
  echo "starting rerank server on :8800 (model load can take ~30s)"
  PY="${RAMA_PYTHON:-/opt/anaconda3/bin/python3}"
  [ -x "$PY" ] || PY="$(command -v python3)"
  (nohup "$PY" rerank_server.py > logs/rerank.log 2>&1 & echo $! > logs/rerank.pid)
  for i in $(seq 1 120); do rerank_ok && break; sleep 0.5; done
  rerank_ok || { echo "rerank failed to start; see logs/rerank.log" >&2; exit 1; }
fi

# Supervision: watchdog restarts the reranker if it exits later.
if ! pgrep -f "watchdog.sh" >/dev/null 2>&1; then
  (nohup sh watchdog.sh > logs/watchdog.out 2>&1 & echo $! > logs/watchdog.pid)
  echo "watchdog started (logs/watchdog.log)"
fi

echo "reranker ready: http://127.0.0.1:8800"
