#!/bin/sh
# RMS sidecar watchdog: keeps the optional reranker (:8800) alive.
# Vector storage and generation are managed by Rama Vector Store Manager.
cd "$(dirname "$0")"
mkdir -p logs

PY="${RAMA_PYTHON:-/opt/anaconda3/bin/python3}"
[ -x "$PY" ] || PY="$(command -v python3)"

rerank_ok() { curl -fsS -m 3 http://127.0.0.1:8800/health >/dev/null 2>&1; }

start_rerank() {
  echo "$(date '+%F %T') watchdog: starting rerank" >> logs/watchdog.log
  (nohup "$PY" rerank_server.py >> logs/rerank.log 2>&1 & echo $! > logs/rerank.pid)
}

while :; do
  rerank_ok || start_rerank
  sleep 5
done
