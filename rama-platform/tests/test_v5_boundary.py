"""V5 Part-1 boundary tests — resource/provenance identity & shape layer.

Covers ``rama_server.v5.boundary`` helpers plus the Lane-1/Lane-2 fixes in
``v5/research/synthesis.py`` (single-segment claim URNs, honest source
identity, ``preserve_source_version``).

Boundary helpers validate IDENTITY/SHAPE ONLY — no authz, no existence.
"""
from __future__ import annotations

import pytest

from rama_server.v5 import boundary as B
from rama_server.v5.contracts import (EvidenceRecord, ProvenanceRef,
                                      ResourceRef, ResourceScope,
                                      ResourceType, parse_urn)
from rama_server.v5.resources import ResolutionError, resolve


# ------------------------------------------------------------- id validation

def test_validate_resource_id_accepts_safe_segments():
    for rid in ("d1", "rm_abc123", "snap-2024.01", "a.b_c-d", "0"):
        assert B.validate_resource_id(rid) == rid


@pytest.mark.parametrize("bad", [
    "", " ", "  x", "x ", "a b", "a/b", "a?b=1", "a#frag", "a\nb",
    "a\tb", "ünïcode", "a:b", "a@b", "%2F", "..", "a" * 257,
])
def test_validate_resource_id_rejects_unsafe(bad):
    with pytest.raises(B.BoundaryContractError):
        B.validate_resource_id(bad)


def test_validate_resource_id_rejects_non_str():
    for bad in (None, 123, b"bytes", ["x"]):
        with pytest.raises(B.BoundaryContractError):
            B.validate_resource_id(bad)


def test_boundary_error_is_value_error():
    assert issubclass(B.BoundaryContractError, ValueError)


# ------------------------------------------------------------ resource refs

def test_make_resource_ref_round_trips():
    ref = B.make_resource_ref("document", "d1", version=3,
                              scope={"owner_id": "u1",
                                     "visibility": "private"})
    assert ref.type is ResourceType.DOCUMENT
    assert ref.version == 3
    assert ref.scope.owner_id == "u1"
    assert ref.urn() == "rama://document/d1"
    # URN carries only type+id — version/scope resolve separately
    rtype, rid = parse_urn(ref.urn())
    assert (rtype, rid) == (ResourceType.DOCUMENT, "d1")


def test_make_resource_ref_defaults():
    ref = B.make_resource_ref(ResourceType.TASK, "t_1")
    assert ref.version is None          # never invented
    assert ref.scope.owner_id is None
    assert ref.scope.visibility.value == "private"


@pytest.mark.parametrize("ver", [0, -1, "3", 1.5, True])
def test_make_resource_ref_rejects_invalid_version(ver):
    with pytest.raises(B.BoundaryContractError):
        B.make_resource_ref("document", "d1", version=ver)


def test_make_resource_ref_rejects_bad_type_and_id():
    with pytest.raises(B.BoundaryContractError):
        B.make_resource_ref("not_a_type", "d1")
    with pytest.raises(B.BoundaryContractError):
        B.make_resource_ref("document", "a/b")


def test_parse_resource_ref_accepts_urn_and_ref():
    ref = B.parse_resource_ref("rama://claim/c1")
    assert ref.type is ResourceType.CLAIM and ref.id == "c1"
    assert ref.version is None
    same = B.parse_resource_ref(ref)
    assert same.urn() == "rama://claim/c1"


@pytest.mark.parametrize("urn", [
    "rama://claim/m1/c2",      # 3 segments — the Lane-1 violation shape
    "rama://document/a/b",
    "rama://", "rama://document/", "rama://document/a b",
    "rama://document/a?x=1", "rama://document/a#f",
    "rama://unknown_type/x", "https://example.com/x", "",
    "  rama://document/d1  ",  # parse_urn strips; boundary keeps canonical
])
def test_parse_resource_ref_rejects_bad_urns(urn):
    # note: parse_urn strips whitespace, so the padded URN is VALID input
    # to parse_urn — boundary accepts it and re-emits the canonical form.
    if urn == "  rama://document/d1  ":
        ref = B.parse_resource_ref(urn)
        assert ref.urn() == "rama://document/d1"
        return
    with pytest.raises(B.BoundaryContractError):
        B.parse_resource_ref(urn)


