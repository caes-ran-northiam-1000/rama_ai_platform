"""Sydney workspace research-intelligence tests (Phase 3).

Covers the ``sydney_intel_v1``-gated endpoints:

- POST /projects/{id}/compare       (also requires sydney_summaries_v1)
- POST /projects/{id}/timeline
- POST /projects/{id}/contradictions
- GET  /projects/{id}/findings

Each endpoint: happy path, cross-user/missing project 404, flag-off 404,
and input validation. Heuristics are asserted structurally (dates, pairs,
claims) rather than semantically.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


INTEL_FLAGS = {
    "sydney_projects_v1": True,
    "sydney_documents_v1": True,
    "sydney_summaries_v1": True,
    "sydney_canvas_v1": True,
    "sydney_intel_v1": True,
}

DOC_A = (
    "The harbor treaty of 1998 established freedom of navigation. "
    "In 2001 the signatories added an arbitration clause. "
    "On 14 June 2010 the treaty was ratified by the assembly. "
    "The 2015 amendment expanded the dispute mechanism.\n"
)
DOC_B = (
    "A separate accord signed in 2003 created a joint patrol area. "
    "In March 2009 patrols reported improved safety. "
    "The 2018 review found the accord still in force.\n"
)
DOC_C = (
    "The harbor treaty guarantees freedom of navigation for all vessels. "
    "Signatories agreed to mandatory arbitration in disputes.\n"
)
DOC_D = (
    "The harbor treaty does not guarantee freedom of navigation for all vessels. "
    "Signatories rejected mandatory arbitration in disputes.\n"
)


def make_intel_settings(tmp_path: Path, flags: dict | None = None):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": dict(INTEL_FLAGS if flags is None else flags)}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def intel_factory(tmp_path):
    def build(flags: dict | None = None):
        return create_app(make_intel_settings(tmp_path, flags),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def intel_client(intel_factory):
    with TestClient(intel_factory()) as c:
        yield c


def _project(u, title="IntelProj"):
    r = u.req("POST", "/api/sydney/workspace/projects", json={"title": title})
    assert r.status_code == 200, r.text
    return r.json()["project_id"]


def _upload(u, pid, name, body: bytes | str):
    data = body.encode() if isinstance(body, str) else body
    r = u.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
              files={"file": (name, data)})
    assert r.status_code == 200, r.text
    return r.json()["document_id"]


def _two_docs(u, pid):
    a = _upload(u, pid, "a.txt", DOC_A)
    b = _upload(u, pid, "b.txt", DOC_B)
    return a, b


# ---- compare -------------------------------------------------------------------

def test_compare_happy(intel_client):
    alice = register(intel_client, "alice")
    pid = _project(alice)
    da, db = _two_docs(alice, pid)

    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/compare",
                  json={"document_ids": [da, db], "aspect": "timeline"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["project_id"] == pid
    assert body["aspect"] == "timeline"
    assert body["documents"] == 2
    assert isinstance(body["aspects"], list)
    assert {s["document_id"] for s in body["sources"]} == {da, db}
    for s in body["sources"]:
        assert s["filename"] in ("a.txt", "b.txt")


def test_compare_all_project_docs_and_cap(intel_client):
    alice = register(intel_client, "alice")
    pid = _project(alice)
    ids = [_upload(alice, pid, f"d{i}.txt", f"Document {i} discusses topic {i}.")
           for i in range(8)]
    # no document_ids -> all parsed docs, capped at 6
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/compare",
                  json={})
    assert r.status_code == 200, r.text
    assert r.json()["documents"] == 6
    # explicit ids beyond cap are truncated to 6 as well
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/compare",
                  json={"document_ids": ids})
    assert r.status_code == 200, r.text
    assert r.json()["documents"] == 6
    assert len(r.json()["sources"]) == 6


def test_compare_validation(intel_client):
    alice = register(intel_client, "alice")
    pid = _project(alice)
    # fewer than two parsed docs -> 400
    _upload(alice, pid, "only.txt", "lone document")
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/compare",
                  json={})
    assert r.status_code == 400, r.text
    # empty project -> 400
    pid2 = _project(alice, "Empty")
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid2}/compare",
                  json={})
    assert r.status_code == 400, r.text
    # aspect too long -> 422 (pydantic)
    da, db = _two_docs(alice, pid)
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/compare",
                  json={"document_ids": [da, db], "aspect": "x" * 400})
    assert r.status_code == 422


def test_compare_404s(intel_client):
    alice = register(intel_client, "alice")
    bob = register(intel_client, "bob")
    pid = _project(alice)
    da, db = _two_docs(alice, pid)
    body = {"document_ids": [da, db]}
    # foreign project -> 404
    assert bob.req("POST",
                   f"/api/sydney/workspace/projects/{pid}/compare",
                   json=body).status_code == 404
    # missing project -> 404
    assert alice.req("POST",
                     "/api/sydney/workspace/projects/nope/compare",
                     json=body).status_code == 404


def test_compare_flag_off(intel_factory):
    # intel on but summaries (LLM) off -> compare 404, heuristics still work
    flags = {k: v for k, v in INTEL_FLAGS.items()}
    flags["sydney_summaries_v1"] = False
    with TestClient(intel_factory(flags)) as c:
        u = register(c, "alice")
        pid = _project(u)
        da, db = _two_docs(u, pid)
        r = u.req("POST", f"/api/sydney/workspace/projects/{pid}/compare",
                  json={"document_ids": [da, db]})
        assert r.status_code == 404
        # timeline unaffected by the summaries flag
        r = u.req("POST", f"/api/sydney/workspace/projects/{pid}/timeline",
                  json={})
        assert r.status_code == 200, r.text


# ---- timeline -------------------------------------------------------------------

def test_timeline_happy(intel_client):
    alice = register(intel_client, "alice")
    pid = _project(alice)
    _two_docs(alice, pid)

    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/timeline",
                  json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["method"] == "heuristic"
    events = body["events"]
    assert events, "expected dated events from fixture docs"
    years = {e["year"] for e in events}
    assert {1998, 2001, 2010, 2015, 2003, 2009, 2018} <= years
    for e in events:
        assert {"date", "year", "text", "document_id", "chunk_ref"} <= set(e)
        assert e["chunk_ref"].startswith(e["document_id"])
    # sorted by year
    ys = [e["year"] for e in events]
    assert ys == sorted(ys)


def test_timeline_query_filter(intel_client):
    alice = register(intel_client, "alice")
    pid = _project(alice)
    _two_docs(alice, pid)
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/timeline",
                  json={"query": "arbitration"})
    assert r.status_code == 200, r.text
    events = r.json()["events"]
    assert events
    assert all("arbitration" in e["text"].casefold() for e in events)
    # query matching nothing -> empty but 200
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/timeline",
                  json={"query": "xylophone quixotic"})
    assert r.status_code == 200 and r.json()["events"] == []


def test_timeline_404_and_flags(intel_client, intel_factory):
    alice = register(intel_client, "alice")
    bob = register(intel_client, "bob")
    pid = _project(alice)
    _two_docs(alice, pid)
    assert bob.req("POST",
                   f"/api/sydney/workspace/projects/{pid}/timeline",
                   json={}).status_code == 404
    assert alice.req("POST",
                     "/api/sydney/workspace/projects/nope/timeline",
                     json={}).status_code == 404

    # master flag off -> 404 even though workspace flags are on
    flags = {k: v for k, v in INTEL_FLAGS.items()}
    flags["sydney_intel_v1"] = False
    with TestClient(intel_factory(flags)) as c:
        u = register(c, "carol")  # tmp_path shared with intel_client
        p2 = _project(u)
        _two_docs(u, p2)
        assert u.req("POST",
                     f"/api/sydney/workspace/projects/{p2}/timeline",
                     json={}).status_code == 404
        assert u.req("POST",
                     f"/api/sydney/workspace/projects/{p2}/contradictions",
                     json={}).status_code == 404
        assert u.req("GET",
                     f"/api/sydney/workspace/projects/{p2}/findings"
                     ).status_code == 404


# ---- contradictions ---------------------------------------------------------------

def test_contradictions_happy(intel_client):
    alice = register(intel_client, "alice")
    pid = _project(alice)
    _upload(alice, pid, "c.txt", DOC_C)
    _upload(alice, pid, "d.txt", DOC_D)
    # a third doc with unrelated content should not pair
    _upload(alice, pid, "e.txt", "Banana cultivation notes from 2020.")

    r = alice.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/contradictions",
                  json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["method"] == "heuristic"
    pairs = body["pairs"]
    assert pairs, "expected at least one contradiction candidate"
    assert body["count"] == len(pairs)
    for p in pairs:
        assert p["doc_a"] != p["doc_b"]
        assert p["reason"]
        assert p["text_a"] and p["text_b"]
    # the negated treaty pair should surface
    texts = " ".join(p["text_a"] + " " + p["text_b"] for p in pairs).casefold()
    assert "freedom of navigation" in texts or "arbitration" in texts


def test_contradictions_needs_two_docs(intel_client):
    alice = register(intel_client, "alice")
    pid = _project(alice)
    _upload(alice, pid, "solo.txt", DOC_C)
    r = alice.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/contradictions",
                  json={})
    assert r.status_code == 200, r.text
    assert r.json()["pairs"] == [] and r.json()["count"] == 0


def test_contradictions_404(intel_client):
    alice = register(intel_client, "alice")
    bob = register(intel_client, "bob")
    pid = _project(alice)
    _upload(alice, pid, "c.txt", DOC_C)
    _upload(alice, pid, "d.txt", DOC_D)
    assert bob.req("POST",
                   f"/api/sydney/workspace/projects/{pid}/contradictions",
                   json={}).status_code == 404
    assert alice.req("POST",
                     "/api/sydney/workspace/projects/nope/contradictions",
                     json={}).status_code == 404


# ---- findings ---------------------------------------------------------------------

def test_findings_happy(intel_client):
    alice = register(intel_client, "alice")
    pid = _project(alice)
    da, db = _two_docs(alice, pid)

    # seed canvas: one evidenced claim, one unevidenced claim
    r = alice.req("PUT", f"/api/sydney/workspace/projects/{pid}/canvas",
                  json={"items": [
                      {"id": "claim-1", "type": "claim",
                       "text": "The treaty permits navigation",
                       "refs": [da]},
                      {"id": "claim-2", "type": "claim",
                       "text": "Unclear claim"},
                      {"type": "note", "text": "not a claim"},
                  ]})
    assert r.status_code == 200, r.text
    r = alice.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/canvas/claims/claim-1/evidence",
                  json={"document_id": da, "note": "clause 1"})
    assert r.status_code == 200, r.text

    r = alice.req("GET", f"/api/sydney/workspace/projects/{pid}/findings")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["project_id"] == pid
    claims = {c["id"]: c for c in body["claims"]}
    assert set(claims) == {"claim-1", "claim-2"}
    assert claims["claim-1"]["evidence_count"] == 1
    assert claims["claim-1"]["evidence"][0]["document_id"] == da
    assert claims["claim-1"]["stale"] is False
    assert claims["claim-2"]["evidence_count"] == 0
    assert body["unevidenced_claims"] == 1
    assert isinstance(body["contradictions"], list)
    assert body["contradiction_count"] == len(body["contradictions"])
    assert "canvas_updated_at" in body


def test_findings_empty_project(intel_client):
    alice = register(intel_client, "alice")
    pid = _project(alice)
    r = alice.req("GET", f"/api/sydney/workspace/projects/{pid}/findings")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["claims"] == [] and body["claim_count"] == 0
    assert body["contradictions"] == []


def test_findings_404(intel_client):
    alice = register(intel_client, "alice")
    bob = register(intel_client, "bob")
    pid = _project(alice)
    assert bob.req("GET",
                   f"/api/sydney/workspace/projects/{pid}/findings"
                   ).status_code == 404
    assert alice.req("GET",
                     "/api/sydney/workspace/projects/nope/findings"
                     ).status_code == 404


def test_findings_flag_off(intel_factory):
    flags = {k: v for k, v in INTEL_FLAGS.items()}
    flags["sydney_intel_v1"] = False
    with TestClient(intel_factory(flags)) as c:
        u = register(c, "alice")
        pid = _project(u)
        assert u.req("GET",
                     f"/api/sydney/workspace/projects/{pid}/findings"
                     ).status_code == 404
