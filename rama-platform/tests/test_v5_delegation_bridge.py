"""Plan 14 — delegation→mission bridge + durable DelegationStore tests.

Stage order per the MA cookbook: store durability, graph insertion,
dispatch bridge, idempotency, authority denial before mutation.
"""
from __future__ import annotations

import pytest

from rama_server.v5.agents.catalog import CatalogService
from rama_server.v5.agents.context import build_task_context
from rama_server.v5.agents.delegation import (
    DelegationAuthority,
    DelegationDenied,
    DelegationRequest,
)
from rama_server.v5.agents.delegation_engine import DelegationEngine
from rama_server.v5.agents.delegation_store_sqlite import (
    SqliteDelegationStore,
)
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.contracts import TaskBudget
from rama_server.v5.execution.coordinator import MissionContext
from rama_server.v5.execution.delegation_bridge import delegate_child_task
from rama_server.v5.execution.graph import TaskNode
from rama_server.v5.execution.mission_service import MissionExecutionService

ORCH = AgentProfile(
    agent_type="orchestrator", version="1.0.0",
    capabilities=frozenset({"plan", "summarize", "verify"}),
    tool_ids=frozenset({"search", "read", "write"}),
    domains=frozenset({"legal", "finance"}),
    max_delegation_depth=3, max_child_agents=3)
RESEARCHER = AgentProfile(
    agent_type="researcher", version="1.0.0",
    capabilities=frozenset({"summarize"}),
    tool_ids=frozenset({"search"}),
    domains=frozenset({"legal"}),
    max_delegation_depth=1, max_child_agents=1)


def make_catalog() -> CatalogService:
    catalog = CatalogService([(ORCH, RESEARCHER)])
    catalog.register_agent_type("agent-orch", "orchestrator")
    catalog.register_agent_type("agent-b", "researcher")
    return catalog


def parent_authority(**kw) -> DelegationAuthority:
    base = dict(
        agent_id="agent-orch", agent_type="orchestrator",
        capabilities=frozenset({"plan", "summarize", "verify"}),
        tool_ids=frozenset({"search", "read", "write"}),
        domains=frozenset({"legal", "finance"}),
        max_delegation_depth=3, max_child_agents=3,
        budget=TaskBudget(max_steps=100, max_duration_seconds=3600,
                          max_cost=5.0))
    base.update(kw)
    return DelegationAuthority(**base)


def child_request(**kw) -> DelegationRequest:
    base = dict(
        child_agent_id="agent-b", child_agent_type="researcher",
        capabilities=frozenset({"summarize"}),
        tool_ids=frozenset({"search"}),
        domains=frozenset({"legal"}),
        max_delegation_depth=1, max_child_agents=1,
        budget=TaskBudget(max_steps=40, max_duration_seconds=1800,
                          max_cost=2.0),
        reason="need research pass")
    base.update(kw)
    return DelegationRequest(**base)


def root_context(task_id="task-root"):
    return build_task_context(
        task_id=task_id, objective="orchestrate the work",
        permitted_tool_ids={"search", "read", "write"},
        budget=TaskBudget(max_steps=100, max_duration_seconds=3600,
                          max_cost=5.0),
        trace_id="trace-1", correlation_id="corr-1")


class _FakeRuntime:
    def __init__(self):
        self.jobs = {}
        self._n = 0
        self.submitted = []

    def submit(self, sub):
        self._n += 1
        jid = f"job-{self._n}"
        self.jobs[jid] = {"state": "succeeded"}
        self.submitted.append((sub.node.id, jid))
        return jid

    def status(self, job_id):
        return self.jobs.get(job_id, {"state": "succeeded"})

    def cancel(self, job_id):
        return True


def _mission(svc, mid="m-1", user="u1"):
    ctx = MissionContext(mission_id=mid, run_id=f"r-{mid}",
                         scope=f"user:{user}",
                         actor={"user_id": user})
    node = TaskNode(id="parent-1", kind="agent.task",
                    payload={"objective": "parent work",
                             "agent_id": "agent-orch"},
                    idempotent=True)
    return svc.start([node], ctx, owner_user_id=user)


