"""P2-01 tests — research synthesis claims → ClaimLedgerService wiring.

Covers:
- mission run → claims + claim→evidence links persisted in the research
  ``ClaimLedgerService`` (``v5_evidence.sqlite3``);
- provenance (mission_id / run_id / source refs) on every link;
- relation taxonomy mapping from the V4 claim-support heuristic;
- honest refs: no fabricated ``rama://source/web_<digest>`` URNs, valid
  single-segment ``rama://claim/<id>`` URNs, source_version preserved.
"""
from __future__ import annotations

import asyncio

import pytest

from rama_server.v5.evidence import ClaimLedgerService, DOMAIN_RESEARCH
from rama_server.v5.research import (
    ResearchMissionRunner,
    ResearchMissionService,
    ResearchMissionStore,
    synthesis as msyn,
)
from rama_server.v5.research import ledger as mledger
from rama_server.v4.missions import _common as v4_common
from rama_server.v4.research.stages import STAGES


@pytest.fixture
def service(tmp_path):
    store = ResearchMissionStore(tmp_path / "v5_research.sqlite3")
    svc = ResearchMissionService(store)
    yield svc
    store.close()


@pytest.fixture
def ledger(tmp_path):
    led = ClaimLedgerService(tmp_path / "v5_evidence.sqlite3",
                             domain=DOMAIN_RESEARCH)
    yield led
    led.close()


def principal(user="u1", tenant="t1", admin=False, workspaces=()):
    return v4_common.Principal(
        tenant_id=tenant, user_id=user,
        workspace_ids=tuple(workspaces), is_admin=admin)


def _run_result(**over):
    stages = [
        {"name": n, "status": "completed", "artifacts": {}}
        for n in STAGES
    ]
    data = {
        "run_id": "run_p2_1",
        "status": "completed",
        "mode": "quick",
        "query": "what is the mission lifecycle",
        "answer": ("Missions move through draft to done states [S1]. "
                   "Evidence is tracked per claim [S1]."),
        "citations": [
            {"marker": "S1", "title": "Mission docs",
             "url": "https://example.com/missions", "provenance": "web",
             "snippet_only": False, "fetch_status": "fetched"},
        ],
        "stages": stages,
        "notes": [],
        "claims_registered": 0,
        "degraded": False,
        "error": None,
    }
    data.update(over)
    return data


def _executor(data=None):
    async def _exec(request, on_step):
        return dict(data if data is not None else _run_result())
    return _exec


def _run_mission(service, ledger=None, data=None):
    p = principal()
    m = service.create(p, question="What is the mission lifecycle?")
    runner = ResearchMissionRunner(
        service, executor=_executor(data), claim_ledger=ledger)
    done = asyncio.run(runner.run(p, m["id"]))
    return p, done


# ------------------------------------------------------- ledger persistence

def test_mission_claims_persisted_to_ledger(service, ledger):
    p, done = _run_mission(service, ledger)
    assert done["status"] == "evidence_ready"
    stats = done["result"]["claim_ledger"]
    assert stats is not None
    assert stats["claims_total"] >= 1
    assert stats["claims_created"] == stats["claims_total"]
    assert stats["links_added"] >= 1
    assert stats["errors"] == []

    claims = ledger.list_claims()
    assert len(claims) == stats["claims_total"]
    for claim in claims:
        assert claim["domain"] == DOMAIN_RESEARCH
        assert claim["origin"] == "model_synthesis"
        assert claim["asserted_by_kind"] == "service"
        assert claim["research_artifact_id"] == done["id"]
        assert claim["status"] == "asserted"  # citation ≠ verified support

    # claim dicts in the mission result now carry real ledger ids
    for claim in done["result"]["claims"]:
        assert claim["persisted"] is True
        assert claim["claim_id"]
        assert ledger.get_claim(claim["claim_id"]) is not None

    # synthesis output claims carry the same ids → real claim URNs
    for claim in done["result"]["synthesis"]["claims"]:
        assert claim["claim_id"]
        assert claim["persisted"] is True


