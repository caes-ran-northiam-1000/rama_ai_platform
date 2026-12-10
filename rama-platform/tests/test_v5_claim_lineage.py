"""Plan 12 — claim → evidence lineage HTTP surface tests.

Covers: owner scoping (404 without existence leak), flag gating,
resolution outcomes as data (resolved/unresolved/no_resolver),
allowlisted response (no raw resolver records), and the research
ledger's namespaced evidence-id decoding.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from conftest import register


def _settings(tmp_path: Path, enabled: bool = True):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v5": {"resource_contracts_v1": True,
               "claim_evidence_v1": enabled},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _client(tmp_path, enabled=True):
    app = create_app(_settings(tmp_path, enabled),
                     frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def _claim_with_links(c, text="A persisted claim.", links=None):
    r = c.req("POST", "/api/v5/claims", json={
        "text": text, "claim_type": "fact", "origin": "model_synthesis",
        "research_artifact_id": "mission-test-1"})
    assert r.status_code == 200, r.text
    cid = r.json()["claim"]["claim_id"]
    for link in links or []:
        r = c.req("POST", f"/api/v5/claims/{cid}/links", json=link)
        assert r.status_code == 200, r.text
    return cid


def test_lineage_flag_off_404(tmp_path):
    with _client(tmp_path, enabled=False) as c:
        u = register(c, "linoff")
        r = u.req("GET", "/api/v5/claims/whatever/lineage")
        assert r.status_code == 404


def test_lineage_missing_claim_404(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "linmiss")
        r = u.req("GET", "/api/v5/claims/nope/lineage")
        assert r.status_code == 404


def test_lineage_owner_isolation(tmp_path):
    with _client(tmp_path) as c:
        a = register(c, "linownerA")
        cid = _claim_with_links(a)
        b = register(c, "linownerB")
        r = b.req("GET", f"/api/v5/claims/{cid}/lineage")
        assert r.status_code == 404  # no existence leak
        # owner sees it
        r = a.req("GET", f"/api/v5/claims/{cid}/lineage")
        assert r.status_code == 200


def test_lineage_response_shape_and_unresolved(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "linshape")
        cid = _claim_with_links(u, links=[
            {"evidence_id": "src:does-not-exist",
             "evidence_kind": "source_record", "relation": "supports"},
            {"evidence_id": "web:K1",
             "evidence_kind": "external_record", "relation": "insufficient"},
        ])
        r = u.req("GET", f"/api/v5/claims/{cid}/lineage")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["claim"]["claim_id"] == cid
        assert body["claim"]["status"] == "asserted"
        assert len(body["links"]) == 2
        # src: decoded → source resolver → missing/unauthorized → unresolved
        src_link = next(l for l in body["links"]
                        if l["evidence_id"] == "src:does-not-exist")
        assert src_link["resolution"] in ("unresolved", "no_resolver")
        # external_record kind has no resolver → honest no_resolver
        ext_link = next(l for l in body["links"]
                        if l["evidence_id"] == "web:K1")
        assert ext_link["resolution"] == "no_resolver"
        # allowlist: no raw record blobs
        for link in body["links"]:
            assert "record" not in (link.get("target") or {})


def test_lineage_urn_evidence_id_decodes(tmp_path):
    """urn:rama://… ids route through the URN parser, not the bare-id path."""
    with _client(tmp_path) as c:
        u = register(c, "linurn")
        cid = _claim_with_links(u, links=[
            {"evidence_id": "urn:rama://source/ghost-source",
             "evidence_kind": "source_record", "relation": "supports"}])
        r = u.req("GET", f"/api/v5/claims/{cid}/lineage")
        assert r.status_code == 200, r.text
        link = r.json()["links"][0]
        assert link["resolution"] in ("unresolved", "resolved")
        assert link["resolution"] != "invalid_urn"


def test_lineage_read_only(tmp_path):
    """GET must not mutate claims or links."""
    with _client(tmp_path) as c:
        u = register(c, "linro")
        cid = _claim_with_links(u, links=[
            {"evidence_id": "src:x", "evidence_kind": "source_record",
             "relation": "supports"}])
        before = u.req("GET", f"/api/v5/claims/{cid}/links").json()
        u.req("GET", f"/api/v5/claims/{cid}/lineage")
        after = u.req("GET", f"/api/v5/claims/{cid}/links").json()
        assert before == after