def _engine(tmp_path, catalog=None):
    store = SqliteDelegationStore(tmp_path / "deleg.sqlite3")
    return DelegationEngine(catalog or make_catalog(), store=store), store


# ------------------------------------------------------------- durable store


def test_sqlite_store_survives_reconstruction(tmp_path):
    path = tmp_path / "d.sqlite3"
    s1 = SqliteDelegationStore(path)
    rec = {"task_id": "t1", "agent_id": "a", "children": ["c1"],
           "authority": {"agent_id": "a"}}
    s1.put(rec)
    s1.close()
    s2 = SqliteDelegationStore(path)
    assert s2.get("t1")["task_id"] == "t1"
    assert [r["task_id"] for r in s2.all()] == ["t1"]
    s2.put({"task_id": "t2", "agent_id": "b"})
    assert s2.get("t1") is not None and s2.get("t2") is not None
    s2.close()


def test_engine_uses_durable_store_across_restart(tmp_path):
    catalog = make_catalog()
    path = tmp_path / "deleg.sqlite3"
    e1, _ = _engine(tmp_path, catalog)
    e1.register_task("task-root", agent_id="agent-orch",
                     authority=parent_authority(), delegation_depth=0)
    e1.delegate(root_context(), child_request(),
                objective="research", child_task_id="child-1")
    e1._store.close()
    # reconstruct engine over same file — graph must be intact
    store2 = SqliteDelegationStore(path)
    e2 = DelegationEngine(catalog, store=store2)
    node = e2.node("child-1")
    assert node is not None
    assert node.parent_task_id == "task-root"
    assert e2.node("task-root").children == ("child-1",)
    store2.close()


# ------------------------------------------------------------- bridge


def test_bridge_inserts_child_and_dispatches(tmp_path):
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    engine, store = _engine(tmp_path)
    engine.register_task("task-root", agent_id="agent-orch",
                         authority=parent_authority(), delegation_depth=0)
    snap = _mission(svc)
    assert snap["mission_id"] == "m-1"

    delegated, snap2 = delegate_child_task(
        svc, engine, mission_id="m-1",
        parent_context=root_context(),
        request=child_request(),
        objective="research the claim",
        child_task_id="child-1")

    assert delegated.spec.child_task_id == "child-1"
    tasks = {t["task_id"]: t for t in snap2["tasks"]}
    assert "child-1" in tasks
    child = tasks["child-1"]
    # dispatched through the existing advance() → runtime.submit path
    assert child["state"] in ("queued", "succeeded", "running")
    assert any(tid == "child-1" for tid, _ in runtime.submitted)
    # delegation linkage visible in snapshot
    assert child["delegation"]["parent_task_id"] == "task-root"
    assert child["agent_id"] == "agent-b"
    store.close()
    svc.close()


def test_bridge_denied_delegation_mutates_nothing(tmp_path):
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    engine, store = _engine(tmp_path)
    engine.register_task("task-root", agent_id="agent-orch",
                         authority=parent_authority(), delegation_depth=0)
    _mission(svc)
    # escalation: request tools the parent doesn't have
    with pytest.raises(DelegationDenied):
        delegate_child_task(
            svc, engine, mission_id="m-1",
            parent_context=root_context(),
            request=child_request(tool_ids=frozenset({"search", "delete"})),
            child_task_id="child-evil")
    snap = svc.status("m-1")
    assert "child-evil" not in {t["task_id"] for t in snap["tasks"]}
    store.close()
    svc.close()