def test_claim_evidence_links_resolvable(service, ledger):
    p, done = _run_mission(service, ledger)
    claim_row = ledger.list_claims()[0]
    cid = claim_row["claim_id"]

    links = ledger.list_links(claim_id=cid)
    assert links, "expected claim→evidence links"
    link = links[0]
    assert link["domain"] == DOMAIN_RESEARCH
    assert link["evidence_domain"] == DOMAIN_RESEARCH
    assert link["relation"] in {
        "supports", "partially_supports", "contradicts", "qualifies",
        "contextualizes", "insufficient", "irrelevant",
        "outdated_for_scope", "duplicate_dependent", "ambiguous"}
    # honest evidence id: url:<canonical url> (no source_id on this cit)
    assert link["evidence_id"] == "url:https://example.com/missions"
    assert link["evidence_kind"] == "external_record"
    assert link["support_kind"] == "direct"
    # provenance: mission + run + marker + source refs
    prov = link["provenance"]
    assert prov["mission_id"] == done["id"]
    assert prov["run_id"] == "run_p2_1"
    assert prov["marker"] == "S1"
    assert prov["source_url"] == "https://example.com/missions"
    assert prov["citation_provenance"] == "web"
    assert link["locator"]["marker"] == "S1"
    assert link["locator"]["run_id"] == "run_p2_1"

    # reverse lookup resolves claim → evidence → claim
    hits = ledger.claims_for_evidence(link["evidence_id"])
    assert any(h["claim_id"] == cid for h in hits)
    summary = ledger.claim_evidence_summary(cid)
    assert summary["link_count"] == len(links)


def test_relation_mapping_from_claim_support(service, ledger):
    """V4 heuristic verdicts map onto the spec §4 relation taxonomy."""
    data = _run_result(
        citation_report={
            "valid": True,
            "claim_checks": [
                {"claim": "Missions move through draft to done states",
                 "markers": ["S1"], "verdict": "heuristic_supported",
                 "best_marker": "S1", "overlap": 0.8,
                 "snippet_limited": False},
                {"claim": "Evidence is tracked per claim",
                 "markers": ["S1"], "verdict": "heuristic_unsupported",
                 "best_marker": "S1", "overlap": 0.1,
                 "snippet_limited": False},
            ],
            "support_summary": {"supported": 1, "unsupported": 1,
                                "partial": 0, "unverifiable": 0,
                                "total": 2},
        })
    # two marker-bearing sentences → two claims, two links
    p, done = _run_mission(service, ledger, data=data)
    stats = done["result"]["claim_ledger"]
    assert stats["errors"] == []

    relations = {}
    for claim in ledger.list_claims():
        for link in ledger.list_links(claim_id=claim["claim_id"]):
            relations[link["relation"]] = link
    assert "supports" in relations
    assert relations["supports"]["assessment_method"] == "rules"
    assert relations["supports"]["assessment_version"] == \
        "v4.claim_support_heuristic/1"
    # unsupported is NOT contradicts — the lexical check can't establish
    # contradiction, only absence of detected support.
    assert "insufficient" in relations
    assert "contradicts" not in relations


def test_bundle_enrichment_supplies_source_identity(service, ledger):
    """evidence_bundle items re-join citations → honest source_id refs."""
    data = _run_result(
        evidence_bundle={
            "web": [{
                "marker": "S1", "provenance": "web",
                "title": "Mission docs",
                "url": "https://example.com/missions",
                "source_id": "owis-src-42",
                "content_hash": "abc123",
                "publisher": "example.com",
                "source_type": "webpage",
                "snippet_only": False,
                "lineage": {"chunk_id": "c1"},
            }],
            "corpus": [],
        })
    p, done = _run_mission(service, ledger, data=data)
    link = ledger.list_links()[0]
    assert link["evidence_id"] == "src:owis-src-42"
    assert link["provenance"]["source_id"] == "owis-src-42"
    assert link["provenance"]["content_hash"] == "abc123"


def test_no_ledger_keeps_artifact_only_claims(service):
    p, done = _run_mission(service, ledger=None)
    assert done["result"]["claim_ledger"] is None
    for claim in done["result"]["claims"]:
        assert claim["persisted"] is False
        assert claim["claim_id"] is None


def test_personal_domain_ledger_rejects_research_claims(service, tmp_path):
    """A personal-domain ledger must NOT silently absorb research claims."""
    personal = ClaimLedgerService(tmp_path / "v5_personal.sqlite3",
                                  domain="personal")
    try:
        p, done = _run_mission(service, ledger=personal)
        # mission still completes; ledger errors are reported, claims
        # remain honestly unpersisted
        stats = done["result"]["claim_ledger"]
        assert stats["claims_created"] == 0
        assert stats["errors"]
        assert personal.list_claims() == []
        for claim in done["result"]["claims"]:
            assert claim["persisted"] is False
    finally:
        personal.close()