def test_validate_resource_ref_round_trip_check():
    good = B.make_resource_ref("shelf_note", "sn_1", version=2)
    assert B.validate_resource_ref(good) is good
    # tampered id that cannot round-trip through the URN grammar —
    # construct bypassing validation (contract-level validator also rejects it)
    bad = ResourceRef.model_construct(type=ResourceType.DOCUMENT, id="a/b",
                                    scope=ResourceScope(), version=None)
    with pytest.raises(B.BoundaryContractError):
        B.validate_resource_ref(bad)


def test_validate_resource_ref_accepts_urn_string():
    ref = B.validate_resource_ref("rama://evidence/e9")
    assert ref.type is ResourceType.EVIDENCE


# ---------------------------------------------------------- provenance refs

def test_make_provenance_ref_allowed_relations():
    for rel in sorted(B.ALLOWED_PROVENANCE_RELATIONS):
        p = B.make_provenance_ref("rama://source/s1", rel,
                                  resource_version=2, locator="page 3")
        assert isinstance(p, ProvenanceRef)
        assert p.relation == rel
        assert p.resource_version == 2


def test_make_provenance_ref_rejects_bad_relation():
    for rel in ("supports", "SUPPORTS", "parses_into", "", None, 5):
        with pytest.raises(B.BoundaryContractError):
            B.make_provenance_ref("rama://source/s1", rel)


def test_make_provenance_ref_locator_limits():
    # whitespace inside a locator is legitimate free text
    p = B.make_provenance_ref("rama://source/s1", "quoted_from",
                              locator="  page 4, §2.1  ")
    assert p.locator == "  page 4, §2.1  "
    with pytest.raises(B.BoundaryContractError):
        B.make_provenance_ref("rama://source/s1", "quoted_from",
                              locator="x" * 2049)
    ok = B.make_provenance_ref("rama://source/s1", "quoted_from",
                               locator="x" * 2048)
    assert len(ok.locator) == 2048
    with pytest.raises(B.BoundaryContractError):
        B.make_provenance_ref("rama://source/s1", "quoted_from", locator=42)


def test_make_provenance_ref_rejects_bad_urn_and_version():
    with pytest.raises(B.BoundaryContractError):
        B.make_provenance_ref("not-a-urn", "derived_from")
    with pytest.raises(B.BoundaryContractError):
        B.make_provenance_ref("rama://source/s1", "derived_from",
                              resource_version=0)
    with pytest.raises(B.BoundaryContractError):
        B.make_provenance_ref("rama://source/s1", "derived_from",
                              resource_version="2")


def test_make_provenance_ref_accepts_resource_ref():
    ref = B.make_resource_ref("document", "d7")
    p = B.make_provenance_ref(ref, "reviewed_against")
    assert p.resource_urn == "rama://document/d7"


def test_normalize_provenance_variants():
    p1 = B.make_provenance_ref("rama://source/s1", "derived_from",
                               resource_version=1, locator="p1")
    assert B.normalize_provenance(p1).resource_urn == p1.resource_urn
    p2 = B.normalize_provenance({
        "urn": "rama://claim/c1", "relation": "computed_from",
        "version": 4, "locator": "L9"})
    assert p2.resource_urn == "rama://claim/c1"
    assert p2.relation == "computed_from"
    assert p2.resource_version == 4
    p3 = B.normalize_provenance({
        "resource_urn": "rama://task/t1", "relation": "quoted_from"})
    assert p3.resource_version is None   # never invented
    for bad in ({"relation": "derived_from"},          # no urn
                {"resource_urn": "rama://source/s1"},  # no relation
                "rama://source/s1", 42, None):
        with pytest.raises(B.BoundaryContractError):
            B.normalize_provenance(bad)