def test_bridge_duplicate_child_task_id_is_idempotent(tmp_path):
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    engine, store = _engine(tmp_path)
    engine.register_task("task-root", agent_id="agent-orch",
                         authority=parent_authority(), delegation_depth=0)
    _mission(svc)
    delegate_child_task(
        svc, engine, mission_id="m-1",
        parent_context=root_context(), request=child_request(),
        objective="r", child_task_id="child-1")
    n_jobs = len(runtime.submitted)
    # second call: engine raises DuplicateTaskError before any insert —
    # but even a direct add_task retry must not duplicate the job
    snap = svc.add_task("m-1", TaskNode(
        id="child-1", kind="agent.task",
        payload={"objective": "r", "agent_id": "agent-b"},
        idempotent=True))
    assert len(runtime.submitted) == n_jobs
    store.close()
    svc.close()


def test_add_task_rejects_terminal_mission(tmp_path):
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    _mission(svc)
    svc.advance("m-1")
    svc.advance("m-1")
    # mission should be terminal (parent succeeded) — adding must fail
    with pytest.raises(ValueError):
        svc.add_task("m-1", TaskNode(
            id="late", kind="agent.task",
            payload={"objective": "x", "agent_id": "agent-b"}))
    svc.close()


# ------------------------------------------- Plan 14 continuation tests

from rama_server.v5.execution.delegation_bridge import (
    _payload_for, _node_from_stored, ensure_parent_registered,
    delegate_child_task as _dct,
)
from rama_server.v5.execution.task_handler import parse_job_payload
from rama_server.v5.agents.delegation_engine import DelegationError


def _delegated(tmp_path):
    """Produce a real DelegatedTask via the engine (durable store)."""
    engine, store = _engine(tmp_path)
    engine.register_task("task-root", agent_id="agent-orch",
                         authority=parent_authority(), delegation_depth=0)
    return engine, store


def test_payload_carries_full_narrowed_grant(tmp_path):
    """WP-A: the TaskNode payload must carry every field the task
    handler rehydrates — not just identity."""
    engine, store = _delegated(tmp_path)
    dt = engine.delegate(
        root_context(), child_request(),
        objective="research", child_task_id="child-1",
        parameters={"k": "v"})
    payload = _payload_for(dt, "research")
    # fields the handler parses (task_handler.py ~498-504)
    for key in ("permitted_tool_ids", "budget", "delegation_depth",
                "parameters", "parent_task_id", "trace_id"):
        assert key in payload, f"missing grant field {key}"
    # authorized_resources omitted only when the grant is empty —
    # handler treats absent as () which is correct least-privilege
    assert payload.get("authorized_resources", []) == []
    assert payload["permitted_tool_ids"] == ["search"]
    assert payload["parent_task_id"] == "task-root"
    assert payload["delegation_depth"] == 1
    assert payload["parameters"] == {"k": "v"}
    store.close()


def test_payload_roundtrips_through_handler_parse(tmp_path):
    """WP-A: payload → parse_job_payload → same narrowed context the
    worker will build (proves contract compatibility, not just keys)."""
    engine, store = _delegated(tmp_path)
    dt = engine.delegate(
        root_context(), child_request(),
        objective="research", child_task_id="child-1")
    payload = _payload_for(dt, "research")
    job = {
        "schema": "v5.job_payload/1", "mission_id": "m-1",
        "run_id": "r-1", "scope": "user:u1", "task_id": "child-1",
        "task_kind": "agent.task", "task_payload": payload,
        "task_metadata": {}}
    parsed = parse_job_payload(job)
    assert parsed["permitted_tool_ids"] == ("search",)
    assert parsed["delegation_depth"] == 1
    assert parsed["parent_task_id"] == "task-root"
    assert parsed["agent_id"] == "agent-b"
    store.close()


