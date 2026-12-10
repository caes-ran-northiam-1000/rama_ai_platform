"""WP-18 tests — V5 research missions (plan→retrieve→extract→synthesize→
verify), evidence-grounded synthesis output, and approval-gated actions.

Reuse evidence exercised here:
- ``v4.research.pipeline.ResearchRequest`` request normalization;
- ``v4.research.stages.STAGES`` stage→step mapping;
- ``v4.missions._common`` Principal / emit_event / v4_domain_events;
- ``v4.missions.approvals.ApprovalService`` (v4_approvals) for the
  publish/export gate — never bypassed.
"""
from __future__ import annotations

import asyncio

import pytest

from rama_server.v5.research import (
    ApprovalRequiredError,
    MissionNotFoundError,
    ResearchMissionRunner,
    ResearchMissionService,
    ResearchMissionStore,
    STEP_NAMES,
    V4PipelineExecutor,
    synthesis as msyn,
)
from rama_server.v4.missions import _common as v4_common
from rama_server.v4.missions.approvals import ApprovalService
from rama_server.v4.research.stages import STAGES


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


def _run_result(**over):
    stages = [
        {"name": n, "status": "completed", "artifacts": {}}
        for n in STAGES
    ]
    data = {
        "run_id": "run_test1",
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


def _executor(data=None, *, fail=False):
    async def _exec(request, on_step):
        if fail:
            raise RuntimeError("engine exploded")
        return dict(data if data is not None else _run_result())
    return _exec


# ---------------------------------------------------------------- lifecycle

def test_mission_lifecycle_draft_to_evidence_ready(service):
    p = principal()
    m = service.create(p, question="What is the mission lifecycle?")
    assert m["status"] == "draft"
    assert [s["step"] for s in m["steps"]] == list(STEP_NAMES)
    assert all(s["status"] == "pending" for s in m["steps"])

    runner = ResearchMissionRunner(service, executor=_executor())
    done = asyncio.run(runner.run(p, m["id"]))
    assert done["status"] == "evidence_ready"
    steps = {s["step"]: s["status"] for s in done["steps"]}
    assert steps == {s: "completed" for s in STEP_NAMES}
    assert done["run_id"] == "run_test1"
    assert done["request"]["query"] == "What is the mission lifecycle?"

    # plan artifact persisted
    assert done["plan"]["mode"] == "quick"


def test_step_statuses_derived_from_v4_stages(service):
    stages = [{"name": n, "status": "completed", "artifacts": {}}
              for n in STAGES]
    for rec in stages:
        if rec["name"] in {"synthesis", "presentation", "validation",
                           "persistence"}:
            rec["status"] = "failed"
    p = principal()
    m = service.create(p, question="q")
    runner = ResearchMissionRunner(
        service, executor=_executor(_run_result(
            stages=stages, status="failed", error="boom")))
    done = asyncio.run(runner.run(p, m["id"]))
    assert done["status"] == "failed"
    steps = {s["step"]: s["status"] for s in done["steps"]}
    assert steps["retrieve"] == "completed"
    assert steps["extract"] == "completed"
    assert steps["synthesize"] == "failed"
    assert steps["verify"] == "failed"


def test_executor_exception_marks_mission_failed(service):
    p = principal()
    m = service.create(p, question="q")
    runner = ResearchMissionRunner(service, executor=_executor(fail=True))
    with pytest.raises(RuntimeError):
        asyncio.run(runner.run(p, m["id"]))
    row = service.get(p, m["id"])
    assert row["status"] == "failed"
    assert "engine exploded" in (row["error"] or "")


def test_cannot_rerun_terminal_or_running_mission(service):
    p = principal()
    m = service.create(p, question="q")
    service.store.transition(m["id"], "planned")
    service.store.transition(m["id"], "running")
    runner = ResearchMissionRunner(service, executor=_executor())
    with pytest.raises(ValueError):
        asyncio.run(runner.run(p, m["id"]))


def test_visibility_scoping(service):
    owner = principal("owner")
    other = principal("other")
    m = service.create(owner, question="secret research")
    with pytest.raises(MissionNotFoundError):
        service.get(other, m["id"])
    # workspace-shared mission visible to workspace member
    m2 = service.create(owner, question="shared", workspace_id="ws1")
    member = principal("member", workspaces=("ws1",))
    assert service.get(member, m2["id"])["id"] == m2["id"]


# ------------------------------------------------------- synthesis output

def test_synthesis_output_claim_evidence_links(service):
    p = principal()
    m = service.create(
        p, question="q",
        evidence_requirements={"mode": "deep", "min_sources": 2})
    runner = ResearchMissionRunner(service, executor=_executor())
    done = asyncio.run(runner.run(p, m["id"]))
    output = done["result"]["synthesis"]
    assert output["schema_version"].startswith("v5.research.synthesis")
    assert output["answer"]
    assert output["citations"]
    # claims derived from [Sn]-bearing sentences carry resolved links
    assert output["claims"], "expected claim records"
    for claim in output["claims"]:
        for link in claim["evidence"]:
            assert link["marker"].startswith("S")
            assert link["source_url"] == "https://example.com/missions"
            # honest refs only: no fabricated rama://source/web_<digest>
            assert link["source_urn"] is None


def test_contract_records_match_evidence_record_shape():
    output = msyn.build_synthesis_output(
        {"id": "rm_x", "question": "q"},
        _run_result(),
        claims=[{"text": "Missions move through states [S1].",
                 "markers": ["S1"], "claim_id": None, "persisted": False}],
    )
    records = msyn.to_contract_records(output)
    assert records, "expected evidence records"
    rec = records[0]
    for field in ("id", "claim_urn", "source_urn", "locator", "status"):
        assert field in rec
    assert rec["claim_urn"].startswith("rama://claim/")
    # honest source ref: the canonical URL, not a fabricated rama URN
    assert rec["source_urn"] == "https://example.com/missions"
    assert rec["ref_kind"] == "url"
    # validate against the landed v5 contract when pydantic is available
    pytest.importorskip("pydantic")
    from rama_server.v5.contracts import EvidenceRecord, parse_urn
    from rama_server.v5.contracts import ResourceType
    rtype, rid = parse_urn(rec["claim_urn"])
    assert rtype is ResourceType.CLAIM
    assert "/" not in rid  # single-segment id per URN contract
    model = EvidenceRecord.model_validate(rec)
    assert model.claim_urn == rec["claim_urn"]
    assert model.source_urn == rec["source_urn"]


# ------------------------------------------------------- approval gate

def _evidence_ready(service, p):
    m = service.create(p, question="q")
    runner = ResearchMissionRunner(service, executor=_executor())
    return asyncio.run(runner.run(p, m["id"]))


def test_publish_requires_approval(service):
    p = principal()
    done = _evidence_ready(service, p)
    mid = done["id"]
    with pytest.raises(ApprovalRequiredError) as ei:
        service.execute_action(p, mid, "publish")
    assert ei.value.action == "publish"
    # a pending approval was auto-discoverable? (none created yet → None ok)


def test_publish_blocked_until_approved_then_executes(service):
    owner = principal("owner")
    approver = principal("approver")
    done = _evidence_ready(service, owner)
    mid = done["id"]

    # request approval bound to the exact action payload
    approval = service.request_action(
        owner, mid, "publish", purpose="share findings",
        consequence="publish exposes the synthesis artifact",
        approver_id="approver")
    assert approval["status"] == "pending"
    assert approval["action_type"] == "research.publish"
    assert approval["mission_id"] == mid

    # still blocked while pending
    with pytest.raises(ApprovalRequiredError):
        service.execute_action(owner, mid, "publish")

    # requester cannot self-approve; a different tenant member decides
    approvals = ApprovalService(service.store.connection)
    with pytest.raises(Exception):
        approvals.decide(owner, approval["id"], "approve")
    decided = approvals.decide(approver, approval["id"], "approve")
    assert decided["status"] == "approved"

    out = service.execute_action(owner, mid, "publish")
    assert out["status"] == "executed"
    assert out["approval_id"] == approval["id"]
    # action recorded on the mission result
    row = service.get(owner, mid)
    actions = row["result"]["synthesis"].get("executed_actions") \
        or row["result"].get("executed_actions")
    # executed_actions were merged into result dict
    execs = (row["result"].get("executed_actions")
             or row["result"]["synthesis"].get("executed_actions") or [])
    assert any(a["action"] == "publish" for a in execs)


def test_payload_change_invalidates_approval(service):
    owner = principal("owner")
    approver = principal("approver")
    done = _evidence_ready(service, owner)
    mid = done["id"]
    approval = service.request_action(owner, mid, "export",
                                      payload={"format": "pdf"},
                                      approver_id="approver")
    approvals = ApprovalService(service.store.connection)
    approvals.decide(approver, approval["id"], "approve")
    # same payload → allowed
    out = service.execute_action(owner, mid, "export",
                                 payload={"format": "pdf"})
    assert out["status"] == "executed"
    # different payload → hash mismatch → still gated
    with pytest.raises(ApprovalRequiredError):
        service.execute_action(owner, mid, "export",
                               payload={"format": "docx"})


def test_unknown_action_rejected(service):
    p = principal()
    m = service.create(p, question="q")
    with pytest.raises(ValueError):
        service.request_action(p, m["id"], "delete_everything")
    with pytest.raises(ValueError):
        service.execute_action(p, m["id"], "teleport")


def test_events_emitted_to_v4_domain_events(service):
    p = principal()
    m = service.create(p, question="q")
    runner = ResearchMissionRunner(service, executor=_executor())
    asyncio.run(runner.run(p, m["id"]))
    rows = service.store.connection.execute(
        "SELECT event_type FROM v4_domain_events WHERE object_id = ?",
        (m["id"],)).fetchall()
    types = {r["event_type"] for r in rows}
    assert "v5.research_mission.created" in types
    assert "v5.research_mission.planned" in types
    assert "v5.research_mission.synthesis_ready" in types
    assert "v5.research_step.completed" in types


def test_v4_pipeline_executor_maps_stage_groups():
    """V4PipelineExecutor derives step statuses from v4 stage records."""

    class _Result:
        def to_dict(self):
            return _run_result()

    class _Pipe:
        def run(self, request):
            return _Result()

    ex = V4PipelineExecutor(_Pipe())
    out = asyncio.run(ex(_req(), lambda s, st: None))
    assert out["step_status"] == {
        "retrieve": "completed", "extract": "completed",
        "synthesize": "completed", "verify": "completed"}
    assert out["_claims"], "expected fallback claim extraction"


def _req():
    from rama_server.v4.research.pipeline import ResearchRequest
    return ResearchRequest(query="q", mode="quick")