# ------------------------------------------------------------- URN honesty

def test_claim_urns_are_single_segment_and_resolve():
    pytest.importorskip("pydantic")
    from rama_server.v5.contracts import ResourceType, parse_urn
    output = msyn.build_synthesis_output(
        {"id": "rm_x", "question": "q"},
        _run_result(),
        claims=[{"text": "Missions move through states [S1].",
                 "markers": ["S1"], "claim_id": "rc_abc123",
                 "persisted": True}],
    )
    records = msyn.to_contract_records(output)
    assert records
    rtype, rid = parse_urn(records[0]["claim_urn"])
    assert rtype is ResourceType.CLAIM
    assert rid == "rc_abc123"
    assert "/" not in rid


def test_no_fabricated_source_urns_anywhere():
    output = msyn.build_synthesis_output(
        {"id": "rm_x", "question": "q"},
        _run_result(),
        claims=[{"text": "Missions move through states [S1].",
                 "markers": ["S1"], "claim_id": None,
                 "persisted": False}],
    )
    for claim in output["claims"]:
        for link in claim["evidence"]:
            urn = link.get("source_urn")
            assert urn is None or urn.startswith("rama://")
            assert not (urn or "").startswith("rama://source/web_")
    records = msyn.to_contract_records(output)
    for rec in records:
        assert "web_" not in rec["source_urn"]
        # honest ref = the canonical URL itself
        assert rec["source_urn"] == "https://example.com/missions"
        assert rec["ref_kind"] == "url"


def test_source_version_preserved_in_contract_records():
    output = {
        "mission_id": "rm_x", "run_id": "run_1",
        "generated_at": "2026-01-01T00:00:00Z",
        "claims": [{
            "claim_id": "rc_v1", "text": "c [S1]", "markers": ["S1"],
            "persisted": True,
            "evidence": [{
                "marker": "S1",
                "source_urn": "rama://source/snap_9",
                "source_url": "https://example.com/x",
                "source_version": 7,
                "provenance": {"mission_id": "rm_x"},
                "snippet_only": False,
                "locator": {"marker": "S1", "run_id": "run_1"},
            }],
        }],
    }
    rec = msyn.to_contract_records(output)[0]
    assert rec["source_version"] == 7
    assert rec["source_urn"] == "rama://source/snap_9"
    assert rec["ref_kind"] == "urn"
    # version inside provenance block is also preserved
    output["claims"][0]["evidence"][0].pop("source_version")
    output["claims"][0]["evidence"][0]["provenance"]["version"] = 3
    rec2 = msyn.to_contract_records(output)[0]
    assert rec2["source_version"] == 3


def test_genuine_rama_urn_passthrough_only():
    """Only well-formed rama:// URNs survive as source_urn."""
    cits = [
        {"marker": "S1", "url": "https://a.example",
         "source_urn": "rama://source_snapshot/snap_1"},
        {"marker": "S2", "url": "https://b.example",
         "source_urn": "not a urn at all"},
        {"marker": "S3", "url": "https://c.example",
         "source_urn": "rama://claim/a/b"},  # 3 segments — invalid
    ]
    text = "alpha [S1] beta [S2] gamma [S3]"
    links = msyn.claim_evidence_links(
        [{"text": text, "markers": ["S1", "S2", "S3"],
          "claim_id": None, "persisted": False}],
        cits, run_id="r")
    ev = {l["marker"]: l for l in links[0]["evidence"]}
    assert ev["S1"]["source_urn"] == "rama://source_snapshot/snap_1"
    assert ev["S2"]["source_urn"] is None
    assert ev["S3"]["source_urn"] is None


def test_evidence_id_for_prefers_source_identity():
    assert mledger.evidence_id_for(
        {"source_id": "s1", "source_url": "https://x"}) == "src:s1"
    assert mledger.evidence_id_for(
        {"source_urn": "rama://source/s1", "source_url": "https://x"}
    ) == "urn:rama://source/s1"
    assert mledger.evidence_id_for(
        {"source_url": "https://x", "marker": "S2", "provenance": "web"}
    ) == "url:https://x"
    assert mledger.evidence_id_for({"marker": "S3"}) == "web:S3"
    assert mledger.evidence_id_for({}) is None
