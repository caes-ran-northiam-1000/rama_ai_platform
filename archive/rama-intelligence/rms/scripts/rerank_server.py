#!/usr/bin/env python3
"""Rama rerank sidecar.

Cohere-style ``POST /rerank`` service used by the Rag Master retrieval stack.
Uses a CrossEncoder when ``sentence-transformers`` is installed; otherwise it
falls back to a deterministic lexical/position scorer so retrieval still
benefits from a second-stage ordering.
"""
from __future__ import annotations

import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.environ.get("RAMA_RERANK_HOST", "127.0.0.1")
PORT = int(os.environ.get("RAMA_RERANK_PORT", "8800"))
MODEL = os.environ.get("RAMA_RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")
_token = re.compile(r"[\w'-]{2,}", re.UNICODE)


def _terms(text: str) -> set[str]:
    return {t.casefold() for t in _token.findall(text or "")}


def _heuristic(query: str, documents: list[str]) -> list[tuple[int, float]]:
    q = _terms(query)
    if not q:
        return [(i, 0.0) for i in range(len(documents))]
    scores = []
    for i, doc in enumerate(documents):
        d = _terms(doc)
        overlap = len(q & d) / max(1, len(q))
        phrase = 0.15 if query.strip().casefold() in (doc or "").casefold() else 0.0
        # mild prior against very late candidates when scores tie
        position = max(0.0, 1.0 - (i / max(1, len(documents))) * 0.05)
        scores.append((i, round(overlap + phrase + position, 6)))
    return scores


_CROSS_ENCODER = None
_CROSS_ENCODER_FAILED = False


def _cross_encoder():
    global _CROSS_ENCODER, _CROSS_ENCODER_FAILED
    if _CROSS_ENCODER is not None or _CROSS_ENCODER_FAILED:
        return _CROSS_ENCODER
    try:
        import torch
        from sentence_transformers import CrossEncoder
        device = "mps" if torch.backends.mps.is_available() else "cpu"
        _CROSS_ENCODER = CrossEncoder(MODEL, device=device)
    except Exception:
        _CROSS_ENCODER_FAILED = True
        _CROSS_ENCODER = None
    return _CROSS_ENCODER


def rerank(query: str, documents: list[str], top_n: int) -> list[dict]:
    top_n = max(1, min(int(top_n or len(documents) or 1), len(documents) or 1))
    model = _cross_encoder()
    if model is not None and documents:
        try:
            pairs = [(query, doc) for doc in documents]
            raw = model.predict(pairs)
            scored = sorted(enumerate(float(x) for x in raw), key=lambda x: x[1], reverse=True)
            return [{"index": int(i), "relevance_score": float(score)} for i, score in scored[:top_n]]
        except Exception:
            pass
    scored = sorted(_heuristic(query, documents), key=lambda x: x[1], reverse=True)
    return [{"index": int(i), "relevance_score": float(score)} for i, score in scored[:top_n]]


class Handler(BaseHTTPRequestHandler):
    server_version = "RamaRerank/1.0"

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - stdlib handler API
        if self.path.rstrip("/") in {"", "/health", "/healthz"}:
            self._json(200, {"ok": True, "service": "rama-rerank", "model": MODEL})
        else:
            self._json(404, {"detail": "Not found"})

    def do_POST(self):  # noqa: N802 - stdlib handler API
        if self.path.rstrip("/") not in {"", "/rerank"}:
            self._json(404, {"detail": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            query = str(payload.get("query") or "")
            documents = payload.get("documents") or []
            if not isinstance(documents, list):
                raise ValueError("documents must be a list")
            documents = [str(d) for d in documents]
            top_n = int(payload.get("top_n") or len(documents) or 1)
            results = rerank(query, documents, top_n)
            self._json(200, {"results": results, "model": MODEL})
        except Exception as exc:
            self._json(400, {"detail": str(exc)})

    def log_message(self, fmt, *args):  # keep startup quiet
        return


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"rama-rerank listening on http://{HOST}:{PORT} (model={MODEL})")
    server.serve_forever()