# --------------------------------------------------------------- handoffs

def test_validate_handoff_happy_path():
    out = B.validate_handoff("rama://source/s1", "rama://document/d1",
                             provenance=[{
                                 "resource_urn": "rama://source/s1",
                                 "relation": "derived_from",
                                 "resource_version": 2}])
    assert out["source_urn"] == "rama://source/s1"
    assert out["derived_urn"] == "rama://document/d1"
    assert len(out["provenance"]) == 1
    assert out["provenance"][0].resource_version == 2


def test_validate_handoff_rejects_self_derivation():
    with pytest.raises(B.BoundaryContractError):
        B.validate_handoff("rama://document/d1", "rama://document/d1")
    # same id, different type → different URN → allowed
    out = B.validate_handoff("rama://document/d1", "rama://claim/d1")
    assert out["source_urn"] != out["derived_urn"]


def test_validate_handoff_rejects_self_loop_edge():
    with pytest.raises(B.BoundaryContractError):
        B.validate_handoff("rama://source/s1", "rama://document/d1",
                           provenance={
                               "resource_urn": "rama://document/d1",
                               "relation": "derived_from"})


def test_validate_handoff_duplicate_edges_preserved():
    """Duplicate provenance edges are NOT silently deduped or rejected —
    the boundary layer records shape, not graph policy (append-only)."""
    edge = {"resource_urn": "rama://source/s1", "relation": "derived_from"}
    out = B.validate_handoff("rama://source/s1", "rama://document/d1",
                             provenance=[edge, dict(edge)])
    assert len(out["provenance"]) == 2


def test_validate_handoff_rejects_invalid_endpoints():
    with pytest.raises(B.BoundaryContractError):
        B.validate_handoff("rama://a/b/c", "rama://document/d1")
    with pytest.raises(B.BoundaryContractError):
        B.validate_handoff("rama://source/s1", 42)


# ---------------------------------------------------- preserve_source_version

def test_preserve_source_version_explicit_wins():
    src = {"source_version": 7}
    rec = {"source_version": 3}
    out = B.preserve_source_version(src, rec)
    assert out["source_version"] == 3      # explicit never overwritten
    assert rec["source_version"] == 3      # inputs not mutated


def test_preserve_source_version_fills_from_source():
    out = B.preserve_source_version({"version": 5},
                                    {"source_version": None})
    assert out["source_version"] == 5
    # source_version key takes precedence over generic version
    out = B.preserve_source_version({"source_version": 2, "version": 9},
                                    {"source_version": None})
    assert out["source_version"] == 2


def test_preserve_source_version_null_and_historical():
    # null everywhere → stays None (never invented)
    out = B.preserve_source_version({}, {"source_version": None})
    assert out["source_version"] is None
    # historical (non-current) version is preserved verbatim
    out = B.preserve_source_version({"version": 1},
                                    {"source_version": None})
    assert out["source_version"] == 1
    # explicit null on contract + absent on source → None
    out = B.preserve_source_version({"other": 1}, {})
    assert out["source_version"] is None


@pytest.mark.parametrize("bad", ["3", 0, -2, 1.5, True])
def test_preserve_source_version_rejects_invalid(bad):
    with pytest.raises(B.BoundaryContractError):
        B.preserve_source_version({"version": bad},
                                  {"source_version": None})
    with pytest.raises(B.BoundaryContractError):
        B.preserve_source_version({}, {"source_version": bad})


def test_preserve_source_version_requires_mappings():
    with pytest.raises(B.BoundaryContractError):
        B.preserve_source_version("x", {})
    with pytest.raises(B.BoundaryContractError):
        B.preserve_source_version({}, "x")


# ------------------------------------------------- synthesis contract fixes

