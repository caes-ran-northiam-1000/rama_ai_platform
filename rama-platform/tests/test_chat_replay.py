"""Reconnect replay: /api/chat/{request_id}/events returns buffered v5
events AND the full token text so a dropped SSE connection loses nothing."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings


class _FakePipeline:
    async def run(self, req, cancel):
        answer = "The quick brown fox jumps over the lazy dog."
        for i in range(0, len(answer), 7):
            yield {"type": "token", "text": answer[i:i + 7]}
        yield {"type": "done", "answer": answer, "cancelled": False,
               "error": None, "citations": [], "follow_ups": [],
               "word_count": 9, "timings": {"total_ms": 1,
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


def test_events_replay_includes_token_text(tmp_path):
    c = _client(tmp_path)
    u = register(c, "replayuser")
    r = u.req("POST", "/api/chat/stream", json={
        "question": "hi", "save": False, "collection_ids": []})
    assert r.status_code == 200
    evs = _sse_events(r.text)
    rid = next(e["request_id"] for e in evs if e.get("type") == "start")

    rep = u.req("GET", f"/api/chat/{rid}/events")
    assert rep.status_code == 200
    body = rep.json()
    assert body["tokens"] == "The quick brown fox jumps over the lazy dog."
    # token pseudo-events are partitioned out of the v5 event list
    assert all(e.get("type") != "_token" for e in body["events"])


def test_events_replay_404_for_unknown_request(tmp_path):
    c = _client(tmp_path)
    u = register(c, "replayuser2")
    rep = u.req("GET", "/api/chat/deadbeef/events")
    assert rep.status_code == 404
