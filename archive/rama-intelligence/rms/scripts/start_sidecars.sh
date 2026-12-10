#!/usr/bin/env sh
# Start the optional reranker. RMS no longer manages vector storage or generation.
set -eu
cd "$(dirname "$0")/.."
mkdir -p rama_data/logs

if curl -fsS "http://127.0.0.1:8800/health" >/dev/null 2>&1; then
  echo "rerank already running on :8800"
else
  echo "starting rerank server on :8800"
  python3 scripts/rerank_server.py >>rama_data/logs/rerank.log 2>&1 &
  echo $! > rama_data/rerank.pid
fi
