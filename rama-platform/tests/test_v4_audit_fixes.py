"""Regression tests for the v4 master-audit fixes (cathey_500).

- EVD-001: evidence-ledger actor + review status can no longer be forged.
- EVD-002: evidence ledger reads are scoped by owner/workspace/tenant.
- COL-001: collab workspace membership grants mission visibility.
- RES-001: citation validation checks claim->source lexical support.
- RES-002: internal corpus retrieval is wired into deep research.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


def _settings(tmp_path: Path):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v4": {"v4_core_v1": True},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(_settings(tmp_path),
                               frontend_dist=tmp_path / "nodist")) as c:
        yield c


@pytest.fixture
def users(client):
    admin = register(client, "auditadmin")
    member_a = register(client, "auditmembera")
    member_b = register(client, "auditmemberb")
    return admin, member_a, member_b


def _post(user, url, **kw):
    return user.req("POST", url, **kw)


# ==========================================================================
# EVD-001 — actor + review status forge
# ==========================================================================

def test_evd001_actor_forge_rejected(client, users):
    _, member_a, _ = users
    r = _post(member_a, "/api/v4/evidence/entries", json={
        "object_type": "claim", "object_id": "c1", "entry_type": "supports",
        "extraction_method": "manual",
        "actor": {"type": "system", "id": "admin"},
    })
    assert r.status_code == 422, r.text  # extra="forbid" rejects actor


def test_evd001_review_status_forge_rejected(client, users):
    _, member_a, _ = users
    r = _post(member_a, "/api/v4/evidence/entries", json={
        "object_type": "claim", "object_id": "c1", "entry_type": "supports",
        "extraction_method": "manual", "review_status": "accepted",
    })
    assert r.status_code == 400, r.text


def test_evd001_actor_derived_and_unreviewed(client, users):
    _, member_a, _ = users
    r = _post(member_a, "/api/v4/evidence/entries", json={
        "object_type": "claim", "object_id": "c1", "entry_type": "supports",
        "extraction_method": "manual",
    })
    assert r.status_code == 201, r.text
    entry = r.json()
    assert entry["review_status"] == "unreviewed"
    assert entry["actor"]["id"] == member_a.data["user_id"]
    assert entry["actor"]["type"] == "user"
    assert entry["owner_id"] == member_a.data["user_id"]
    assert entry["tenant_id"] == "default"


def test_evd001_review_endpoint_requires_reviewer(client, users):
    admin, member_a, member_b = users
    r = _post(member_a, "/api/v4/evidence/entries", json={
        "object_type": "claim", "object_id": "c1", "entry_type": "supports",
        "extraction_method": "manual",
    })
    entry_id = r.json()["entry_id"]

    # A different non-admin user cannot even see the entry, so the review
    # endpoint 404s (no existence leak) — reviewer denial is covered by
    # the workspace-role case below.
    r = _post(member_b, f"/api/v4/evidence/entries/{entry_id}/review",
              json={"decision": "accepted"})
    assert r.status_code == 404, r.text

    # The entry owner may review their own unscoped entry.
    r = _post(member_a, f"/api/v4/evidence/entries/{entry_id}/review",
              json={"decision": "accepted", "reason": "checked"})
    assert r.status_code == 201, r.text
    review = r.json()
    assert review["review_status"] == "accepted"
    assert review["detail"]["review_of"] == entry_id
    assert review["actor"]["id"] == member_a.data["user_id"]

    # Admin can review too; bad decision vocabulary -> 400.
    r = _post(admin, f"/api/v4/evidence/entries/{entry_id}/review",
              json={"decision": "bogus"})
    assert r.status_code == 400, r.text
    r = _post(admin, f"/api/v4/evidence/entries/{entry_id}/review",
              json={"decision": "rejected"})
    assert r.status_code == 201, r.text
    assert r.json()["review_status"] == "rejected"


# ==========================================================================
# EVD-002 — scoped reads
# ==========================================================================

def test_evd002_member_cannot_read_others_entries(client, users):
    _, member_a, member_b = users
    r = _post(member_a, "/api/v4/evidence/entries", json={
        "object_type": "claim", "object_id": "secret", "entry_type": "supports",
        "extraction_method": "manual",
    })
    entry_id = r.json()["entry_id"]

    r = member_b.req("GET", "/api/v4/evidence/entries")
    assert r.status_code == 200
    assert all(i["entry_id"] != entry_id for i in r.json()["items"])

    r = member_b.req("GET", f"/api/v4/evidence/entries/{entry_id}")
    assert r.status_code == 404

    # Admin still sees the whole tenant.
    admin, _, _ = users
    r = admin.req("GET", f"/api/v4/evidence/entries/{entry_id}")
    assert r.status_code == 200


def test_evd002_workspace_member_reads_workspace_entries(client, users):
    admin, member_a, member_b = users
    # member_a creates a collab workspace and adds member_b as editor.
    r = _post(member_a, "/api/v4/collab/workspaces",
              json={"name": "ev-ws"})
    assert r.status_code == 201, r.text
    ws_id = r.json()["id"]
    r = _post(member_a, f"/api/v4/collab/workspaces/{ws_id}/members",
              json={"user_id": member_b.data["user_id"], "role": "editor"})
    assert r.status_code == 201, r.text

    r = _post(member_a, "/api/v4/evidence/entries", json={
        "object_type": "mission", "object_id": "m1",
        "entry_type": "supports", "extraction_method": "manual",
        "workspace_id": ws_id,
    })
    assert r.status_code == 201, r.text
    entry_id = r.json()["entry_id"]

    # Workspace member sees it; a non-member does not.
    r = member_b.req("GET", f"/api/v4/evidence/entries/{entry_id}")
    assert r.status_code == 200, r.text
    member_c = register(client, "auditmemberc")
    r = member_c.req("GET", f"/api/v4/evidence/entries/{entry_id}")
    assert r.status_code == 404

    # member_b (editor) cannot append into the workspace? editors can —
    # any member may append; reviewers need owner/admin.
    r = _post(member_b, f"/api/v4/evidence/entries/{entry_id}/review",
              json={"decision": "accepted"})
    assert r.status_code == 403, r.text


# ==========================================================================
# COL-001 — collab membership grants mission visibility
# ==========================================================================

def test_col001_workspace_editor_sees_missions(client, users):
    # members (non-admin) act as workspace owner + editor.
    _, owner, editor = users
    r = _post(owner, "/api/v4/collab/workspaces", json={"name": "m-ws"})
    assert r.status_code == 201, r.text
    ws_id = r.json()["id"]
    r = _post(owner, f"/api/v4/collab/workspaces/{ws_id}/members",
              json={"user_id": editor.data["user_id"], "role": "editor"})
    assert r.status_code == 201, r.text

    r = _post(owner, "/api/v4/missions", json={
        "title": "shared mission", "goal": "prove collab visibility",
        "workspace_id": ws_id,
    })
    assert r.status_code == 201, r.text
    mid = r.json()["id"]

    # Before the fix this was 404 for the editor.
    r = editor.req("GET", f"/api/v4/missions/{mid}")
    assert r.status_code == 200, r.text
    assert r.json()["id"] == mid

    r = editor.req("GET", "/api/v4/missions",
                   params={"workspace_id": ws_id})
    assert r.status_code == 200
    assert any(m["id"] == mid for m in r.json()["items"])

    # A non-member still gets 404.
    outsider = register(client, "auditoutsider")
    r = outsider.req("GET", f"/api/v4/missions/{mid}")
    assert r.status_code == 404

    # Non-member cannot bind a mission to the workspace either.
    r = _post(outsider, "/api/v4/missions", json={
        "title": "intrusion", "goal": "should fail",
        "workspace_id": ws_id,
    })
    assert r.status_code == 403, r.text


# ==========================================================================
# RES-001 — claim-level support heuristic
# ==========================================================================

def _bundle_with_span():
    from rama_server.v4.research import synthesis as syn
    item = syn.EvidenceItem(
        marker="S1", provenance="web", title="Source",
        url="https://example.com/a", snippet_only=False,
        spans=[{"start": 0, "end": 50, "label": "paragraph",
                "text": "Rama v4 missions support workspace scoped "
                        "collaboration and evidence ledgers."}],
    )
    return syn.EvidenceBundle(question="q", mode="quick",
                              generated_at="2026-01-01T00:00:00Z",
                              web=[item])


def test_res001_supported_claim_detected():
    from rama_server.v4.research import synthesis as syn
    bundle = _bundle_with_span()
    answer = ("Missions support workspace scoped collaboration [S1]. "
              "The sky is green [S1].")
    report = syn.validate_citations(answer, bundle)
    assert report.valid
    verdicts = {c["claim"]: c["verdict"] for c in report.claim_checks}
    supported = [v for v in verdicts.values() if "supported" in v]
    unsupported = [v for v in verdicts.values()
                   if v == "heuristic_unsupported"]
    assert supported, verdicts
    assert unsupported, verdicts  # unrelated claim flagged
    assert report.unsupported_claims >= 1
    assert not report.all_claims_supported


def test_res001_snippet_only_capped_at_partial():
    from rama_server.v4.research import synthesis as syn
    item = syn.EvidenceItem(
        marker="S1", provenance="web", title="Snip",
        url="https://example.com/b", snippet_only=True,
        spans=[{"start": 0, "end": 20, "label": "snippet",
                "text": "alpha beta gamma delta epsilon zeta"}],
    )
    bundle = syn.EvidenceBundle(question="q", mode="quick",
                                generated_at="t", web=[item])
    answer = "Alpha beta gamma delta epsilon appears here [S1]."
    report = syn.validate_citations(answer, bundle)
    check = report.claim_checks[0]
    assert check["verdict"] == "heuristic_partial"
    assert check["snippet_limited"] is True


# ==========================================================================
# RES-002 — corpus retrieval wired into the pipeline
# ==========================================================================

def test_res002_corpus_only_run_uses_corpus_search():
    from rama_server.v4.research.pipeline import (
        ResearchPipeline, ResearchRequest)

    calls = []

    async def fake_corpus(query, *, collection_ids, limit):
        calls.append((query, list(collection_ids), limit))
        return [{
            "record_id": "rec1", "chunk_id": "doc1:0",
            "document_id": "doc1", "document_name": "Handbook",
            "collection_id": "col1", "page": 3, "heading": "Missions",
            "text": "Workspace missions are visible to every member "
                    "of the collaboration workspace.",
            "rrf_score": 0.9,
        }]

    pipe = ResearchPipeline(corpus_search=fake_corpus)
    req = ResearchRequest.from_payload({"request": {
        "query": "who can see workspace missions",
        "mode": "quick",
        "sources": "corpus",
        "corpus_collection_ids": ["col1"],
    }})
    result = asyncio.run(pipe.run(req))
    assert result.status == "completed", result.error or result.notes
    assert calls, "corpus_search was never invoked"
    bundle = result.evidence_bundle
    # evidence_bundle in the result is trimmed to groups+limitations;
    # check citations carry corpus provenance instead.
    assert any(c.get("provenance") == "corpus" for c in result.citations)
    # stage artifacts confirm corpus hits were recorded
    ev = next(s for s in result.stages if s["name"] == "evidence_mapping")
    assert ev["artifacts"].get("corpus_sources") == 1


def test_res002_web_mode_skips_corpus():
    from rama_server.v4.research.pipeline import (
        ResearchPipeline, ResearchRequest)

    async def fake_corpus(query, *, collection_ids, limit):
        raise AssertionError("corpus_search must not run in web mode")

    # web mode with no orchestrator -> insufficient_evidence (expected);
    # the point is corpus_search is never consulted.
    pipe = ResearchPipeline(corpus_search=fake_corpus)
    req = ResearchRequest.from_payload({"request": {
        "query": "q", "mode": "quick", "sources": "web",
        "corpus_collection_ids": ["col1"],
    }})
    result = asyncio.run(pipe.run(req))
    assert result.status == "insufficient_evidence"
