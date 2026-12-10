"""Per-stage chat telemetry + non-blocking Sydney shadow retrieval.

Covers:
- ``done`` SSE event carries retrieval/embed/generation/eval/
  disagreement_check/total timings plus ``telemetry.stage_ms``.
- ``request_metrics.stage_ms`` JSON column is populated (observability path).
- Sydney shadow retrieval never delays the answer: ``done`` is emitted with
  ``shadow_pending`` when the shadow task is still running, and results arrive
  later as a ``sydney_shadow`` SSE event.
- Low-score evidence is filtered before the pairwise disagreement/grounding
  checks in ``legacy.retrieval``.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import register, sse_events
from rama_server.app import create_app
from rama_server.legacy import retrieval as lr
from rama_server.settings import load_settings

FACT = ("The Kathmandu valley water authority maintains seventeen reservoirs and the largest one is "
        "the Sundarijal reservoir which supplies the northern districts.")

TIMING_KEYS = {"retrieval_ms", "embed_ms", "generation_ms", "eval_ms",
               "disagreement_check_ms", "total_ms"}
STAGE_KEYS = {"retrieval", "embed", "generation", "eval", "disagreement", "total"}


def _collection(u, name="Mine"):
    r = u.req("POST", "/api/knowledge/collections", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


def _upload(u, cid, filename, data):
    r = u.req("POST", f"/api/knowledge/collections/{cid}/documents",
              files={"file": (filename, data)})
    assert r.status_code == 202, r.text
    doc_id = r.json()["document_id"]
    for _ in range(100):
        doc = u.req("GET", f"/api/knowledge/documents/{doc_id}").json()
        if doc["status"] != "processing":
            return doc
        time.sleep(0.1)
    raise AssertionError("ingestion did not finish")


def _grounded_chat(u, cid):
    r = u.req("POST", "/api/chat/stream", json={
        "question": "Which reservoir supplies the northern districts of Kathmandu?",
        "collection_ids": [cid]})
    assert r.status_code == 200, r.text
    return sse_events(r.text)


def test_done_event_carries_stage_timings(client):
    u = register(client, "alice")
    cid = _collection(u)
    _upload(u, cid, "water.txt", FACT.encode())
    events = _grounded_chat(u, cid)
    done = next(e for e in events if e["type"] == "done")
    timings = done["timings"]
    assert set(timings) >= TIMING_KEYS, timings
    for key in TIMING_KEYS:
        assert isinstance(timings[key], (int, float)) and timings[key] >= 0, (key, timings[key])
    stage = done["telemetry"]["stage_ms"]
    assert set(stage) >= STAGE_KEYS, stage
    # embed is a sub-stage of retrieval, reported for diagnosis only
    assert stage["embed"] <= stage["retrieval"] + 1.0


def test_request_metrics_records_stage_ms(client):
    u = register(client, "alice")
    cid = _collection(u)
    _upload(u, cid, "water.txt", FACT.encode())
    _grounded_chat(u, cid)
    with client.app.state.platform.connect() as c:
        row = c.execute(
            "SELECT stage_ms FROM request_metrics WHERE kind='chat' "
            "ORDER BY id DESC LIMIT 1").fetchone()
    assert row is not None and row["stage_ms"]
    stage = json.loads(row["stage_ms"])
    assert set(stage) >= TIMING_KEYS, stage


def _sydney_settings(tmp_path: Path, flags: dict):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": flags}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def syd_client(tmp_path):
    with TestClient(create_app(_sydney_settings(tmp_path, {"sydney_rag_v1": True}),
                               frontend_dist=tmp_path / "nodist")) as c:
        yield c


def test_shadow_retrieval_does_not_block_done(syd_client, monkeypatch):
    async def slow_shadow(question, collection_ids, top_k=8):
        await asyncio.sleep(0.5)
        return {"records": [], "conflicts": [{"source_a": "a", "source_b": "b"}],
                "source_ids": ["s1"], "elapsed_ms": 500.0}

    monkeypatch.setattr(syd_client.app.state.sydney, "shadow_retrieve", slow_shadow)
    u = register(syd_client, "alice")
    cid = _collection(u)
    _upload(u, cid, "water.txt", FACT.encode())
    t0 = time.perf_counter()
    events = _grounded_chat(u, cid)
    elapsed = time.perf_counter() - t0
    types = [e["type"] for e in events]
    assert "done" in types
    done = next(e for e in events if e["type"] == "done")
    # the shadow task (0.5s) cannot have finished before the instant echo
    # generation completed -> done must flag it pending rather than wait
    assert done["sydney"]["shadow_pending"] is True
    assert done["sydney"]["citation_report"] is not None
    # results arrive as a later SSE event, after done
    assert "sydney_shadow" in types
    assert types.index("sydney_shadow") > types.index("done")
    shadow_ev = next(e for e in events if e["type"] == "sydney_shadow")
    assert shadow_ev["sydney"]["conflicts"] == [{"source_a": "a", "source_b": "b"}]
    assert shadow_ev["sydney"]["shadow_ms"] == 500.0
    assert types[-1] == "saved"
    # whole exchange still completes (bounded post-answer wait)
    assert elapsed < 30


def test_shadow_fast_path_still_attaches_to_done(syd_client):
    u = register(syd_client, "alice")
    cid = _collection(u)
    _upload(u, cid, "water.txt", FACT.encode())
    events = _grounded_chat(u, cid)
    done = next(e for e in events if e["type"] == "done")
    assert "sydney" in done
    assert done["sydney"]["advisory"] is True
    # fast shadow may or may not have finished by done-time; either way the
    # stream terminates with saved and never errors
    assert [e["type"] for e in events][-1] == "saved"


# ---------------------------------------------------------------------------
# retrieval.py threshold/cap coverage
# ---------------------------------------------------------------------------

def _rec(text, source_type="knowledge", **kw):
    return {"record_id": kw.pop("record_id", "r"), "text": text,
            "source_type": source_type, "question": "", **kw}


def test_conflicts_min_score_skips_low_relevance_pairs():
    low = _rec("The treaty was not signed by the council.", source_type="a",
               relevance=0.01)
    high = _rec("The treaty was signed by the council.", source_type="b",
                relevance=0.9)
    # without the gate the pair shares anchors and flags a polarity flip
    all_out = lr.detect_cross_source_conflicts([low, high])
    assert any(c["conflict_type"] == "polarity_disagreement" for c in all_out)
    # with the gate the low-score record is removed before pairing
    gated = lr.detect_cross_source_conflicts([low, high], min_score=0.5)
    assert gated == []


def test_conflicts_min_score_actually_filters():
    # two records that WOULD conflict, both below threshold -> empty
    a = _rec("Alpha beta gamma was not approved.", source_type="a", relevance=0.05)
    b = _rec("Alpha beta gamma was approved.", source_type="b", relevance=0.05)
    assert lr.detect_cross_source_conflicts([a, b], min_score=0.5) == []
    # same pair above threshold still evaluated (may or may not flag depending
    # on shared anchors, but must not be pre-filtered)
    a2 = _rec("Alpha beta gamma was not approved.", source_type="a", relevance=0.9)
    b2 = _rec("Alpha beta gamma was approved.", source_type="b", relevance=0.9)
    out = lr.detect_cross_source_conflicts([a2, b2], min_score=0.5)
    assert isinstance(out, list)


def test_conflicts_min_shared_terms_skips_weak_overlap():
    a = _rec("red green blue", source_type="a", relevance=0.9)
    b = _rec("red green yellow", source_type="b", relevance=0.9)
    # only 2 shared content terms; raising the bar skips the pair entirely
    assert lr.detect_cross_source_conflicts(
        [a, b], min_shared_terms=3) == []


def test_evaluate_answer_quality_filters_low_score_evidence():
    answer = "The sky is blue."
    good = _rec("The sky is blue today.", relevance=0.9)
    bad = _rec("The sky is blue today.", relevance=0.01)
    kept = lr.evaluate_answer_quality(answer, [bad, good],
                                      min_evidence_score=0.5)
    dropped = lr.evaluate_answer_quality(answer, [bad],
                                         min_evidence_score=0.5)
    assert kept["claim_validation"]["supported_count"] == 1
    assert dropped["claim_validation"]["supported_count"] == 0


def test_evaluate_answer_quality_caps_evidence_to_top_scores():
    answer = "The sky is blue."
    # many low-score decoys plus one strong match; cap keeps the strong one
    decoys = [_rec(f"unrelated filler document {i}", relevance=0.01)
              for i in range(60)]
    good = _rec("The sky is blue today.", relevance=0.9)
    out = lr.evaluate_answer_quality(answer, decoys + [good],
                                     min_evidence_score=0.0, max_evidence=10)
    assert out["claim_validation"]["supported_count"] == 1
