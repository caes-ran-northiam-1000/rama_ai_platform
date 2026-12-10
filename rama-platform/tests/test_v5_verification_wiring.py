"""WP-17 wiring tests — AnswerVerifier attached to research mission results.

Covers the ``v5.evidence_verification`` flag gate end to end:

- mission completion produces ``result["verification"]`` with the
  ``AnswerVerifier`` report (uncertainty level, contested / unsupported /
  uncited counts, per-claim assessments) when a verifier is injected;
- ``answer_verifier=None`` (flag off) → honest
  ``{"status": "disabled", "flag": "v5.evidence_verification"}``;
- contested claims in the evidence bundle surface in the block;
- the answer text is never mutated (advisory only);
- ``routers/v4_research._mission_state`` injects ``AnswerVerifier`` only
  when the flag is enabled.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v4.missions import _common as v4_common
from rama_server.v4.research.stages import STAGES
from rama_server.v5.research import (
    ResearchMissionRunner,
    ResearchMissionService,
    ResearchMissionStore,
    synthesis as msyn,
)
from rama_server.v5.verification import AnswerVerifier


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def service(tmp_path):
    store = ResearchMissionStore(tmp_path / "v5_research.sqlite3")
    svc = ResearchMissionService(store)
    yield svc
    store.close()


def principal(user="u1", tenant="t1", admin=False, workspaces=()):
    return v4_common.Principal(
        tenant_id=tenant, user_id=user,
        workspace_ids=tuple(workspaces), is_admin=admin)


def _bundle_item(marker, text, *, url, snippet_only=False):
    return {
        "marker": marker, "provenance": "web",
        "title": f"Source {marker}", "url": url,
        "snippet_only": snippet_only,
        "spans": [{"start": 0, "end": len(text), "text": text,
                   "label": "paragraph"}],
    }


def _run_result(**over):
    stages = [
        {"name": n, "status": "completed", "artifacts": {}}
        for n in STAGES
    ]
    answer = (
        "The trial enrolled 240 patients and reported a 22% reduction "
        "in symptoms [S1]. "
        "The trial enrolled 240 patients but found no significant "
        "reduction in symptoms [S2]. "
        "Coffee prices rose during 2024 because of drought in Brazil [S3]."
    )
    data = {
        "run_id": "run_vw_1",
        "status": "completed",
        "mode": "quick",
        "query": "q",
        "answer": answer,
        "citations": [
            {"marker": "S1", "title": "Trial report",
             "url": "https://example.com/trial", "provenance": "web"},
            {"marker": "S2", "title": "Trial reanalysis",
             "url": "https://example.com/reanalysis", "provenance": "web"},
            {"marker": "S3", "title": "Coffee report",
             "url": "https://example.com/coffee", "provenance": "web"},
        ],
        "evidence_bundle": {
            "web": [
                _bundle_item(
                    "S1",
                    "The trial enrolled 240 patients and reported a 22% "
                    "reduction in symptoms after 8 weeks of treatment.",
                    url="https://example.com/trial"),
                _bundle_item(
                    "S2",
                    "The trial enrolled 240 patients but found no "
                    "significant reduction in symptoms after 8 weeks of "
                    "treatment.",
                    url="https://example.com/reanalysis"),
                _bundle_item(
                    "S3",
                    "Coffee prices rose sharply during 2024 because of "
                    "drought in Brazil.",
                    url="https://example.com/coffee"),
            ],
            "corpus": [],
        },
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


def _run_mission(service, *, verifier="default", data=None):
    p = principal()
    m = service.create(p, question="q")
    if verifier == "default":
        verifier = AnswerVerifier()
    runner = ResearchMissionRunner(
        service, executor=_executor(data), answer_verifier=verifier)
    done = asyncio.run(runner.run(p, m["id"]))
    return p, done


# ------------------------------------------------------- verification block

def test_verification_block_present_when_verifier_injected(service):
    p, done = _run_mission(service)
    assert done["status"] == "evidence_ready"
    block = done["result"]["verification"]
    assert block["status"] == "completed"
    assert block["flag"] == "v5.evidence_verification"
    assert block["method"] == "v5.rule_based_v1"
    assert block["advisory_only"] is True
    # uncertainty summary with level + counts
    u = block["uncertainty"]
    assert u["level"] in {"low", "moderate", "elevated", "high",
                          "not_applicable"}
    for key in ("material_claims", "covered_claims", "claim_coverage",
                "contested_claims", "unsupported_claims", "uncited_claims",
                "invented_citations"):
        assert key in u
    # per-claim assessments present
    assert block["claims"], "expected per-claim assessments"
    for claim in block["claims"]:
        assert "claim_id" in claim and "verdict" in claim
        assert "material" in claim


def test_verification_disabled_when_flag_off(service):
    p, done = _run_mission(service, verifier=None)
    assert done["status"] == "evidence_ready"
    block = done["result"]["verification"]
    assert block == {"status": "disabled",
                     "flag": "v5.evidence_verification"}
    # synthesis output itself is untouched by the disabled path
    assert done["result"]["synthesis"]["answer"]


def test_contested_claims_reflected_in_block(service):
    p, done = _run_mission(service)
    block = done["result"]["verification"]
    u = block["uncertainty"]
    # S1 supports claim C-01 while S2 contradicts it (and vice versa for
    # C-02) → contested claims must surface in the advisory block.
    assert u["contested_claims"] >= 1
    assert block["contested"], "expected contested claim entries"
    contested_ids = {c["claim_id"] for c in block["contested"]}
    assert contested_ids, contested_ids
    entry = block["contested"][0]
    assert entry["claim_id"] in contested_ids
    assert entry["supporting_sources"] and entry["contradicting_sources"]
    # the contested claims carry the contested verdict
    by_id = {c["claim_id"]: c for c in block["claims"]}
    for cid in contested_ids:
        assert by_id[cid]["verdict"] == "contested"


def test_answer_text_never_mutated(service):
    data = _run_result()
    original_answer = data["answer"]
    p, done = _run_mission(service, data=data)
    # answer identical before/after verification
    assert done["result"]["synthesis"]["answer"] == original_answer
    assert done["result"]["verification"]["status"] == "completed"
    # verification is metadata only — no rewritten/corrected text keys
    block = done["result"]["verification"]
    assert "answer" not in block or block.get("answer") == original_answer


def test_verifier_error_degrades_without_failing_mission(service):
    class _Boom:
        def verify(self, answer, evidence):
            raise RuntimeError("verifier exploded")

    p, done = _run_mission(service, verifier=_Boom())
    assert done["status"] == "evidence_ready"
    block = done["result"]["verification"]
    assert block["status"] == "error"
    assert "verifier exploded" in block["error"]


def test_evidence_bundle_projected_for_verifier():
    """Bundle items become cite_id-keyed evidence with span text."""
    ev = msyn.verification_evidence(_run_result())
    assert [e["cite_id"] for e in ev] == ["S1", "S2", "S3"]
    assert "240 patients" in ev[0]["text"]
    assert ev[0]["meta"]["url"] == "https://example.com/trial"
    # missing bundle → empty evidence, no crash
    assert msyn.verification_evidence({}) == []
    assert msyn.verification_evidence(
        {"evidence_bundle": "not-a-dict"}) == []


# ------------------------------------------------------- router flag wiring

def _settings(tmp_path: Path, *, v5: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1",
                                        "localhost"]},
           "v5": v5 or {},
           "sydney": {"sydney_jobs_v1": True}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _build(tmp_path: Path, *, v5: dict):
    settings = _settings(tmp_path, v5=v5)
    app = create_app(settings, frontend_dist=tmp_path / "nodist")
    return settings, app


def _mission_state_runner(app):
    """Force mission-state construction via a harmless GET (404 ok) then
    read the cached runner — mirrors test_v5_p2_research_wire."""
    with TestClient(app) as c:
        u = register(c, "admin")
        r = u.req("GET", "/api/v5/research/missions")
        assert r.status_code == 200, r.text
    return app.state.v5_research_state["runner"]


V5_BASE = {"resource_contracts_v1": True, "research_missions_v1": True}
V5_VERIFICATION_ON = {**V5_BASE, "evidence_verification_v1": True}


def test_router_injects_verifier_when_flag_on(tmp_path):
    _, app = _build(tmp_path, v5=dict(V5_VERIFICATION_ON))
    runner = _mission_state_runner(app)
    assert isinstance(runner.answer_verifier, AnswerVerifier)


def test_router_verifier_none_when_flag_off(tmp_path):
    _, app = _build(tmp_path, v5=dict(V5_BASE))
    runner = _mission_state_runner(app)
    assert runner.answer_verifier is None
