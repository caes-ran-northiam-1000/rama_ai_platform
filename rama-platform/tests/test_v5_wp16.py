"""WP-16 tests — V5 Phase-3 claim ledger + evidence relations.

Covers: claim CRUD, evidence linking (spec §4 relation taxonomy),
status transitions + provenance events, research/personal domain
isolation, and the flag-gated HTTP surface.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.evidence import (
    ClaimLedgerService,
    DOMAIN_PERSONAL,
    DOMAIN_RESEARCH,
)
from conftest import register


@pytest.fixture
def ledger(tmp_path):
    svc = ClaimLedgerService(tmp_path / "v5_evidence.sqlite3")
    yield svc
    svc.close()


def _claim(svc, text="Claim text.", **kw):
    kw.setdefault("asserted_by", "researcher-1")
    kw.setdefault("asserted_by_kind", "user")
    return svc.create_claim(text, **kw)


# ---------------------------------------------------------------- claims CRUD

def test_create_claim_defaults_asserted_with_provenance(ledger):
    c = _claim(ledger, claim_type="fact", origin="model_synthesis",
               materiality="material", risk_level="high",
               scope="EU", time_scope="as of 2026-01",
               research_artifact_id="ra-1")
    assert c["status"] == "asserted"
    assert c["domain"] == DOMAIN_RESEARCH
    assert c["asserted_by"] == "researcher-1"
    assert c["asserted_by_kind"] == "user"
    assert c["asserted_at"]
    assert c["claim_type"] == "fact"
    assert c["origin"] == "model_synthesis"


def test_create_claim_validation(ledger):
    with pytest.raises(ValueError):
        ledger.create_claim("   ", asserted_by="u")
    with pytest.raises(ValueError):
        ledger.create_claim("x", asserted_by="")
    with pytest.raises(ValueError):
        ledger.create_claim("x", asserted_by="u", claim_type="bogus")
    with pytest.raises(ValueError):
        ledger.create_claim("x", asserted_by="u", status="bogus")
    with pytest.raises(ValueError):
        ledger.create_claim("x", asserted_by="u", origin="bogus")
    with pytest.raises(ValueError):
        ledger.create_claim("x", asserted_by="u", materiality="bogus")


def test_get_and_list_claims(ledger):
    a = _claim(ledger, claim_type="causal")
    b = _claim(ledger, claim_type="temporal",
               research_artifact_id="ra-2")
    assert ledger.get_claim(a["claim_id"])["text"] == "Claim text."
    assert ledger.get_claim("nope") is None
    all_claims = ledger.list_claims()
    assert {c["claim_id"] for c in all_claims} == {a["claim_id"], b["claim_id"]}
    causal = ledger.list_claims(claim_type="causal")
    assert [c["claim_id"] for c in causal] == [a["claim_id"]]
    ra2 = ledger.list_claims(research_artifact_id="ra-2")
    assert [c["claim_id"] for c in ra2] == [b["claim_id"]]
    assert ledger.list_claims(status="supported") == []


# ------------------------------------------------------------ evidence links

def test_link_evidence_required_relations(ledger):
    c = _claim(ledger)
    for rel in ("supports", "contradicts", "contextualizes"):
        link = ledger.link_evidence(
            c["claim_id"], f"ev-{rel}", rel, evidence_kind="source_record",
            assessor="verifier-1", assessment_method="model",
            locator={"page": 3})
        assert link["relation"] == rel
        assert link["evidence_domain"] == DOMAIN_RESEARCH
        assert link["locator"] == {"page": 3}
    links = ledger.list_links(claim_id=c["claim_id"])
    assert len(links) == 3


def test_link_evidence_full_taxonomy_and_fields(ledger):
    c = _claim(ledger)
    link = ledger.link_evidence(
        c["claim_id"], "ev-1", "partially_supports",
        evidence_kind="passage", support_kind="partial",
        rationale="supports only the EU subset",
        assessor="human-1", assessor_kind="user",
        assessment_method="human", assessment_version="wp16-r1",
        confidence=0.7,
        provenance={"source_snapshot": "snap-9"})
    assert link["support_kind"] == "partial"
    assert link["confidence"] == pytest.approx(0.7)
    assert link["provenance"]["source_snapshot"] == "snap-9"


def test_link_evidence_validation(ledger):
    c = _claim(ledger)
    with pytest.raises(ValueError):
        ledger.link_evidence(c["claim_id"], "e", "bogus",
                             evidence_kind="source_record")
    with pytest.raises(ValueError):
        ledger.link_evidence(c["claim_id"], "e", "supports",
                             evidence_kind="bogus")
    with pytest.raises(ValueError):
        ledger.link_evidence(c["claim_id"], "e", "supports",
                             evidence_kind="source_record",
                             support_kind="bogus")
    with pytest.raises(ValueError):
        ledger.link_evidence(c["claim_id"], "e", "supports",
                             evidence_kind="source_record",
                             confidence=1.5)
    with pytest.raises(KeyError):
        ledger.link_evidence("missing", "e", "supports",
                             evidence_kind="source_record")
    # duplicate claim+evidence+relation rejected
    ledger.link_evidence(c["claim_id"], "e1", "supports",
                         evidence_kind="source_record")
    with pytest.raises(ValueError):
        ledger.link_evidence(c["claim_id"], "e1", "supports",
                             evidence_kind="source_record")
    # same evidence, different relation is fine
    ledger.link_evidence(c["claim_id"], "e1", "contradicts",
                         evidence_kind="source_record")


def test_unlink_records_event(ledger):
    c = _claim(ledger)
    link = ledger.link_evidence(c["claim_id"], "e1", "supports",
                                evidence_kind="source_record")
    assert ledger.unlink_evidence(link["link_id"], actor="u1") is True
    assert ledger.list_links(claim_id=c["claim_id"]) == []
    assert ledger.unlink_evidence(link["link_id"], actor="u1") is False
    events = ledger.list_events(c["claim_id"])
    removed = [e for e in events if e["event_type"] == "link_removed"]
    assert removed and removed[0]["actor"] == "u1"


def test_claims_for_evidence_reverse_lookup(ledger):
    c1 = _claim(ledger, text="C1")
    c2 = _claim(ledger, text="C2")
    ledger.link_evidence(c1["claim_id"], "shared-ev", "supports",
                         evidence_kind="ledger_entry")
    ledger.link_evidence(c2["claim_id"], "shared-ev", "contextualizes",
                         evidence_kind="ledger_entry")
    hits = ledger.claims_for_evidence("shared-ev")
    assert {h["claim_id"] for h in hits} == {c1["claim_id"], c2["claim_id"]}
    assert all(h["link"]["evidence_id"] == "shared-ev" for h in hits)


# --------------------------------------------------------- status transitions

def test_status_transitions_valid(ledger):
    c = _claim(ledger)
    cid = c["claim_id"]
    c = ledger.transition_status(cid, "supported", actor="rev-1",
                                 actor_kind="user", reason="E1 supports")
    assert c["status"] == "supported"
    assert c["status_changed_by"] == "rev-1"
    assert c["status_reason"] == "E1 supports"
    c = ledger.transition_status(cid, "contested", actor="rev-2")
    assert c["status"] == "contested"
    c = ledger.transition_status(cid, "refuted", actor="rev-2")
    assert c["status"] == "refuted"
    # withdrawn → asserted reinstatement is the only exit
    c = ledger.transition_status(cid, "withdrawn", actor="rev-2")
    assert c["status"] == "withdrawn"
    c = ledger.transition_status(cid, "asserted", actor="rev-1")
    assert c["status"] == "asserted"


def test_status_transitions_invalid(ledger):
    c = _claim(ledger)
    cid = c["claim_id"]
    with pytest.raises(ValueError):
        ledger.transition_status(cid, "asserted", actor="u")  # no-op
    with pytest.raises(ValueError):
        ledger.transition_status(cid, "bogus", actor="u")
    with pytest.raises(ValueError):
        ledger.transition_status(cid, "supported", actor="")
    with pytest.raises(KeyError):
        ledger.transition_status("missing", "supported", actor="u")
    # withdrawn is terminal except re-assertion
    ledger.transition_status(cid, "withdrawn", actor="u")
    with pytest.raises(ValueError):
        ledger.transition_status(cid, "supported", actor="u")
    # refuted cannot jump straight to supported
    c2 = _claim(ledger, text="other")
    ledger.transition_status(c2["claim_id"], "refuted", actor="u")
    with pytest.raises(ValueError):
        ledger.transition_status(c2["claim_id"], "supported", actor="u")


def test_status_events_provenance(ledger):
    c = _claim(ledger)
    cid = c["claim_id"]
    ledger.transition_status(cid, "supported", actor="rev-1",
                             actor_kind="model", reason="r1")
    ledger.transition_status(cid, "contested", actor="rev-2",
                             reason="conflict found")
    events = ledger.list_events(cid)
    types = [e["event_type"] for e in events]
    assert types == ["claim_asserted", "status_transition",
                     "status_transition"]
    assert events[0]["actor"] == "researcher-1"
    assert events[1]["from_status"] == "asserted"
    assert events[1]["to_status"] == "supported"
    assert events[1]["actor_kind"] == "model"
    assert events[2]["to_status"] == "contested"
    assert events[2]["detail"]["reason"] == "conflict found"


def test_evidence_summary_and_suggestion(ledger):
    c = _claim(ledger)
    cid = c["claim_id"]
    s = ledger.claim_evidence_summary(cid)
    assert s["suggested_status"] == "asserted" and s["link_count"] == 0
    ledger.link_evidence(cid, "e1", "supports", evidence_kind="source_record")
    s = ledger.claim_evidence_summary(cid)
    assert s["suggested_status"] == "supported"
    assert s["supporting"] == 1
    ledger.link_evidence(cid, "e2", "contradicts",
                         evidence_kind="source_record")
    s = ledger.claim_evidence_summary(cid)
    assert s["suggested_status"] == "contested"
    assert s["contested"] is True
    # only contradicting evidence → refuted suggestion
    c2 = _claim(ledger, text="C2")
    ledger.link_evidence(c2["claim_id"], "e3", "contradicts",
                         evidence_kind="passage")
    s2 = ledger.claim_evidence_summary(c2["claim_id"])
    assert s2["suggested_status"] == "refuted"
    # contextual relations never count as support
    c3 = _claim(ledger, text="C3")
    ledger.link_evidence(c3["claim_id"], "e4", "contextualizes",
                         evidence_kind="source_record")
    ledger.link_evidence(c3["claim_id"], "e5", "qualifies",
                         evidence_kind="source_record")
    s3 = ledger.claim_evidence_summary(c3["claim_id"])
    assert s3["suggested_status"] == "asserted"
    assert s3["contextual"] == 2


# ------------------------------------------------------- domain isolation

def test_domain_isolation_same_db(tmp_path):
    """Research and personal claims coexist in one file but are
    unreachable across the boundary — enforced by the service domain,
    not by caller discipline."""
    path = tmp_path / "v5_evidence.sqlite3"
    research = ClaimLedgerService(path, domain=DOMAIN_RESEARCH)
    personal = ClaimLedgerService(path, domain=DOMAIN_PERSONAL)
    try:
        rc = research.create_claim("Research claim.", asserted_by="r1")
        pc = personal.create_claim("Personal note claim.", asserted_by="p1")

        # each ledger sees only its own domain
        assert [c["claim_id"] for c in research.list_claims()] == \
            [rc["claim_id"]]
        assert [c["claim_id"] for c in personal.list_claims()] == \
            [pc["claim_id"]]
        assert research.get_claim(pc["claim_id"]) is None
        assert personal.get_claim(rc["claim_id"]) is None

        # cross-domain creation is refused outright
        with pytest.raises(ValueError):
            research.create_claim("smuggled", asserted_by="r1",
                                  domain=DOMAIN_PERSONAL)
        with pytest.raises(ValueError):
            personal.create_claim("smuggled", asserted_by="p1",
                                  domain=DOMAIN_RESEARCH)

        # cross-domain evidence links are refused both directions
        with pytest.raises(ValueError):
            research.link_evidence(
                rc["claim_id"], "pk-note", "contextualizes",
                evidence_kind="manual_note", evidence_domain=DOMAIN_PERSONAL)
        with pytest.raises(ValueError):
            personal.link_evidence(
                pc["claim_id"], "paper-1", "supports",
                evidence_kind="source_record", evidence_domain=DOMAIN_RESEARCH)

        # same-domain links work on both ledgers
        research.link_evidence(rc["claim_id"], "src-1", "supports",
                               evidence_kind="source_record")
        personal.link_evidence(pc["claim_id"], "note-1", "contextualizes",
                               evidence_kind="manual_note")
        assert len(research.list_links(claim_id=rc["claim_id"])) == 1
        assert len(personal.list_links(claim_id=pc["claim_id"])) == 1
        # link rows also carry domain — no leakage via list_links()
        assert all(link["domain"] == DOMAIN_RESEARCH
                   for link in research.list_links())
        assert all(link["domain"] == DOMAIN_PERSONAL
                   for link in personal.list_links())
    finally:
        research.close()
        personal.close()


def test_invalid_domain_rejected(tmp_path):
    with pytest.raises(ValueError):
        ClaimLedgerService(tmp_path / "x.sqlite3", domain="bogus")


# -------------------------------------------------------------------- HTTP

def _v5_settings(tmp_path: Path, enabled: bool):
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
    app = create_app(_v5_settings(tmp_path, enabled),
                     frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def test_http_flag_off_404(tmp_path):
    with _client(tmp_path, enabled=False) as c:
        u = register(c, "wp16off")
        r = u.req("GET", "/api/v5/claims")
        assert r.status_code == 404
        r = u.req("POST", "/api/v5/claims",
                  json={"text": "hi"})
        assert r.status_code == 404


def test_http_claim_lifecycle(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        u = register(c, "wp16on")
        r = u.req("GET", "/api/v5/evidence/vocab")
        assert r.status_code == 200
        assert "supports" in r.json()["relations"]

        # create
        r = u.req("POST", "/api/v5/claims", json={
            "text": "The trial reduced mortality by 20%.",
            "claim_type": "quantitative", "materiality": "material",
            "origin": "retrieved_source",
            "research_artifact_id": "ra-http-1"})
        assert r.status_code == 200, r.text
        claim = r.json()["claim"]
        cid = claim["claim_id"]
        assert claim["status"] == "asserted"
        assert claim["asserted_by"] == "wp16on"
        assert claim["asserted_by_kind"] == "user"
        assert claim["domain"] == "research"

        # list + get
        r = u.req("GET", "/api/v5/claims?status=asserted")
        assert r.status_code == 200
        assert any(x["claim_id"] == cid for x in r.json()["claims"])
        r = u.req("GET", f"/api/v5/claims/{cid}")
        assert r.status_code == 200
        assert r.json()["claim"]["text"].startswith("The trial")

        # link evidence (all three required relations)
        for i, rel in enumerate(("supports", "contradicts",
                                 "contextualizes")):
            r = u.req("POST", f"/api/v5/claims/{cid}/links", json={
                "evidence_id": f"doc-{i}", "evidence_kind": "passage",
                "relation": rel, "assessment_method": "model",
                "locator": {"page": i + 1}})
            assert r.status_code == 200, r.text
            assert r.json()["link"]["relation"] == rel

        # bad relation → 400
        r = u.req("POST", f"/api/v5/claims/{cid}/links", json={
            "evidence_id": "x", "evidence_kind": "passage",
            "relation": "bogus"})
        assert r.status_code == 400

        # summary: supports + contradicts → contested suggestion
        r = u.req("GET", f"/api/v5/claims/{cid}/summary")
        assert r.status_code == 200
        s = r.json()["summary"]
        assert s["link_count"] == 3
        assert s["suggested_status"] == "contested"

        # transition
        r = u.req("POST", f"/api/v5/claims/{cid}/status",
                  json={"to_status": "contested", "reason": "E1 vs E2"})
        assert r.status_code == 200
        assert r.json()["claim"]["status"] == "contested"
        r = u.req("POST", f"/api/v5/claims/{cid}/status",
                  json={"to_status": "bogus"})
        assert r.status_code == 400

        # events trail
        r = u.req("GET", f"/api/v5/claims/{cid}/events")
        assert r.status_code == 200
        types = [e["event_type"] for e in r.json()["events"]]
        assert types[0] == "claim_asserted"
        assert "status_transition" in types
        assert "link_added" in types

        # links listing + reverse lookup + unlink
        r = u.req("GET", f"/api/v5/claims/{cid}/links")
        assert r.json()["count"] == 3
        link_id = r.json()["links"][0]["link_id"]
        r = u.req("GET", "/api/v5/evidence-links?evidence_id=doc-0")
        assert any(c["claim_id"] == cid for c in r.json()["claims"])
        r = u.req("DELETE", f"/api/v5/evidence-links/{link_id}",
                  json={"reason": "superseded"})
        assert r.status_code == 200
        r = u.req("GET", f"/api/v5/claims/{cid}/links")
        assert r.json()["count"] == 2

        # missing claim → 404 (same as cross-domain — no existence leak)
        r = u.req("GET", "/api/v5/claims/does-not-exist")
        assert r.status_code == 404
