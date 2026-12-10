"""RG-00.3.1 — route-level canonical stream ordering regression."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings


class _FakePipeline:
    """Yields a deterministic mixed-content answer."""
    async def run(self, req, cancel):
        answer = ("Intro prose.\n\n"
                  "```mermaid\ngraph TD; A-->B\n```\n\n"
                  "```python\nprint('x')\n```\n")
        for i in range(0, len(answer), 9):
            yield {"type": "token", "text": answer[i:i + 9]}
        yield {"type": "done", "answer": answer, "cancelled": False,
               "error": None, "citations": [], "follow_ups": [],
               "word_count": 5, "timings": {"total_ms": 1,
               "retrieval_ms": 0, "generation_ms": 1}}


def _client(tmp_path: Path) -> TestClient:
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1",
                                        "localhost"]}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    app = create_app(load_settings(tmp_path / "config.json", tmp_path),
                     frontend_dist=tmp_path / "nodist")
    app.state.pipeline = _FakePipeline()
    return TestClient(app)


def _sse_events(text: str) -> list[dict]:
    out = []
    for block in text.split("\n\n"):
        data = "".join(l[6:] for l in block.split("\n")
                       if l.startswith("data: "))
        if data:
            out.append(json.loads(data))
    return out


def test_rich_stream_typed_blocks_before_single_done(tmp_path):
    c = _client(tmp_path)
    u = register(c, "richuser")
    r = u.req("POST", "/api/chat/stream", json={
        "question": "hi", "rich_stream": True, "save": False,
        "collection_ids": []})
    assert r.status_code == 200
    evs = _sse_events(r.text)
    v5 = [e["event"] for e in evs if e.get("type") == "v5"]
    types = [e["type"] for e in v5]
    # exactly one canonical done, and it is LAST
    assert types.count("done") == 1
    assert types[-1] == "done"
    # no block event after done
    done_idx = types.index("done")
    assert all(t == "done" for t in types[done_idx:])
    # terminal done carries no answer payload
    assert "answer" not in v5[-1]["data"]
    # typed blocks were emitted before done
    block_types = {e.get("data", {}).get("type") for e in v5
                   if e["type"] == "block.complete"}
    assert "mermaid" in block_types and "code" in block_types
    # legacy stream untouched: original done with answer still present
    legacy_done = [e for e in evs
                   if e.get("type") == "done" and "answer" in e]
    assert legacy_done and "mermaid" in legacy_done[0]["answer"]


def test_legacy_stream_unchanged_without_rich(tmp_path):
    c = _client(tmp_path)
    u = register(c, "legacyuser")
    r = u.req("POST", "/api/chat/stream", json={
        "question": "hi", "save": False, "collection_ids": []})
    assert r.status_code == 200
    evs = _sse_events(r.text)
    assert not any(e.get("type") == "v5" for e in evs)
    assert any(e.get("type") == "done" and "answer" in e for e in evs)
