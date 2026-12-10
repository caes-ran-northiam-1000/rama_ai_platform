#!/usr/bin/env python3
"""Manually generate a model-specific vector store from knowledge_store/chunks.jsonl."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rama-platform" / "backend"))

from rama_server.rag.file_store import generate_vector_store  # noqa: E402


def embedding_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base if base.endswith("/embeddings") else f"{base}/v1/embeddings"


def call_embeddings(url: str, model: str, texts: list[str], api_key: str | None):
    # Keep individual inputs within the configured 512-token embedding context.
    bounded = [str(text)[:2000] for text in texts]
    payload = json.dumps({"model": model, "input": bounded}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.loads(response.read())
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Embedding request failed: {exc}") from exc
    items = data.get("data")
    if not isinstance(items, list) or len(items) != len(texts):
        raise RuntimeError("Embedding response must contain one data item per input.")
    items.sort(key=lambda item: int(item.get("index", 0)))
    vectors = [item.get("embedding") for item in items]
    if any(not isinstance(vector, list) for vector in vectors):
        raise RuntimeError("Embedding response contains a missing or invalid vector.")
    return vectors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--knowledge-store", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True,
                        help="Vector-store root; the model folder is created beneath it.")
    parser.add_argument("--model", required=True)
    parser.add_argument("--dimensions", type=int, required=True)
    parser.add_argument("--base-url", default=os.environ.get("RAMA_EMBEDDING_URL"))
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument(
        "--rebuild-changed-only", action="store_true",
        help="Reuse unchanged vectors from an existing complete store.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    base_url = args.base_url or "http://127.0.0.1:8081"
    url = embedding_url(base_url)
    key = os.environ.get("RAMA_EMBEDDING_API_KEY") or os.environ.get("RAMA_OPENAI_API_KEY")

    async def embed_batch(texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(call_embeddings, url, args.model, texts, key)

    try:
        result = asyncio.run(generate_vector_store(
            args.knowledge_store, args.out, args.model, args.dimensions,
            embed_batch, dry_run=args.dry_run, batch_size=args.batch_size,
            rebuild_changed_only=args.rebuild_changed_only))
    except Exception as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
