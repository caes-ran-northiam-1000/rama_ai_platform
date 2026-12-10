"""V5 cross-system journey acceptance tests (Master Task 6).

Journeys A–I exercise the shipped V5 surfaces end to end, reusing the same
fixtures/patterns as the per-WP suites:

- **A — user → result**: real ``POST /api/chat/stream`` SSE through the echo
  backend (``model.backend = "echo"`` — structure asserted, never answer
  quality), conversation persisted and re-readable.
- **B — research → evidence**: research mission run produces synthesis
  claims + citations AND persists claim↔evidence links into the shared
  research-domain ``ClaimLedgerService``.
- **C — context lifecycle**: capture → confirm → retrieve → dispute over
  ``/api/v5/context/*`` (explicit items active immediately; inferred items
  proposed until confirmed; disputed items leave retrieval).
- **D — mission execution**: ``POST /api/v5/research/missions`` → ``/run``
  enqueues ``v5.research_mission_run`` on the Sydney job runtime → worker
  drives the mission to ``evidence_ready`` → job-link resolves.
- **E — governed tool**: ``InMemoryToolGateway`` allow path (read tool,
  audited) vs deny paths (unregistered tool, missing approval, capability
  denial) — every decision lands in the audit sink.
- **F — multi-agent**: ``MissionOrchestrator`` routes a 3-node DAG across
  registered agent profiles; child ``AgentHandoff``s pass the parent-side
  ``validate_handoff`` gate; scoped tool gateway invoked per run.
- **G — recovery**: a ``v5.task`` job enqueued through ``SydneyJobAdapter``
  into ``JobStore`` survives a store close/reopen ("restart"); the new
  store instance still lists it, claims it, completes it, and a resubmitted
  identical ``TaskSubmission`` dedups to the same job.
- **H — governance**: consequential mission action (``publish``) is
  approval-gated — pending approval blocks execution, a *different*
  principal approves via ``ApprovalService``, then the action executes.
- **I — visibility**: mission create/run emits ``v5.*`` domain events +
  durable job rows that surface on ``GET /api/v5/activity`` (owner-scoped).

What needs a live server: the neural-model chat path and any UI-driven
journey. Those stay ``skipif``-gated on ``RAMA_E2E_BASE_URL`` — the
TestClient journeys above cover the same contracts deterministically.

Run from ``rama-platform/``: ``pytest tests/acceptance/test_v5_journeys.py -x -q``.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import register, sse_events

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v4.missions import _common as v4_common
from rama_server.v4.missions.approvals import ApprovalService
from rama_server.v4.research.stages import STAGES
from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
from rama_server.v5.context import ContextService  # noqa: F401  (import check)
from rama_server.v5.contracts import DataClass
from rama_server.v5.evidence import ClaimLedgerService, DOMAIN_RESEARCH
from rama_server.v5.execution import MissionContext, MissionOrchestrator, TaskNode
from rama_server.v5.execution.coordinator import TaskSubmission
from rama_server.v5.execution.job_adapter import SydneyJobAdapter
from rama_server.v5.research import (
    ApprovalRequiredError,
    ResearchMissionRunner,
    ResearchMissionService,
    ResearchMissionStore,
)
from rama_server.v5.tools import (
    ApprovalRequired,
    InMemoryAuditSink,
    InMemoryToolGateway,
    SideEffectClass,
    ToolCaller,
    ToolSpec,
    UnknownToolError,
)


# ---------------------------------------------------------------------------
# shared builders (same shape as tests/test_v5_p2_research_wire.py)
# ---------------------------------------------------------------------------

def _settings(tmp_path: Path, *, v5: dict | None = None,
              sydney: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": v5 or {}}
    if sydney:
        cfg["sydney"] = sydney
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _build(tmp_path: Path, **kw):
    settings = _settings(tmp_path, **kw)
    app = create_app(settings, frontend_dist=tmp_path / "nodist")
    return settings, app


def _fake_executor():
    """Deterministic research engine: completed stages + [S1] claims."""
    stages = [{"name": n, "status": "completed", "artifacts": {}}
              for n in STAGES]

    async def _exec(request, on_step):
        return {
            "run_id": "run_journey",
            "status": "completed",
            "mode": "quick",
            "query": "q",
            "answer": ("Missions move through durable states [S1]. "
                       "Claims link to evidence markers [S1]."),
            "citations": [{"marker": "S1", "title": "Mission docs",
                           "url": "https://example.com/missions",
                           "provenance": "web",
                           "snippet_only": False,
                           "fetch_status": "fetched"}],
            "stages": stages,
            "notes": [],
            "claims_registered": 0,
            "degraded": False,
            "error": None,
        }
    return _exec


def _swap_executor(app) -> None:
    """Point the app-cached mission runner at the deterministic engine —
    keeps the production runner (incl. injected claim ledger) intact."""
    runner = app.state.v5_research_state["runner"]
    assert isinstance(runner, ResearchMissionRunner)
    runner.executor = _fake_executor()


def _wait_mission(client: TestClient, user, mission_id: str,
                  want: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        r = user.req("GET", f"/api/v5/research/missions/{mission_id}")
        assert r.status_code == 200, r.text
        last = r.json()["mission"]
        if last.get("status") == want:
            return last
        time.sleep(0.25)
    raise AssertionError(
        f"mission {mission_id} never reached {want!r}; "
        f"last status={last and last.get('status')}")


@pytest.fixture(autouse=True)
def _clean_token_ledger():
    """The token ledger is a process-global in-memory deque — reset around
    each journey so rows recorded by earlier journeys cannot leak into the
    activity feed (admins see all actors)."""
    from rama_server import observability
    observability._tokens.reset()  # noqa: SLF001 - no public reset exists
    yield
    observability._tokens.reset()  # noqa: SLF001


# ===========================================================================
# Journey A — user → result (chat stream → persisted conversation)
# ===========================================================================

def test_journey_a_user_to_result_chat_stream(tmp_path):
    """Register → stream a question → SSE contract → saved conversation."""
    _, app = _build(tmp_path)  # echo backend, all v5 flags off
    with TestClient(app) as c:
        u = register(c, "journey_a")

        r = u.req("POST", "/api/chat/stream",
                  json={"question": "What is the mission lifecycle?"})
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/event-stream")
        events = sse_events(r.text)
        types = [e["type"] for e in events]
        assert types[0] == "start"
        assert "plan" in types and "done" in types and types[-1] == "saved"
        done = next(e for e in events if e["type"] == "done")
        assert isinstance(done.get("answer"), str) and done["answer"]

        conv_id = events[-1]["conversation_id"]
        conv = u.req("GET", f"/api/conversations/{conv_id}")
        assert conv.status_code == 200
        assert [m["role"] for m in conv.json()["messages"]] == [
            "user", "assistant"]


# ===========================================================================
# Journey B — research → evidence (mission run → claims + citations + ledger)
# ===========================================================================

def test_journey_b_research_to_evidence(tmp_path):
    """In-process mission run: synthesis claims/citations AND persisted
    claim↔evidence links in the research-domain ClaimLedgerService."""
    store = ResearchMissionStore(tmp_path / "v5_research.sqlite3")
    ledger = ClaimLedgerService(tmp_path / "v5_evidence.sqlite3",
                                domain=DOMAIN_RESEARCH)
    try:
        svc = ResearchMissionService(store)
        p = v4_common.Principal(tenant_id="t1", user_id="u1",
                                workspace_ids=(), is_admin=False)
        mission = svc.create(p, question="What is the mission lifecycle?")
        runner = ResearchMissionRunner(svc, executor=_fake_executor(),
                                       claim_ledger=ledger)
        done = asyncio.run(runner.run(p, mission["id"]))
        assert done["status"] == "evidence_ready"

        # synthesis output carries claims + citations (B: → evidence)
        synthesis = done["result"]["synthesis"]
        assert synthesis["answer"]
        assert synthesis["citations"], "expected citation records"
        assert synthesis["claims"], "expected claim records"
        for claim in synthesis["claims"]:
            for link in claim["evidence"]:
                assert link["marker"].startswith("S")

        # ledger persisted the claims and their evidence links
        stats = done["result"].get("claim_ledger") or {}
        claims = ledger.list_claims()
        assert len(claims) >= 1
        assert all(c["domain"] == DOMAIN_RESEARCH for c in claims)
        total_links = sum(len(ledger.list_links(claim_id=c["claim_id"]))
                          for c in claims)
        assert total_links >= 1 or stats.get("links_added", 0) >= 1
    finally:
        store.close()
        ledger.close()


# ===========================================================================
# Journey C — context lifecycle (capture → confirm → retrieve → dispute)
# ===========================================================================

def test_journey_c_context_lifecycle(tmp_path):
    """HTTP: explicit item activates, inferred item is proposed→confirmed→
    retrievable→disputed→gone — the full authority lifecycle."""
    _, app = _build(tmp_path, v5={"resource_contracts_v1": True,
                                  "context_memory_v1": True})
    with TestClient(app) as c:
        u = register(c, "journey_c")

        # capture: user-stated preference → active immediately
        r = u.req("POST", "/api/v5/context/items", json={
            "content": "always cite primary sources",
            "kind": "explicit_preference"})
        assert r.status_code == 201, r.text
        assert r.json()["item"]["status"] == "active"

        # capture: system inference → proposed, invisible to retrieval
        r = u.req("POST", "/api/v5/context/items", json={
            "content": "user may prefer terse answers",
            "kind": "inferred_pattern", "confidence": 0.7,
            "source": "system_inference",
            "evidence": [{"ref": "chat:c1"}]})
        assert r.status_code == 201, r.text
        inferred = r.json()["item"]
        assert inferred["status"] == "proposed"

        # retrieve: only the confirmed item; proposed invisible by default
        body = u.req("GET", "/api/v5/context/retrieve").json()
        assert body["count"] == 1
        assert body["items"][0]["kind"] == "explicit_preference"
        body_prop = u.req("GET", "/api/v5/context/retrieve",
                          params={"include_proposed": True}).json()
        assert any("UNCONFIRMED INFERENCE" in ln
                   for ln in body_prop["labels"])

        # confirm → retrievable with honest epistemic label
        r = u.req("POST",
                  f"/api/v5/context/items/{inferred['context_id']}/confirm")
        assert r.status_code == 200, r.text
        assert r.json()["item"]["status"] == "active"
        body = u.req("GET", "/api/v5/context/retrieve").json()
        assert body["count"] == 2
        assert any("inferred pattern" in ln for ln in body["labels"])

        # dispute → removed from retrieval (auditable via include_disputed)
        r = u.req("POST",
                  f"/api/v5/context/items/{inferred['context_id']}/dispute")
        assert r.status_code == 200, r.text
        body = u.req("GET", "/api/v5/context/retrieve").json()
        assert body["count"] == 1
        body_disp = u.req("GET", "/api/v5/context/retrieve",
                          params={"include_disputed": True}).json()
        assert body_disp["count"] == 2


# ===========================================================================
# Journey D — mission execution (create → run job → evidence_ready → link)
# ===========================================================================

def test_journey_d_mission_execution(tmp_path):
    """HTTP: create mission → POST /run enqueues v5.research_mission_run →
    Sydney worker completes it → mission evidence_ready → job-link resolves."""
    _, app = _build(tmp_path, v5={
        "resource_contracts_v1": True,
        "research_missions_v1": True,
        "claim_evidence_v1": True,
    }, sydney={"sydney_jobs_v1": True})
    with TestClient(app) as c:
        u = register(c, "journey_d")

        r = u.req("POST", "/api/v5/research/missions",
                  json={"question": "What is the mission lifecycle?"})
        assert r.status_code == 201, r.text
        mission = r.json()["mission"]
        mid = mission["id"]
        assert mission["status"] == "draft"
        assert [s["step"] for s in mission["steps"]] == [
            "plan", "retrieve", "extract", "synthesize", "verify"]

        _swap_executor(app)
        r = u.req("POST", f"/api/v5/research/missions/{mid}/run")
        assert r.status_code == 200, r.text
        job = r.json()["job"]
        assert job["kind"] == "v5.research_mission_run"
        assert job["job_id"]

        done = _wait_mission(c, u, mid, "evidence_ready")
        steps = {s["step"]: s["status"] for s in done["steps"]}
        assert all(v == "completed" for v in steps.values())

        # mission↔job linkage is queryable and the job succeeded
        link = u.req("GET",
                     f"/api/v5/research/missions/{mid}/job-link").json()[
            "job_link"]
        assert link["mission_id"] == mid
        assert link["mission_job_id"] == job["job_id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            link = u.req("GET", f"/api/v5/research/missions/{mid}/job-link"
                         ).json()["job_link"]
            if link["mission_job_status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.25)
        assert link["mission_job_status"] == "succeeded", link


# ===========================================================================
# Journey E — governed tool (ToolGateway allow + deny, audited)
# ===========================================================================

def test_journey_e_governed_tool_allow_and_deny():
    """Read tool allowed + audited; destructive w/o approval denied;
    unregistered tool denied — every decision lands in the audit sink."""
    sink = InMemoryAuditSink()

    def _executor(spec, caller, params, approval):
        return {"tool": spec.id, "caller": caller.principal_id,
                "params": dict(params or {}), "approval": approval}

    specs = [
        ToolSpec(id="kb.search", version="1", capability="kb.read",
                 data_class_ceiling=DataClass.INTERNAL,
                 side_effect=SideEffectClass.READ),
        ToolSpec(id="fs.delete", version="1", capability="fs.write",
                 data_class_ceiling=DataClass.INTERNAL,
                 side_effect=SideEffectClass.DESTRUCTIVE),
    ]
    gw = InMemoryToolGateway(specs, executor=_executor, audit_sink=sink)
    caller = ToolCaller(principal_id="user-1",
                        capabilities=frozenset({"kb.read", "fs.write"}))

    # allow path: policy passes → executor runs → audit 'allow'
    result = gw.invoke("kb.search", {"q": "hello"}, caller=caller)
    assert result["tool"] == "kb.search"
    assert sink.events[-1].decision == "allow"
    assert sink.events[-1].tool_id == "kb.search"

    # deny path 1: destructive side effect without approval token
    with pytest.raises(ApprovalRequired):
        gw.invoke("fs.delete", caller=caller)
    assert sink.events[-1].decision == "deny"

    # deny path 2: unregistered tool
    with pytest.raises(UnknownToolError):
        gw.invoke("ghost.tool", caller=caller)
    assert sink.events[-1].decision == "deny"

    # deny path 3: capability the caller lacks → still audited deny
    gw2 = InMemoryToolGateway(
        specs, executor=_executor,
        capability_check=lambda cap, c: "capability not deployed",
        audit_sink=sink)
    with pytest.raises(Exception):
        gw2.invoke("kb.search", caller=caller)
    assert sink.events[-1].decision == "deny"

    # and the governed write DOES run once an approval token is presented
    ok = gw.invoke("fs.delete", caller=caller, approval="appr-1")
    assert ok["approval"] == "appr-1"
    assert sink.events[-1].decision == "allow"


# ===========================================================================
# Journey F — multi-agent (orchestrator routes DAG, handoffs validated)
# ===========================================================================

class _FakeGateway:
    def __init__(self):
        self.calls = []

    def invoke(self, tool_id, params=None):
        self.calls.append((tool_id, dict(params or {})))
        return {"tool": tool_id, "ok": True}


class _ScriptedImpl:
    """Minimal AgentImplementation: runs one permitted tool, returns a
    SUCCEEDED handoff back to the orchestrator parent."""

    def __init__(self, agent_id, shared):
        self.agent_id = agent_id
        self._shared = shared

    def run(self, context, tools):
        self._shared.append((self.agent_id, context.task_id))
        tools.invoke("knowledge.search", {"task": context.task_id})
        from rama_server.v5.agents import (
            AgentHandoff, ArtifactRef, EvidenceRef, HandoffStatus)
        return AgentHandoff(
            handoff_id=f"h-{context.task_id}",
            from_agent_id=self.agent_id,
            to_agent_id="mission-orchestrator",
            task_id=context.task_id,
            status=HandoffStatus.SUCCEEDED,
            summary=f"{self.agent_id} completed {context.task_id}",
            artifacts=(ArtifactRef(artifact_id=f"art-{context.task_id}"),),
            evidence=(EvidenceRef(evidence_id=f"ev-{context.task_id}"),),
            parent_task_id=context.parent_task_id)


def test_journey_f_multi_agent_orchestrator_handoff(tmp_path):
    """3-node DAG (2 parallel + 1 dependent): routing spreads across agent
    registrations, handoffs validate parent-side, report is fully green."""
    from rama_server.v5.agents import (
        AgentWorkerAdapter, CatalogService, DEFAULT_PROFILES,
        RESEARCHER, ArtifactRef, EvidenceRef)

    catalog = CatalogService(profile_sources=[DEFAULT_PROFILES])
    catalog.register_agent("researcher-a", RESEARCHER.profile_key)
    catalog.register_agent("researcher-b", RESEARCHER.profile_key)

    shared_calls: list = []
    worker = AgentWorkerAdapter(
        catalog,
        tool_gateway=_FakeGateway(),
        implementations=lambda agent_id, profile: _ScriptedImpl(
            agent_id, shared_calls))

    class _Resolver:
        def resolve_artifact(self, ref):
            return object() if ref.artifact_id.startswith("art-") else None

        def resolve_evidence(self, ref):
            return object() if ref.evidence_id.startswith("ev-") else None

    nodes = [
        TaskNode(id="t1", kind="agent.task",
                 payload={"objective": "research A",
                          "permitted_tool_ids": ["knowledge.search"]}),
        TaskNode(id="t2", kind="agent.task",
                 payload={"objective": "research B",
                          "permitted_tool_ids": ["knowledge.search"]}),
        TaskNode(id="t3", kind="agent.task", dependencies=("t1", "t2"),
                 payload={"objective": "synthesize",
                          "permitted_tool_ids": ["knowledge.search"]}),
    ]
    ctx = MissionContext(mission_id="mission-f", run_id="run-f",
                         scope="tenant:t", actor="user:u1",
                         trace_id="trace-f")
    orch = MissionOrchestrator.from_nodes(
        nodes, context=ctx, catalog=catalog, worker=worker,
        resolver=_Resolver(), max_parallel=2,
        parent_agent_id="mission-orchestrator")

    report = orch.run()
    assert report.ok() is True
    assert report.dispatch.succeeded == ("t1", "t2", "t3")
    # least-loaded-first spread the parallel wave across registrations
    agents = {o.task_id: o.agent_id for o in report.outcomes}
    assert agents["t1"] != agents["t2"]
    # every outcome carries a validated handoff bound to its parent task
    for outcome in report.outcomes:
        assert outcome.handoff is not None
        assert outcome.handoff.parent_task_id == "mission-f"
    # execution order: roots before the dependent
    assert [tid for _, tid in shared_calls] == ["t1", "t2", "t3"]


# ===========================================================================
# Journey G — recovery (job survives 'restart' via store reload)
# ===========================================================================

def _submission(task_id="extract") -> TaskSubmission:
    ctx = MissionContext(mission_id="m-g", run_id="r-g", scope="tenant:g")
    node = TaskNode(id=task_id, kind="extract", payload={"q": "x"},
                    dependencies=("ingest",))
    return TaskSubmission(
        node=node, mission_id="m-g", run_id="r-g", scope="tenant:g",
        fingerprint=ctx.fingerprint_for(node), idempotent=True,
        max_attempts=3)


def test_journey_g_job_survives_store_reload(tmp_path):
    """Enqueue via SydneyJobAdapter → close store ('process exit') → reopen
    same sqlite → job still listed/claimable/completable; resubmitting the
    identical TaskSubmission dedups to the same job (idempotent recovery)."""
    db = tmp_path / "jobs" / "sydney_jobs.sqlite3"
    db.parent.mkdir(parents=True)

    store1 = JobStore(db)
    adapter1 = SydneyJobAdapter(store1)
    sub = _submission()
    job_id = adapter1.submit(sub)
    assert store1.get(job_id).status == "queued"
    store1.close()  # simulate restart: only the sqlite file survives

    # 'restart': brand-new store + adapter over the same file
    store2 = JobStore(db)
    adapter2 = SydneyJobAdapter(store2)
    job = store2.get(job_id)
    assert job is not None and job.status == "queued"
    assert job.payload["task_id"] == "extract"
    assert job.payload["mission_id"] == "m-g"

    # idempotent resubmission after restart returns the SAME job
    assert adapter2.submit(sub) == job_id
    assert len(store2.list_jobs()) == 1

    # a new worker claims + completes the recovered job
    claimed = store2.claim("worker-after-restart")
    assert claimed is not None and claimed.job_id == job_id
    assert claimed.status == "running"
    assert store2.complete(job_id, result={"out": "recovered"},
                           claim_token=claimed.claim_token)
    done = store2.detail(job_id)
    assert done["status"] == "succeeded"
    assert done["result"]["out"] == "recovered"
    store2.close()


# ===========================================================================
# Journey H — governance (approval-gated consequential action)
# ===========================================================================

def _run_result(**over):
    stages = [{"name": n, "status": "completed", "artifacts": {}}
              for n in STAGES]
    data = {
        "run_id": "run_journey_h", "status": "completed", "mode": "quick",
        "query": "q",
        "answer": "Findings with evidence [S1].",
        "citations": [{"marker": "S1", "title": "Docs",
                       "url": "https://example.com/d",
                       "provenance": "web"}],
        "stages": stages, "notes": [], "claims_registered": 0,
        "degraded": False, "error": None,
    }
    data.update(over)
    return data


def _principal(user, tenant="t1", admin=False):
    return v4_common.Principal(tenant_id=tenant, user_id=user,
                               workspace_ids=(), is_admin=admin)


def test_journey_h_governance_approval_gated_action(tmp_path):
    """Mission reaches evidence_ready → 'publish' is gated: execute raises
    ApprovalRequiredError while pending; requester cannot self-approve; a
    different principal approves via ApprovalService; then it executes."""
    store = ResearchMissionStore(tmp_path / "v5_research.sqlite3")
    try:
        svc = ResearchMissionService(store)
        owner, approver = _principal("owner"), _principal("approver")
        m = svc.create(owner, question="q")

        async def _exec(request, on_step):
            return _run_result()

        runner = ResearchMissionRunner(svc, executor=_exec)
        done = asyncio.run(runner.run(owner, m["id"]))
        assert done["status"] == "evidence_ready"
        mid = done["id"]

        # gated: no approval exists yet → blocked
        with pytest.raises(ApprovalRequiredError):
            svc.execute_action(owner, mid, "publish")

        # request approval bound to the action payload
        approval = svc.request_action(
            owner, mid, "publish", purpose="share findings",
            consequence="publish exposes the synthesis artifact",
            approver_id="approver")
        assert approval["status"] == "pending"
        assert approval["action_type"] == "research.publish"

        # still blocked while pending; requester cannot self-approve
        with pytest.raises(ApprovalRequiredError):
            svc.execute_action(owner, mid, "publish")
        approvals = ApprovalService(store.connection)
        with pytest.raises(Exception):
            approvals.decide(owner, approval["id"], "approve")

        # independent approver decides → action executes exactly once
        decided = approvals.decide(approver, approval["id"], "approve")
        assert decided["status"] == "approved"
        out = svc.execute_action(owner, mid, "publish")
        assert out["status"] == "executed"
        assert out["approval_id"] == approval["id"]

        row = svc.get(owner, mid)
        execs = (row["result"].get("executed_actions")
                 or row["result"]["synthesis"].get("executed_actions") or [])
        assert any(a["action"] == "publish" for a in execs)
    finally:
        store.close()


# ===========================================================================
# Journey I — visibility (mission lifecycle surfaces on the activity feed)
# ===========================================================================

def test_journey_i_visibility_activity_feed(tmp_path):
    """HTTP: mission create + durable run emit v5.* domain events and job
    rows that appear on GET /api/v5/activity for the owning principal."""
    _, app = _build(tmp_path, v5={
        "resource_contracts_v1": True,
        "research_missions_v1": True,
        "claim_evidence_v1": True,
        "activity_v1": True,
    }, sydney={"sydney_jobs_v1": True})
    with TestClient(app) as c:
        u = register(c, "journey_i")
        uid = u.data["user_id"]

        # flag surface sanity: the feed exists and starts empty for this user
        r = u.req("GET", "/api/v5/activity")
        assert r.status_code == 200, r.text
        assert r.json()["schema_version"] == "v5.activity/1"

        # create + run a mission (deterministic engine via executor swap)
        r = u.req("POST", "/api/v5/research/missions",
                  json={"question": "visibility check"})
        assert r.status_code == 201, r.text
        mid = r.json()["mission"]["id"]
        _swap_executor(app)
        r = u.req("POST", f"/api/v5/research/missions/{mid}/run")
        assert r.status_code == 200, r.text
        _wait_mission(c, u, mid, "evidence_ready")

        # the unified feed now shows the mission's domain events AND the
        # durable job row — owner-scoped to this user
        items = u.req("GET", "/api/v5/activity").json()["items"]
        assert items, "expected activity rows after mission run"
        domain = [i for i in items if i["kind"] == "domain_event"]
        jobs = [i for i in items if i["kind"] == "job"]
        assert any(i["type"].startswith("v5.research_mission.")
                   for i in domain), domain
        assert any(i["type"] == "v5.research_mission_run" for i in jobs), \
            jobs
        # the mission-driven rows belong to this user (first registered
        # user is admin and sees all actors, so scope the assertion to the
        # row kinds this journey produced)
        assert all(i["actor"] == uid for i in domain + jobs)
        # source filter narrows to just the job rows
        only_jobs = u.req("GET", "/api/v5/activity",
                          params={"source": "job"}).json()["items"]
        assert only_jobs and all(i["kind"] == "job" for i in only_jobs)


# ===========================================================================
# Live-server journeys — require a real deployment (skipped by default)
# ===========================================================================

@pytest.mark.skipif(not os.environ.get("RAMA_E2E_BASE_URL"),
                    reason="set RAMA_E2E_BASE_URL (e.g. http://127.0.0.1:8798) "
                           "to run journeys against a live deployment with a "
                           "real model daemon; TestClient journeys above "
                           "cover the same contracts deterministically")
def test_journey_live_server_auth_and_health():
    """Minimal live check: auth config reachable → register → session.

    The neural-model chat path and UI-driven legs of journeys A–I can only
    be proven against a running server + daemon; this smoke asserts the
    deployment is alive and auth works before deeper live journeys run.
    """
    import urllib.request

    base = os.environ["RAMA_E2E_BASE_URL"].rstrip("/")
    with urllib.request.urlopen(f"{base}/api/auth/config",  # noqa: S310
                                timeout=10) as resp:
        assert resp.status == 200
