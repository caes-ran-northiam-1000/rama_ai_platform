"""V5 Part-2 tests — evidence lineage facade + consistency auditor.

Service-level coverage of the MA Part-2 spec scenarios that apply below
the HTTP layer: claim→evidence chain resolution through REAL resolvers
(``V5IndexService.resolve_citation`` for passages, ``SourceIntakeService``
for intake sources/snapshots, the claims store for claim targets),
source→dependent-claims reverse traversal, resolver authz (missing ≡
unauthorized → ``None``), traversal limits, and the six audit finding
codes.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from rama_server.rag.index import KnowledgeIndex
from rama_server.settings import load_settings
from rama_server.v5.evidence import (ClaimLedgerService, DOMAIN_PERSONAL,
                                     DOMAIN_RESEARCH, EvidenceAuditor,
                                     EvidenceResolutionError,
                                     LineageLimits, LineageService,
                                     build_resolvers)
from rama_server.v5.index_service import V5IndexService
from rama_server.v5.intake.service import SourceIntakeService

from conftest import make_settings


# ----------------------------------------------------------------- fixtures

@pytest.fixture
def ledger(tmp_path):
    svc = ClaimLedgerService(tmp_path / "v5_evidence.sqlite3")
    yield svc
    svc.close()


@pytest.fixture
def personal_ledger(tmp_path):
    svc = ClaimLedgerService(tmp_path / "v5_evidence_personal.sqlite3",
                             domain=DOMAIN_PERSONAL)
    yield svc
    svc.close()


@pytest.fixture
def index(tmp_path):
    return KnowledgeIndex(tmp_path / "k.sqlite3")


@pytest.fixture
def index_svc(index):
    return V5IndexService(index)


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
def intake(settings):
    return SourceIntakeService(settings)


def _principal(uid: str) -> SimpleNamespace:
    return SimpleNamespace(user_id=uid, is_admin=False)


def _mk_doc(index, col_id, name="d.txt", created_by="u1", sha="h1",
            text="quantum zebra knowledge base"):
    doc = index.create_document(col_id, name, "text", sha, 10, created_by)
    index.add_chunks(doc["document_id"], col_id,
                     [{"text": text, "question": "what is it?",
                       "page": 3, "heading": "Intro"}], 1, None)
    return doc


def _cite(index_svc, user_id="u1"):
    recs, _ = index_svc.retrieve_citations("quantum zebra", user_id)
    assert recs, "expected a retrievable chunk"
    return recs[0]


def _claim(ledger, text="A checkable claim.", **kw):
    kw.setdefault("asserted_by", "researcher-1")
    kw.setdefault("asserted_by_kind", "user")
    return ledger.create_claim(text, **kw)


def _link(ledger, claim_id, evidence_id, *, kind="passage",
          relation="supports", locator=None, provenance=None, **kw):
    return ledger.link_evidence(
        claim_id, evidence_id, relation, evidence_kind=kind,
        locator=locator, provenance=provenance, **kw)


def _resolvers(index_svc, intake, ledger, user_id="u1"):
    return build_resolvers(index_service=index_svc, intake=intake,
                           claims=ledger, user_id=user_id)


def _lineage(ledger, resolvers, **limits):
    return LineageService(claims=ledger, resolvers=resolvers,
                          limits=LineageLimits(**limits) if limits else None)


def _mk_source(intake, tmp_path, settings, uid="u1", visibility="private",
               content="Rama intake test document.\n\nProvenance paragraph."):
    """Register + capture a local_doc source → (source, snapshot)."""
    f = settings.data_root / "inbox" / f"notes-{uid}-{visibility}.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content)
    src = intake.register(kind="local_doc", uri=str(f), name="notes",
                          visibility=visibility, principal=_principal(uid))
    out = intake.capture(src["source_id"], _principal(uid))
    return out["source"], out["snapshot"]


# ------------------------------------------------------ claim → evidence --

def test_resolve_claim_passage_evidence(index, index_svc, ledger):
    col = index.create_collection("Mine", owner_id="u1")
    doc = _mk_doc(index, col["collection_id"])
    cite = _cite(index_svc)
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], cite["cite_id"], kind="passage")

    lin = _lineage(ledger, _resolvers(index_svc, None, ledger))
    out = lin.resolve_claim(claim["claim_id"])
    assert out["summary"]["resolved"] == 1
    entry = out["links"][0]
    assert entry["resolution"] == "resolved"
    assert entry["target_kind"] == "passage"
    assert entry["target"]["id"] == cite["cite_id"]
    assert entry["target"]["record"]["document_id"] == doc["document_id"]
    assert "quantum zebra" in entry["target"]["record"]["text"]


def test_resolve_claim_urn_routing(index, index_svc, ledger):
    """``rama://`` evidence_ids route by URN resource type — the declared
    ``evidence_kind`` is only the fallback for bare ids. (Passage chunk
    ids contain ':' and are NOT URN-grammar-safe, so URN-form passages
    honestly report ``invalid_urn`.)"""
    col = index.create_collection("Mine", owner_id="u1")
    doc = _mk_doc(index, col["collection_id"])
    cite = _cite(index_svc)
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], f"rama://document/{doc['document_id']}",
          kind="passage")
    _link(ledger, claim["claim_id"],
          f"rama://passage/{cite['cite_id']}", kind="passage",
          relation="contextualizes")
    lin = _lineage(ledger, _resolvers(index_svc, None, ledger))
    out = lin.resolve_claim(claim["claim_id"])
    by_eid = {e["evidence_id"]: e for e in out["links"]}
    doc_link = by_eid[f"rama://document/{doc['document_id']}"]
    assert doc_link["resolution"] == "resolved"
    assert doc_link["target_kind"] == "document"
    # chunk cite_id "doc:0" is not a legal URN id segment → invalid_urn
    bad = by_eid[f"rama://passage/{cite['cite_id']}"]
    assert bad["resolution"] == "invalid_urn"


def test_resolve_claim_missing_and_unauthorized_passage(index, index_svc,
                                                        ledger):
    mine = index.create_collection("Mine", owner_id="u1")
    other = index.create_collection("Theirs", owner_id="u2")
    _mk_doc(index, mine["collection_id"], sha="m1")
    _mk_doc(index, other["collection_id"], sha="o1")
    cite_u1 = _cite(index_svc, "u1")
    cite_u2 = _cite(index_svc, "u2")
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], "chunk:does-not-exist", kind="passage")
    _link(ledger, claim["claim_id"], cite_u2["cite_id"], kind="passage",
          relation="contextualizes")

    lin = _lineage(ledger, _resolvers(index_svc, None, ledger, "u1"))
    out = lin.resolve_claim(claim["claim_id"])
    by_eid = {e["evidence_id"]: e for e in out["links"]}
    # missing and unauthorized are BOTH 'unresolved' — indistinguishable
    assert by_eid["chunk:does-not-exist"]["resolution"] == "unresolved"
    assert by_eid[cite_u2["cite_id"]]["resolution"] == "unresolved"
    assert by_eid[cite_u2["cite_id"]]["target"] is None
    # sanity: u1's own chunk resolves under the same resolver set
    _link(ledger, claim["claim_id"], cite_u1["cite_id"], kind="passage",
          relation="qualifies")
    out = lin.resolve_claim(claim["claim_id"])
    e = {x["evidence_id"]: x for x in out["links"]}
    assert e[cite_u1["cite_id"]]["resolution"] == "resolved"


def test_resolve_claim_no_resolver_and_invalid_urn(ledger):
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], "ledger-123", kind="ledger_entry")
    _link(ledger, claim["claim_id"], "rama://bogus/thing", kind="passage",
          relation="contextualizes")
    _link(ledger, claim["claim_id"], "not a urd at all :::", kind="passage",
          relation="qualifies")
    lin = _lineage(ledger, {})   # no resolvers at all
    out = lin.resolve_claim(claim["claim_id"])
    by_eid = {e["evidence_id"]: e for e in out["links"]}
    assert by_eid["ledger-123"]["resolution"] == "no_resolver"
    assert by_eid["rama://bogus/thing"]["resolution"] == "invalid_urn"
    assert by_eid["not a urd at all :::"]["resolution"] == "no_resolver"


def test_resolve_claim_missing_claim_raises(ledger):
    lin = _lineage(ledger, {})
    with pytest.raises(EvidenceResolutionError):
        lin.resolve_claim("no-such-claim")


# ------------------------------------------------------------- intake -----

def test_resolve_claim_intake_source_and_snapshot(intake, ledger, settings,
                                                  tmp_path):
    src, snap = _mk_source(intake, tmp_path, settings)
    resolvers = _resolvers(None, intake, ledger, "u1")
    lin = _lineage(ledger, resolvers)

    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], src["source_id"], kind="source_record")
    _link(ledger, claim["claim_id"],
          f"rama://source_snapshot/{snap['snapshot_id']}", kind="snapshot",
          relation="contextualizes")

    out = lin.resolve_claim(claim["claim_id"])
    by_eid = {e["evidence_id"]: e for e in out["links"]}
    s = by_eid[src["source_id"]]
    assert s["resolution"] == "resolved"
    assert s["target"]["kind"] == "source"
    assert s["target"]["version"] == src["version"] == 1
    assert s["target"]["content_hash"] == src["content_hash"]
    snap_entry = by_eid[f"rama://source_snapshot/{snap['snapshot_id']}"]
    assert snap_entry["resolution"] == "resolved"
    assert snap_entry["target"]["kind"] == "source_snapshot"
    assert snap_entry["target"]["version"] == snap["version"] == 1
    assert snap_entry["target"]["content_hash"] == snap["content_hash"]


def test_resolve_claim_intake_source_cross_user_unresolved(
        intake, ledger, settings, tmp_path):
    src, _ = _mk_source(intake, tmp_path, settings, uid="u2",
                        visibility="private")
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], src["source_id"], kind="source_record")
    # resolver built for u1 — u2's private source must be invisible
    lin = _lineage(ledger, _resolvers(None, intake, ledger, "u1"))
    out = lin.resolve_claim(claim["claim_id"])
    assert out["links"][0]["resolution"] == "unresolved"
    assert out["links"][0]["target"] is None
    # same source IS visible to its owner
    lin2 = _lineage(ledger, _resolvers(None, intake, ledger, "u2"))
    out2 = lin2.resolve_claim(claim["claim_id"])
    assert out2["links"][0]["resolution"] == "resolved"


def test_resolve_claim_snapshot_requires_parent_authz(
        intake, ledger, settings, tmp_path):
    src, snap = _mk_source(intake, tmp_path, settings, uid="u2",
                           visibility="private")
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], snap["snapshot_id"], kind="snapshot")
    lin = _lineage(ledger, _resolvers(None, intake, ledger, "u1"))
    out = lin.resolve_claim(claim["claim_id"])
    assert out["links"][0]["resolution"] == "unresolved"


def test_resolve_claim_claim_target_and_chain(index, index_svc, ledger):
    col = index.create_collection("Mine", owner_id="u1")
    _mk_doc(index, col["collection_id"])
    cite = _cite(index_svc)

    leaf = _claim(ledger, "Leaf claim.")
    _link(ledger, leaf["claim_id"], cite["cite_id"], kind="passage")
    root = _claim(ledger, "Root claim cites leaf claim.")
    _link(ledger, root["claim_id"], f"rama://claim/{leaf['claim_id']}",
          kind="passage")  # evidence_kind must be a ledger kind; URN routes

    lin = _lineage(ledger, _resolvers(index_svc, None, ledger))
    chain = lin.claim_chain(root["claim_id"])
    entry = chain["links"][0]
    assert entry["resolution"] == "resolved"
    assert entry["target_kind"] == "claim"
    assert entry["chain"]["claim_id"] == leaf["claim_id"]
    assert entry["chain"]["links"][0]["target_kind"] == "passage"
    assert entry["chain"]["depth"] == 1


def test_claim_chain_cycle_safe(ledger):
    a = _claim(ledger, "Claim A.")
    b = _claim(ledger, "Claim B.")
    _link(ledger, a["claim_id"], f"rama://claim/{b['claim_id']}",
          kind="passage")
    _link(ledger, b["claim_id"], f"rama://claim/{a['claim_id']}",
          kind="passage", relation="contextualizes")
    lin = _lineage(ledger, build_resolvers(claims=ledger))
    chain = lin.claim_chain(a["claim_id"])
    child = chain["links"][0]["chain"]
    assert child["claim_id"] == b["claim_id"]
    # B links back to A → cycle marker, not infinite recursion
    back = child["links"][0]["chain"]
    assert back["cycle"] is True


def test_claim_chain_depth_limit(ledger):
    claims = [_claim(ledger, f"Claim {i}.") for i in range(6)]
    for i in range(5):
        _link(ledger, claims[i]["claim_id"],
              f"rama://claim/{claims[i + 1]['claim_id']}", kind="passage")
    lin = _lineage(ledger, build_resolvers(claims=ledger),
                   max_chain_depth=2)
    chain = lin.claim_chain(claims[0]["claim_id"])
    depth = chain["depth"]
    node = chain
    seen = []
    while node.get("links") and node["links"][0].get("chain"):
        seen.append(node["claim_id"])
        node = node["links"][0]["chain"]
    assert depth == 0
    assert len(seen) <= 3  # root + depth 1 + depth 2


# ------------------------------------------------- source → dependents ----

def test_dependent_claims_from_intake_source(intake, ledger, settings,
                                             tmp_path):
    src, snap = _mk_source(intake, tmp_path, settings)
    resolvers = _resolvers(None, intake, ledger, "u1")
    lin = _lineage(ledger, resolvers)

    c1 = _claim(ledger, "Claim citing the source record.")
    c2 = _claim(ledger, "Claim citing a snapshot.")
    c3 = _claim(ledger, "Unrelated claim.")
    _link(ledger, c1["claim_id"], src["source_id"], kind="source_record")
    _link(ledger, c2["claim_id"], f"rama://source/{src['source_id']}",
          kind="source_record", relation="contextualizes")
    _link(ledger, c2["claim_id"], snap["snapshot_id"], kind="snapshot",
          relation="qualifies")

    out = lin.dependent_claims(src["source_id"])
    ids = {c["claim_id"] for c in out["claims"]}
    assert ids == {c1["claim_id"], c2["claim_id"]}
    # c2 cites via TWO member ids — both links are reported under one claim
    c2_entry = next(c for c in out["claims"] if c["claim_id"] == c2["claim_id"])
    assert len(c2_entry["links"]) == 2
    assert c3["claim_id"] not in ids


def test_dependent_claims_document_chunk_expansion(index, index_svc, ledger):
    col = index.create_collection("Mine", owner_id="u1")
    doc = _mk_doc(index, col["collection_id"])
    chunk_id = f'{doc["document_id"]}:0'
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], chunk_id, kind="passage")

    lin = _lineage(ledger, _resolvers(index_svc, None, ledger))
    out = lin.dependent_claims({"kind": "document", "id": doc["document_id"]})
    assert out["source"]["kind"] == "document"
    assert chunk_id in out["evidence_ids"]
    assert [c["claim_id"] for c in out["claims"]] == [claim["claim_id"]]


def test_dependent_claims_unauthorized_and_missing_source(
        intake, ledger, settings, tmp_path):
    src, _ = _mk_source(intake, tmp_path, settings, uid="u2",
                        visibility="private")
    lin = _lineage(ledger, _resolvers(None, intake, ledger, "u1"))
    with pytest.raises(EvidenceResolutionError):
        lin.dependent_claims(src["source_id"])       # unauthorized → error
    with pytest.raises(EvidenceResolutionError):
        lin.dependent_claims("src_does_not_exist")   # missing → same error


def test_lineage_limits_truncate_links(ledger):
    claim = _claim(ledger)
    for i in range(3):
        _link(ledger, claim["claim_id"], f"ev-{i}", kind="passage",
              relation="contextualizes" if i else "supports")
    lin = _lineage(ledger, {}, max_links_per_claim=2)
    out = lin.resolve_claim(claim["claim_id"])
    assert out["truncated"] is True
    assert len(out["links"]) == 2


# ------------------------------------------------------------------ audit --

def _audit(ledger, resolvers=None, **kw):
    return EvidenceAuditor(ledgers=ledger, resolvers=resolvers, **kw)


def test_audit_clean_index(ledger, index, index_svc):
    col = index.create_collection("Mine", owner_id="u1")
    _mk_doc(index, col["collection_id"])
    cite = _cite(index_svc)
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], cite["cite_id"], kind="passage")
    result = _audit(ledger, _resolvers(index_svc, None, ledger)).audit()
    assert result["ok"] is True
    assert result["findings"] == []
    assert result["domains"][DOMAIN_RESEARCH]["links"] == 1
    assert result["schema"] == "v5.evidence.audit/1"


def test_audit_orphan_link(ledger, tmp_path):
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], "ev-orphan", kind="passage")
    # simulate a deleted claim row (no public delete API — direct SQL)
    with sqlite3.connect(ledger.path) as conn:
        conn.execute("DELETE FROM v5_claims WHERE claim_id=?",
                     (claim["claim_id"],))
        conn.commit()
    result = _audit(ledger, {}).audit()
    assert result["ok"] is False
    codes = {f["code"] for f in result["findings"]}
    assert "orphan_link" in codes
    assert result["counts"]["orphan_link"] == 1


def test_audit_unresolvable_evidence(ledger):
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], "ev-gone", kind="passage")
    _link(ledger, claim["claim_id"], "ledger-entry-1", kind="ledger_entry",
          relation="contextualizes")
    result = _audit(ledger, {}).audit()
    codes = [f["code"] for f in result["findings"]]
    assert codes.count("unresolvable_evidence") == 2
    details = {f["detail"] for f in result["findings"]}
    assert any("no resolver" in d for d in details)


def test_audit_missing_version_and_hash_mismatch(
        intake, ledger, settings, tmp_path):
    src, _ = _mk_source(intake, tmp_path, settings)
    resolvers = _resolvers(None, intake, ledger, "u1")
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], src["source_id"], kind="source_record",
          locator={"version": 99, "content_hash": "0" * 64})
    result = _audit(ledger, resolvers).audit()
    codes = {f["code"] for f in result["findings"]}
    assert "missing_version" in codes
    assert "hash_mismatch" in codes
    assert result["ok"] is False
    # version pin that MATCHES current version → no finding
    claim2 = _claim(ledger, "Second claim.")
    _link(ledger, claim2["claim_id"], src["source_id"], kind="source_record",
          locator={"version": src["version"],
                   "content_hash": src["content_hash"]},
          relation="contextualizes")
    result2 = _audit(ledger, resolvers).audit()
    # only the first claim's bad pins remain
    assert result2["counts"]["missing_version"] == 1
    assert result2["counts"]["hash_mismatch"] == 1


def test_audit_cross_domain_link(ledger, tmp_path):
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], "ev-x", kind="passage")
    with sqlite3.connect(ledger.path) as conn:
        conn.execute("UPDATE v5_claim_links SET evidence_domain='personal' "
                     "WHERE claim_id=?", (claim["claim_id"],))
        conn.commit()
    result = _audit(ledger, {}).audit()
    codes = {f["code"] for f in result["findings"]}
    assert "cross_domain_link" in codes


def test_audit_invalid_urn(ledger):
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], "rama://bogus/id", kind="passage")
    result = _audit(ledger, {}).audit()
    codes = {f["code"] for f in result["findings"]}
    assert "invalid_urn" in codes
    assert result["counts"]["invalid_urn"] == 1


def test_audit_multi_domain_ledgers(ledger, personal_ledger):
    c_research = _claim(ledger, "Research claim.")
    _link(ledger, c_research["claim_id"], "ev-r", kind="passage")
    c_personal = personal_ledger.create_claim(
        "Personal claim.", asserted_by="note-taker",
        asserted_by_kind="user")
    personal_ledger.link_evidence(
        c_personal["claim_id"], "ev-p", "supports", evidence_kind="passage")
    auditor = EvidenceAuditor(
        ledgers={DOMAIN_RESEARCH: ledger, DOMAIN_PERSONAL: personal_ledger},
        resolvers={})
    result = auditor.audit()
    assert set(result["domains"]) == {DOMAIN_RESEARCH, DOMAIN_PERSONAL}
    assert result["domains"][DOMAIN_RESEARCH]["links"] == 1
    assert result["domains"][DOMAIN_PERSONAL]["links"] == 1
    # personal claim cites 'ev-p' which is unresolvable → finding per domain
    assert result["counts"]["unresolvable_evidence"] == 2


def test_audit_read_only(ledger):
    claim = _claim(ledger)
    _link(ledger, claim["claim_id"], "ev-ro", kind="passage")
    before = ledger.list_links()
    _audit(ledger, {}).audit()
    assert ledger.list_links() == before