def test_synthesis_claim_urn_single_segment_and_source_urn_honest():
    from rama_server.v5.research import synthesis as msyn
    output = msyn.build_synthesis_output(
        {"id": "rm_abc", "question": "q"},
        {"run_id": "run1", "status": "completed", "answer": "a [S1].",
         "citations": [{"marker": "S1", "title": "t",
                        "url": "https://x.test/doc", "provenance": "web"}]},
        claims=[{"text": "a [S1].", "markers": ["S1"],
                 "claim_id": None, "persisted": False}],
    )
    link = output["claims"][0]["evidence"][0]
    # no fabricated rama://source/web_<digest> URN
    assert link["source_urn"] is None
    assert link["source_url"] == "https://x.test/doc"
    recs = msyn.to_contract_records(output)
    assert len(recs) == 1
    rec = recs[0]
    rtype, rid = parse_urn(rec["claim_urn"])
    assert rtype is ResourceType.CLAIM and "/" not in rid
    # web source falls back to its canonical URL — EvidenceRecord-valid
    model = EvidenceRecord.model_validate(rec)
    assert model.source_urn == "https://x.test/doc"
    assert model.source_version is None      # not invented


def test_synthesis_source_version_preserved_when_declared():
    from rama_server.v5.research import synthesis as msyn
    output = msyn.build_synthesis_output(
        {"id": "rm_abc", "question": "q"},
        {"run_id": "run1", "status": "completed", "answer": "a [S1].",
         "citations": [{"marker": "S1", "title": "t",
                        "url": "https://x.test/d",
                        "source_version": 4}]},
        claims=[{"text": "a [S1].", "markers": ["S1"],
                 "claim_id": None, "persisted": False}],
    )
    recs = msyn.to_contract_records(output)
    assert recs[0]["source_version"] == 4
    # and it still validates against the contract model
    EvidenceRecord.model_validate(recs[0])


def test_synthesis_real_source_urn_passes_through():
    from rama_server.v5.research import synthesis as msyn
    output = msyn.build_synthesis_output(
        {"id": "rm_abc", "question": "q"},
        {"run_id": "run1", "status": "completed", "answer": "a [S1].",
         "citations": [{"marker": "S1", "title": "t",
                        "source_urn": "rama://document/d9",
                        "url": "https://x.test/d"}]},
        claims=[{"text": "a [S1].", "markers": ["S1"],
                 "claim_id": None, "persisted": False}],
    )
    recs = msyn.to_contract_records(output)
    assert recs[0]["source_urn"] == "rama://document/d9"


# ------------------------------------- cross-owner resolver equivalence

class _Idx:
    def __init__(self, doc=None, col=None):
        self._d, self._c = doc, col
    def get_document(self, i):
        return self._d
    def get_collection(self, i):
        return self._c


class _Req:
    def __init__(self, index):
        class S: pass
        self.app = type("A", (), {"state": S()})()
        self.app.state.index = index


class _P:
    def __init__(self, uid): self.user_id = uid


def test_missing_and_unauthorized_are_equivalent_404():
    """Cross-owner resolution must be indistinguishable from missing —
    the boundary layer adds no existence leak on top."""
    owned = _Idx(doc={"document_id": "d1", "collection_id": "c1",
                      "created_by": "u1", "status": "ready"},
                 col={"collection_id": "c1", "owner_id": "u1"})
    missing = _Idx(doc=None, col=None)
    # unauthorized (exists, wrong owner) vs missing (no doc at all)
    with pytest.raises(ResolutionError) as e1:
        resolve(_Req(owned), "rama://document/d1", _P("u2"))
    with pytest.raises(ResolutionError) as e2:
        resolve(_Req(missing), "rama://document/d1", _P("u2"))
    assert str(e1.value) == str(e2.value) == "Resource not found."
    # owner still resolves — equivalence is about non-owners only
    res = resolve(_Req(owned), "rama://document/d1", _P("u1"))
    assert res.ref.id == "d1"
