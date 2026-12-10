#!/usr/bin/env bash
# Start the local chat and embedding servers for Rama on Apple Silicon (8 GB).
#
#   chat       : port 8080, 2 parallel slots, 4096 tokens per slot
#   embeddings : port 8081, 1 slot
#
# Override model paths with RAMA_CHAT_GGUF or RAMA_EMBED_GGUF, e.g.
#   RAMA_CHAT_GGUF="$PWD/default_model/def lfm 1.7b/default.gguf" ./rama-platform/deploy/mac/start_llama_servers.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
CHAT_GGUF="${RAMA_CHAT_GGUF:-$REPO_ROOT/default_model/default.gguf}"
EMBED_GGUF="${RAMA_EMBED_GGUF:-$REPO_ROOT/default_embedding_model/default.gguf}"
CHAT_ALIAS="rama-chat"                    # must match config.mac.json model.model
EMBED_ALIAS="rama-embed"                  # must match config.mac.json embedding.config
CHAT_PORT=8080
EMBED_PORT=8081
CHAT_CTX=8192                             # total; split across the parallel slots below
CHAT_SLOTS=2
EMBED_CTX=2048

if ! command -v llama-server >/dev/null 2>&1; then
  echo "llama-server not found. Install it with: brew install llama.cpp" >&2
  exit 1
fi
for f in "$CHAT_GGUF" "$EMBED_GGUF"; do
  [[ -f "$f" ]] || { echo "model file missing: $f" >&2; exit 1; }
done

pids=()
names=("chat" "embeddings")
cleanup() {
  trap - EXIT INT TERM
  for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done
  for p in "${pids[@]}"; do wait "$p" 2>/dev/null || true; done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

llama-server -m "$CHAT_GGUF" --alias "$CHAT_ALIAS" \
  --host 127.0.0.1 --port "$CHAT_PORT" \
  -c "$CHAT_CTX" -np "$CHAT_SLOTS" -ngl 99 &
pids+=($!)

llama-server -m "$EMBED_GGUF" --alias "$EMBED_ALIAS" \
  --host 127.0.0.1 --port "$EMBED_PORT" \
  -c "$EMBED_CTX" -np 1 -ngl 99 --embedding &
pids+=($!)

wait_for() {
  local pid=$1 port=$2 name=$3
  for _ in $(seq 1 120); do
    if ! kill -0 "$pid" 2>/dev/null; then
      wait "$pid" || true
      echo "$name server exited before becoming healthy" >&2
      return 1
    fi
    if curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
      echo "$name ready on port $port"
      return 0
    fi
    sleep 1
  done
  echo "$name did not become healthy on port $port" >&2
  return 1
}
wait_for "${pids[0]}" "$CHAT_PORT" "chat"
wait_for "${pids[1]}" "$EMBED_PORT" "embeddings"
echo "Both servers are up. Start Rama with: RAMA_CONFIG=rama-platform/deploy/config.mac.json RAMA_GENERATION_CONCURRENCY=2"
while :; do
  for i in "${!pids[@]}"; do
    if ! kill -0 "${pids[$i]}" 2>/dev/null; then
      if wait "${pids[$i]}"; then status=0; else status=$?; fi
      echo "${names[$i]} server exited" >&2
      [[ "$status" -ne 0 ]] || status=1
      exit "$status"
    fi
  done
  sleep 1
done