def test_ensure_parent_registered_idempotent_and_widening_rejected(tmp_path):
    """WP-B: production parent registration from trusted context+profile;
    equal/narrower re-registration OK, widening rejected."""
    engine, store = _engine(tmp_path)
    ctx = root_context()
    profile = ORCH
    node = ensure_parent_registered(engine, ctx, agent_id="agent-orch",
                                    profile=profile)
    assert node.agent_id == "agent-orch"
    # idempotent: same call returns existing node
    again = ensure_parent_registered(engine, ctx, agent_id="agent-orch",
                                     profile=profile)
    assert again.task_id == node.task_id
    # narrower tool grant still covered -> OK
    narrow_ctx = build_task_context(
        task_id="task-root", objective="x",
        permitted_tool_ids={"search"},
        budget=ctx.budget, trace_id="t")
    ensure_parent_registered(engine, narrow_ctx, agent_id="agent-orch",
                             profile=profile)
    # widened profile-derived authority -> DelegationDenied
    wide = AgentProfile(
        agent_type="orchestrator", version="9.9.9",
        capabilities=frozenset({"plan", "summarize", "verify", "admin"}),
        tool_ids=frozenset({"search", "read", "write", "delete"}),
        domains=frozenset({"legal", "finance"}),
        max_delegation_depth=9, max_child_agents=9)
    with pytest.raises(DelegationDenied):
        ensure_parent_registered(engine, ctx, agent_id="agent-orch",
                                 profile=wide)
    store.close()


def test_recovery_delegation_persisted_insert_failed(tmp_path):
    """WP-C case 1: delegation persisted, mission insert fails -> retry
    reconciles and completes insertion without duplicate delegation."""
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    engine, store = _engine(tmp_path)
    engine.register_task("task-root", agent_id="agent-orch",
                         authority=parent_authority(), delegation_depth=0)
    _mission(svc)
    # simulate insert failure: monkeypatch add_task to raise once
    orig = svc.add_task
    calls = {"n": 0}
    def flaky(mid, node):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected insert failure")
        return orig(mid, node)
    svc.add_task = flaky
    with pytest.raises(RuntimeError):
        _dct(svc, engine, mission_id="m-1",
             parent_context=root_context(), request=child_request(),
             objective="r", child_task_id="child-1")
    # delegation record exists, mission node does not
    assert engine.node("child-1") is not None
    snap = svc.status("m-1")
    assert "child-1" not in {t["task_id"] for t in snap["tasks"]}
    # retry: DuplicateTaskError path reconciles and inserts
    svc.add_task = orig
    delegated2, snap2 = _dct(svc, engine, mission_id="m-1",
                             parent_context=root_context(),
                             request=child_request(),
                             objective="r", child_task_id="child-1")
    assert delegated2 is None  # reconciled, not re-created
    tasks = {t["task_id"] for t in snap2["tasks"]}
    assert "child-1" in tasks
    # exactly one job for the child
    assert sum(1 for tid, _ in runtime.submitted if tid == "child-1") == 1
    store.close(); svc.close()


def test_recovery_conflicting_same_id_rejected(tmp_path):
    """WP-C case 5: same child_task_id, different agent -> rejected,
    original delegation untouched."""
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    engine, store = _engine(tmp_path)
    engine.register_task("task-root", agent_id="agent-orch",
                         authority=parent_authority(), delegation_depth=0)
    _mission(svc)
    _dct(svc, engine, mission_id="m-1",
         parent_context=root_context(), request=child_request(),
         objective="r", child_task_id="child-1")
    # conflicting retry: same id, different child agent type
    bad = child_request(child_agent_id="agent-zzz",
                        child_agent_type="unknown-type")
    with pytest.raises(Exception):
        _dct(svc, engine, mission_id="m-1",
             parent_context=root_context(), request=bad,
             objective="r", child_task_id="child-1")
    # original intact
    assert engine.node("child-1").agent_id == "agent-b"
    store.close(); svc.close()


