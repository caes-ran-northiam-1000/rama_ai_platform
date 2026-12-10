# Running Rama locally on an 8 GB Apple Silicon Mac

This setup runs two `llama-server` processes (chat and embeddings) with Metal
acceleration and points Rama at them through its OpenAI-compatible backend.
Nothing is loaded in-process, so the model's memory is released when the
servers stop.

## 1. Install

    brew install llama.cpp

## 2. Use the existing models

The launcher defaults to the GGUFs already in this repository:

- Chat: `default_model/default.gguf` (about 447 MB)
- Embeddings: `default_embedding_model/default.gguf` (about 241 MB)

The embedding file is byte-identical to the one used to build the local vector
index. The profile keeps the index's exact embedding-model tag so semantic
retrieval continues to find its existing vectors. To use different files,
override them with `RAMA_CHAT_GGUF` and `RAMA_EMBED_GGUF`; only change the
embedding model after rebuilding the vector index.

## 3. Start the servers

    ./rama-platform/deploy/mac/start_llama_servers.sh

## 4. Check them

    python3 rama-platform/deploy/mac/check_stack.py

## 5. Start Rama

From the repository root, run the usual backend command with this profile:

    RAMA_CONFIG="$PWD/rama-platform/deploy/config.mac.json" RAMA_GENERATION_CONCURRENCY=2 rama-platform/.venv/bin/rama-server --root "$PWD" serve --port 8798

The profile sets concurrency to two and restricts model connections to loopback.
`RAMA_GENERATION_CONCURRENCY=2` matches the two chat slots. Raising it without
raising `-np` only adds queueing. Stop the launcher with Ctrl-C to stop both
model servers.
The checker verifies that the embedding endpoint returns 640 dimensions;
override the expected value with `RAMA_EXPECT_EMBED_DIM` only if you have rebuilt
the index with a different embedding model.

## Limits on this machine

- Expect one or two answers at a time. Each slot gets 4096 tokens of context.
- Long conversations with large retrieved context will be cut to fit.
- 8 GB is shared with macOS and your other apps. Close heavy apps before
  starting the servers. If the Mac starts swapping, switch to a smaller model
  such as Qwen2.5-1.5B-Instruct.
- This setup is for personal use and development. It is not a multi-user
  production server.