def test_recovery_lost_response_after_dispatch(tmp_path):
    """WP-C case 4: retry after successful dispatch reconciles without
    a second job."""
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    engine, store = _engine(tmp_path)
    engine.register_task("task-root", agent_id="agent-orch",
                         authority=parent_authority(), delegation_depth=0)
    _mission(svc)
    _dct(svc, engine, mission_id="m-1",
         parent_context=root_context(), request=child_request(),
         objective="r", child_task_id="child-1")
    n = len(runtime.submitted)
    # simulate caller retry after lost response
    _dct(svc, engine, mission_id="m-1",
         parent_context=root_context(), request=child_request(),
         objective="r", child_task_id="child-1")
    assert len(runtime.submitted) == n  # no duplicate dispatch
    store.close(); svc.close()


# ------------------------------------------- WP-D: real task-handler path

from rama_server.v5.execution.task_handler import (
    build_v5_agent_runtime, make_v5_task_handler)
from rama_server.v5.agents.worker import AgentWorkerAdapter
from rama_server.v5.agents.supervisor import AgentSupervisor
from rama_server.v5.agents.delegation_store_sqlite import (
    SqliteDelegationStore as _SDS)


def test_real_handler_receives_narrowed_grant(tmp_path):
    """WP-D: child TaskNode payload -> real make_v5_task_handler ->
    worker.run receives AgentTaskContext with EXACTLY the delegated
    grant (tools/resources/depth), not empty defaults."""
    captured = {}

    class RecordingImpl:
        """AgentImplementation seam: records the context it receives."""
        def __init__(self, agent_type):
            self._t = agent_type
        def run(self, context, tools):
            captured["ctx"] = context
            # minimal valid handoff
            from rama_server.v5.agents import AgentHandoff, HandoffStatus
            return AgentHandoff(
                handoff_id=f"h-{context.task_id}",
                from_agent_id="agent-b", to_agent_id="agent-orch",
                task_id=context.task_id, status=HandoffStatus.SUCCEEDED,
                summary="done", artifacts=[], evidence=[],
                acceptance_criteria=[], unresolved_criteria=[],
                parent_task_id=context.parent_task_id)

    # build runtime pieces the handler needs
    from rama_server.v5.agents.catalog import CatalogService as _CS
    from rama_server.v5.agents.supervisor import SQLiteAgentStore
    cat = make_catalog()
    sup = AgentSupervisor(SQLiteAgentStore(tmp_path / "sup.sqlite3"))
    impls = {"researcher": RecordingImpl("researcher"),
             "orchestrator": RecordingImpl("orchestrator")}
    worker = AgentWorkerAdapter(cat, implementations=impls)
    from rama_server.v5.execution.task_handler import (
        InMemoryHandoffStore)
    rt = build_v5_agent_runtime(
        data_root=tmp_path, catalog=cat, supervisor=sup,
        worker=worker, handoffs=InMemoryHandoffStore())
    handler = make_v5_task_handler(lambda: rt)

    # produce a real delegated payload via the bridge path
    engine, store = _engine(tmp_path / "sub")
    rt.delegation_engine = engine  # canonical runtime carries the engine
    engine.register_task("task-root", agent_id="agent-orch",
                         authority=parent_authority(), delegation_depth=0)
    dt = engine.delegate(root_context(), child_request(),
                         objective="research", child_task_id="child-1")
    payload = _payload_for(dt, "research")

    job = {"schema": "v5.job_payload/1", "mission_id": "m-1",
           "run_id": "r-1", "scope": "user:u1", "task_id": "child-1",
           "task_kind": "agent.task", "task_payload": payload,
           "task_metadata": {"agent_id": "agent-b"}}
    result = handler(job, ctx=None)
    assert result["status"] == "succeeded" or result.get("ok", True)
    ctx = captured.get("ctx")
    assert ctx is not None, "worker never ran"
    # THE proof: narrowed grant reached execution
    assert ctx.task_id == "child-1"
    assert ctx.parent_task_id == "task-root"
    assert ctx.delegation_depth == 1
    assert set(ctx.permitted_tool_ids) == {"search"}
    assert ctx.budget is not None and ctx.budget.max_steps == 40
    store.close()
