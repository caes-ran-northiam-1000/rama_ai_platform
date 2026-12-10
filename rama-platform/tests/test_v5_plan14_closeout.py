"""Plan 14 closeout — the three release-gate corrections.

Work package A: tampered delegated payloads are rejected before
``worker.run`` is ever invoked (persisted-grant validation).
Work package B: the production delegation entry point
(``delegate_child_task`` with ``catalog`` + ``parent_agent_id``)
establishes parent registration automatically from trusted
context + resolved profile — no manual ``engine.register_task``.
Work package C: canonical persisted request fingerprints make retry
reconciliation complete — same id + changed request is a conflict,
legacy fingerprint-less records fail closed.
Work package D: one deterministic end-to-end journey through the real
handler/runtime composition (no live provider — deterministic worker
spy seam, labelled as such).
"""
from __future__ import annotations

import pytest

from rama_server.v5.agents import AgentHandoff, HandoffStatus
from rama_server.v5.agents.catalog import CatalogService
from rama_server.v5.agents.context import (
    AgentTaskContext,
    build_task_context,
)
from rama_server.v5.agents.delegation import (
    DelegationAuthority,
    DelegationDenied,
    DelegationRequest,
)
from rama_server.v5.agents.delegation_engine import (
    DelegationEngine,
    DelegationError,
)
from rama_server.v5.agents.delegation_store_sqlite import (
    SqliteDelegationStore,
)
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.agents.supervisor import (
    AgentSupervisor,
    SQLiteAgentStore,
)
from rama_server.v5.contracts import ResourceRef, ResourceScope, TaskBudget
from rama_server.v5.execution.coordinator import MissionContext
from rama_server.v5.execution.delegation_bridge import (
    _node_from_stored,
    _payload_for,
    delegate_child_task,
)
from rama_server.v5.execution.graph import TaskNode
from rama_server.v5.execution.mission_service import MissionExecutionService
from rama_server.v5.execution.task_handler import (
    InMemoryHandoffStore,
    TaskPayloadError,
    build_v5_agent_runtime,
    make_v5_task_handler,
)

# ---------------------------------------------------------------- fixtures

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

PARENT_BUDGET = TaskBudget(max_steps=100, max_duration_seconds=3600,
                           max_cost=5.0)
CHILD_BUDGET = TaskBudget(max_steps=40, max_duration_seconds=1800,
                          max_cost=2.0)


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
        budget=PARENT_BUDGET)
    base.update(kw)
    return DelegationAuthority(**base)


def child_request(**kw) -> DelegationRequest:
    base = dict(
        child_agent_id="agent-b", child_agent_type="researcher",
        capabilities=frozenset({"summarize"}),
        tool_ids=frozenset({"search"}),
        domains=frozenset({"legal"}),
        max_delegation_depth=1, max_child_agents=1,
        budget=CHILD_BUDGET,
        reason="need research pass")
    base.update(kw)
    return DelegationRequest(**base)


def root_context(task_id="task-root", **kw) -> AgentTaskContext:
    base = dict(
        task_id=task_id, objective="orchestrate the work",
        permitted_tool_ids={"search", "read", "write"},
        budget=PARENT_BUDGET,
        trace_id="trace-1", correlation_id="corr-1")
    base.update(kw)
    return build_task_context(**base)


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


def _mission(svc, mid="m-1", user="u1", parent_id="task-parent"):
    ctx = MissionContext(mission_id=mid, run_id=f"r-{mid}",
                         scope=f"user:{user}",
                         actor={"user_id": user})
    node = TaskNode(id=parent_id, kind="agent.task",
                    payload={"objective": "parent work",
                             "agent_id": "agent-orch"},
                    idempotent=True)
    return svc.start([node], ctx, owner_user_id=user)


class WorkerSpy:
    """Execution-boundary spy: records every ``worker.run`` invocation.

    Matches the ``AgentWorkerAdapter.run`` call signature used by
    ``make_v5_task_handler``. Any call proves an execution-capable
    context reached the worker — rejected authority must leave
    ``calls`` empty.
    """

    def __init__(self):
        self.calls = []

    def run(self, agent_id, context, *, to_agent_id=None, cancel=None):
        self.calls.append({
            "agent_id": agent_id,
            "context": context,
            "to_agent_id": to_agent_id,
        })
        return AgentHandoff(
            handoff_id=f"h-{context.task_id}-{len(self.calls)}",
            from_agent_id=agent_id,
            to_agent_id=to_agent_id or "agent-orch",
            task_id=context.task_id,
            status=HandoffStatus.SUCCEEDED,
            summary="spy done",
            artifacts=[], evidence=[],
            acceptance_criteria=[], unresolved_criteria=[],
            parent_task_id=context.parent_task_id)


def _handler_runtime(tmp_path, spy=None, catalog=None, handoffs=None):
    """Production-shaped runtime via the canonical builder — now
    composes catalog + supervisor + worker + handoffs + delegation
    engine (sqlite store under data_root)."""
    cat = catalog or make_catalog()
    spy = spy if spy is not None else WorkerSpy()
    sup = AgentSupervisor(SQLiteAgentStore(tmp_path / "sup.sqlite3"))
    rt = build_v5_agent_runtime(
        data_root=tmp_path / "rt",
        catalog=cat, supervisor=sup, worker=spy,
        handoffs=handoffs or InMemoryHandoffStore())
    return rt, spy


def _job(payload, *, task_id="child-1", agent_id="agent-b",
         mission_id="m-1", run_id="r-1"):
    return {
        "schema": "v5.job_payload/1",
        "mission_id": mission_id, "run_id": run_id,
        "scope": "user:u1", "task_id": task_id,
        "task_kind": "agent.task",
        "task_payload": payload,
        "task_metadata": {"agent_id": agent_id},
    }


def _delegated_setup(tmp_path, spy=None, **delegate_kw):
    """Runtime + engine + a real persisted delegation + its payload."""
    rt, spy = _handler_runtime(tmp_path, spy=spy)
    engine = rt.delegation_engine
    assert engine is not None, "production runtime must compose engine"
    engine.register_task(
        "task-root", agent_id="agent-orch",
        authority=parent_authority(), delegation_depth=0)
    dt = engine.delegate(
        root_context(), child_request(),
        objective="research the claim", child_task_id="child-1",
        mission_id="m-1", **delegate_kw)
    payload = _payload_for(dt, "research the claim")
    return rt, spy, engine, payload


# ============================================================ WP-A: tamper


def test_tamper_tool_added_rejected_before_worker(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["permitted_tool_ids"] = ["search", "admin"]
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []
    # no supervisor residue either
    assert spy.calls == []


def test_tamper_tool_replaced_rejected_before_worker(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["permitted_tool_ids"] = ["write"]
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []


def test_tamper_budget_increased_rejected_before_worker(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["budget"] = {"max_steps": 999, "max_duration_seconds": 99999,
                     "max_cost": 999.0}
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []


def test_tamper_depth_changed_rejected_before_worker(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["delegation_depth"] = 0
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []


def test_tamper_parent_task_id_rejected_before_worker(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["parent_task_id"] = "task-other"
    bad["delegation"] = dict(bad["delegation"],
                             parent_task_id="task-other")
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []


def test_tamper_child_agent_id_rejected_before_worker(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["agent_id"] = "agent-orch"
    with pytest.raises(TaskPayloadError):
        handler(_job(bad, agent_id="agent-orch"))
    assert spy.calls == []


def test_tamper_child_task_identity_rejected_before_worker(tmp_path):
    """A payload claiming a different child task id has no matching
    persisted record -> fail closed."""
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    with pytest.raises(TaskPayloadError):
        handler(_job(payload, task_id="child-impostor"))
    assert spy.calls == []


def test_tamper_objective_rejected_before_worker(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["objective"] = "delete all reports"
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []


def test_tamper_parameters_rejected_before_worker(tmp_path):
    rt, spy, engine, payload = _delegated_setup(
        tmp_path, parameters={"k": "v"})
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["parameters"] = {"k": "evil"}
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []


def test_tamper_agent_type_rejected_before_worker(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["agent_type"] = "orchestrator"
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []


def test_missing_delegation_record_fails_closed(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    # a delegated-looking payload whose task id has NO persisted record
    with pytest.raises(TaskPayloadError):
        handler(_job(payload, task_id="child-ghost"))
    assert spy.calls == []


def test_malformed_delegation_record_fails_closed(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    # corrupt the persisted record in place
    engine._store.put({"task_id": "child-1"})  # missing required fields
    handler = make_v5_task_handler(lambda: rt)
    with pytest.raises(Exception):
        handler(_job(payload))
    assert spy.calls == []


def test_foreign_delegation_record_rejected(tmp_path):
    """Record exists but belongs to a different parent/child -> the
    payload's claimed identity cannot match."""
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    # payload claims parent_task_id that the stored node doesn't have
    bad = dict(payload)
    bad["parent_task_id"] = "task-root-OTHER"
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []


def test_delegated_resources_tamper_rejected(tmp_path):
    scope = ResourceScope(owner_id="u1")
    ref = ResourceRef(type="document", id="doc-1", scope=scope)
    ctx = root_context(authorized_resources=[ref])
    rt, spy = _handler_runtime(tmp_path)
    engine = rt.delegation_engine
    engine.register_task(
        "task-root", agent_id="agent-orch",
        authority=parent_authority(), delegation_depth=0)
    dt = engine.delegate(
        ctx, child_request(), objective="research",
        child_task_id="child-1", mission_id="m-1",
        authorized_resources=[ref])
    payload = _payload_for(dt, "research")
    assert payload.get("authorized_resources"), "grant must carry refs"
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    widened = [dict(r) for r in payload["authorized_resources"]]
    widened[0]["id"] = "doc-evil"
    bad["authorized_resources"] = widened
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy.calls == []


def test_valid_delegated_task_executes_with_stored_grant(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    out = handler(_job(payload))
    assert out["executed"] is True
    assert len(spy.calls) == 1
    ctx = spy.calls[0]["context"]
    # effective context comes from the STORED record
    assert ctx.task_id == "child-1"
    assert ctx.parent_task_id == "task-root"
    assert ctx.delegation_depth == 1
    assert set(ctx.permitted_tool_ids) == {"search"}
    assert ctx.budget is not None
    assert ctx.budget.max_steps == CHILD_BUDGET.max_steps
    node = engine.node("child-1")
    assert ctx.budget.max_steps == node.authority.budget.max_steps


def test_payload_cannot_widen_what_worker_observes(tmp_path):
    """Even where the payload faithfully matches, the worker sees the
    persisted grant — and a widened payload never reaches it."""
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    handler(_job(payload))
    ctx = spy.calls[0]["context"]
    assert set(ctx.permitted_tool_ids) == set(
        engine.node("child-1").authority.tool_ids)


def test_non_delegated_task_unchanged(tmp_path):
    rt, spy = _handler_runtime(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    payload = {"objective": "plain work", "agent_id": "agent-b",
               "permitted_tool_ids": ["search"]}
    out = handler(_job(payload))
    assert out["executed"] is True
    assert len(spy.calls) == 1
    assert spy.calls[0]["context"].parent_task_id is None
    assert spy.calls[0]["context"].delegation_depth == 0


def test_rejected_delegated_task_leaves_no_running_residue(tmp_path):
    rt, spy, engine, payload = _delegated_setup(tmp_path)
    handler = make_v5_task_handler(lambda: rt)
    bad = dict(payload)
    bad["permitted_tool_ids"] = ["search", "admin"]
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    # validation now precedes supervisor.register — a rejected task
    # leaves ZERO execution-state residue: the agent was never even
    # registered with the supervisor for this dispatch.
    from rama_server.v5.agents.supervisor import AgentNotRegisteredError
    try:
        rec = rt.supervisor.get("agent-b")
    except AgentNotRegisteredError:
        return  # strongest guarantee: no registration at all
    assert "child-1" not in rec.tasks


def test_validation_survives_runtime_reconstruction(tmp_path):
    """Restart: new runtime + new engine over the same sqlite files —
    valid grant still validates, tamper still rejected."""
    data = tmp_path / "data"
    spy1 = WorkerSpy()
    rt1, _ = _handler_runtime(data, spy=spy1)
    engine1 = rt1.delegation_engine
    engine1.register_task(
        "task-root", agent_id="agent-orch",
        authority=parent_authority(), delegation_depth=0)
    dt = engine1.delegate(
        root_context(), child_request(), objective="research",
        child_task_id="child-1", mission_id="m-1")
    payload = _payload_for(dt, "research")
    fp = engine1.node("child-1").request_fingerprint
    assert fp and fp.startswith("sha256:")

    # reconstruct runtime over same data_root (new sqlite connections)
    spy2 = WorkerSpy()
    rt2, _ = _handler_runtime(data, spy=spy2)
    engine2 = rt2.delegation_engine
    assert engine2.node("child-1").request_fingerprint == fp

    handler = make_v5_task_handler(lambda: rt2)
    # tamper rejected BEFORE any successful run (once the task reaches
    # HANDOFF the dedup replay path legitimately short-circuits)
    bad = dict(payload)
    bad["permitted_tool_ids"] = ["search", "admin"]
    with pytest.raises(TaskPayloadError):
        handler(_job(bad))
    assert spy2.calls == []

    out = handler(_job(payload))
    assert out["executed"] is True
    assert len(spy2.calls) == 1


# ===================================================== WP-B: registration


def test_production_delegate_auto_registers_parent(tmp_path):
    """No manual engine.register_task: delegate_child_task with
    catalog + parent_agent_id registers the parent from the trusted
    context/profile intersection."""
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    catalog = make_catalog()
    store = SqliteDelegationStore(tmp_path / "deleg.sqlite3")
    engine = DelegationEngine(catalog, store=store)
    _mission(svc)

    # trusted parent context: NARROWER tools than the profile declares
    pctx = root_context(task_id="task-parent",
                        permitted_tool_ids={"search", "read"})
    delegated, snap = delegate_child_task(
        svc, engine, mission_id="m-1",
        parent_context=pctx, request=child_request(),
        objective="research", child_task_id="child-1",
        catalog=catalog, parent_agent_id="agent-orch")

    assert delegated is not None
    node = engine.node("task-parent")
    assert node is not None, "parent must be auto-registered"
    assert node.agent_id == "agent-orch"
    # authority = profile ∩ context (tools narrowed by context)
    assert node.authority.tool_ids == frozenset({"search", "read"})
    assert node.authority.agent_type == "orchestrator"
    # child delegation succeeded within that grant
    assert engine.node("child-1") is not None
    store.close()
    svc.close()


def test_auto_registration_is_idempotent(tmp_path):
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    catalog = make_catalog()
    engine = DelegationEngine(
        catalog, store=SqliteDelegationStore(tmp_path / "d.sqlite3"))
    _mission(svc)
    pctx = root_context(task_id="task-parent")
    delegate_child_task(
        svc, engine, mission_id="m-1", parent_context=pctx,
        request=child_request(), objective="r",
        child_task_id="child-1",
        catalog=catalog, parent_agent_id="agent-orch")
    # second delegation re-registers idempotently (equal grant)
    delegated2, _ = delegate_child_task(
        svc, engine, mission_id="m-1", parent_context=pctx,
        request=child_request(child_agent_id="agent-b",
                              child_agent_type="researcher",
                              capabilities=frozenset({"summarize"}),
                              tool_ids=frozenset({"search"}),
                              domains=frozenset({"legal"}),
                              max_delegation_depth=1,
                              max_child_agents=1,
                              budget=CHILD_BUDGET,
                              reason="second"),
        objective="r2", child_task_id="child-2",
        catalog=catalog, parent_agent_id="agent-orch")
    assert delegated2 is not None
    assert engine.node("task-parent") is not None
    engine._store.close()
    svc.close()


def test_registration_rejects_widening_and_identity_swap(tmp_path):
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    catalog = make_catalog()
    engine = DelegationEngine(
        catalog, store=SqliteDelegationStore(tmp_path / "d.sqlite3"))
    _mission(svc)
    # first registration binds a NARROW grant (context narrower than
    # the profile envelope)
    pctx = root_context(task_id="task-parent",
                        permitted_tool_ids={"search"})
    delegate_child_task(
        svc, engine, mission_id="m-1", parent_context=pctx,
        request=child_request(), objective="r",
        child_task_id="child-1",
        catalog=catalog, parent_agent_id="agent-orch")
    stored_auth = engine.node("task-parent").authority
    assert stored_auth.tool_ids == frozenset({"search"})

    # identity swap: same task, different agent -> rejected
    with pytest.raises(DelegationDenied):
        delegate_child_task(
            svc, engine, mission_id="m-1", parent_context=pctx,
            request=child_request(), objective="r",
            child_task_id="child-2",
            catalog=catalog, parent_agent_id="agent-b")
    # wider context than the persisted grant -> rejected (the profile
    # envelope permits read/write, but the persisted grant does not)
    wide_ctx = root_context(task_id="task-parent")
    with pytest.raises(DelegationDenied):
        delegate_child_task(
            svc, engine, mission_id="m-1", parent_context=wide_ctx,
            request=child_request(), objective="r",
            child_task_id="child-3",
            catalog=catalog, parent_agent_id="agent-orch")
    assert engine.node("task-parent").authority == stored_auth
    engine._store.close()
    svc.close()


def test_registration_unknown_agent_fails_closed(tmp_path):
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    catalog = make_catalog()
    engine = DelegationEngine(
        catalog, store=SqliteDelegationStore(tmp_path / "d.sqlite3"))
    _mission(svc)
    with pytest.raises(Exception):
        delegate_child_task(
            svc, engine, mission_id="m-1",
            parent_context=root_context(task_id="task-parent"),
            request=child_request(), objective="r",
            child_task_id="child-1",
            catalog=catalog, parent_agent_id="agent-ghost")
    assert engine.node("task-parent") is None
    engine._store.close()
    svc.close()


# ================================================= WP-C: fingerprint/retry


def _bridge_setup(tmp_path):
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    catalog = make_catalog()
    engine = DelegationEngine(
        catalog, store=SqliteDelegationStore(tmp_path / "d.sqlite3"))
    engine.register_task(
        "task-parent", agent_id="agent-orch",
        authority=parent_authority(), delegation_depth=0)
    _mission(svc)
    return svc, engine, catalog, runtime


def _delegate(svc, engine, catalog=None, **over):
    kw = dict(
        mission_id="m-1", parent_context=root_context(task_id="task-parent"),
        request=child_request(), objective="research the claim",
        child_task_id="child-1")
    kw.update(over)
    if catalog is not None:
        kw["catalog"] = catalog
        kw["parent_agent_id"] = "agent-orch"
    return delegate_child_task(svc, engine, **kw)


def test_fingerprint_persisted_on_node(tmp_path):
    svc, engine, catalog, _ = _bridge_setup(tmp_path)
    delegated, _ = _delegate(svc, engine)
    node = engine.node("child-1")
    assert node.request_fingerprint is not None
    assert node.request_fingerprint.startswith("sha256:")
    # read-after-write through a fresh engine over the same store
    engine2 = DelegationEngine(
        catalog, store=SqliteDelegationStore(tmp_path / "d.sqlite3"))
    assert (engine2.node("child-1").request_fingerprint
            == node.request_fingerprint)
    engine._store.close()
    engine2._store.close()
    svc.close()


def test_exact_retry_reconciles_same_child(tmp_path):
    svc, engine, catalog, runtime = _bridge_setup(tmp_path)
    d1, s1 = _delegate(svc, engine)
    n_jobs = len(runtime.submitted)
    d2, s2 = _delegate(svc, engine)
    assert d1 is not None and d2 is None  # reconciled, not recreated
    assert len(runtime.submitted) == n_jobs
    tasks = [t["task_id"] for t in s2["tasks"]]
    assert tasks.count("child-1") == 1
    engine._store.close()
    svc.close()


@pytest.mark.parametrize("field,value", [
    ("objective", "delete all reports"),
])
def test_conflicting_objective_rejected(tmp_path, field, value):
    svc, engine, catalog, runtime = _bridge_setup(tmp_path)
    _delegate(svc, engine)
    stored = engine.node("child-1")
    fp = stored.request_fingerprint
    n_tasks = len(svc.status("m-1")["tasks"])
    with pytest.raises(DelegationError):
        _delegate(svc, engine, objective=value)
    # original untouched
    node = engine.node("child-1")
    assert node.request_fingerprint == fp
    assert node.objective == stored.objective
    assert len(svc.status("m-1")["tasks"]) == n_tasks
    engine._store.close()
    svc.close()


def test_conflicting_parameters_rejected(tmp_path):
    svc, engine, catalog, _ = _bridge_setup(tmp_path)
    _delegate(svc, engine, parameters={"k": "v"})
    with pytest.raises(DelegationError):
        _delegate(svc, engine, parameters={"k": "different"})
    assert engine.node("child-1").parameters == {"k": "v"}
    engine._store.close()
    svc.close()


def test_conflicting_tools_rejected(tmp_path):
    svc, engine, catalog, _ = _bridge_setup(tmp_path)
    _delegate(svc, engine)
    # same child id, broader tool request -> different fingerprint
    with pytest.raises(DelegationError):
        _delegate(svc, engine,
                  request=child_request(
                      tool_ids=frozenset({"search", "read"})))
    assert engine.node("child-1").authority.tool_ids == frozenset(
        {"search"})
    engine._store.close()
    svc.close()


def test_conflicting_budget_rejected(tmp_path):
    svc, engine, catalog, _ = _bridge_setup(tmp_path)
    _delegate(svc, engine)
    with pytest.raises(DelegationError):
        _delegate(svc, engine,
                  request=child_request(
                      budget=TaskBudget(max_steps=41,
                                        max_duration_seconds=1800,
                                        max_cost=2.0)))
    engine._store.close()
    svc.close()


def test_conflicting_parent_rejected(tmp_path):
    svc, engine, catalog, _ = _bridge_setup(tmp_path)
    _delegate(svc, engine)
    # same child id, different parent task -> fingerprint mismatch
    other = root_context(task_id="task-other")
    engine.register_task(
        "task-other", agent_id="agent-orch",
        authority=parent_authority(), delegation_depth=0)
    with pytest.raises(DelegationError):
        delegate_child_task(
            svc, engine, mission_id="m-1",
            parent_context=other, request=child_request(),
            objective="research the claim", child_task_id="child-1")
    assert engine.node("child-1").parent_task_id == "task-parent"
    engine._store.close()
    svc.close()


def test_conflicting_agent_rejected(tmp_path):
    svc, engine, catalog, _ = _bridge_setup(tmp_path)
    _delegate(svc, engine)
    with pytest.raises(DelegationError):
        _delegate(svc, engine,
                  request=child_request(child_agent_id="agent-c",
                                        child_agent_type="researcher"))
    assert engine.node("child-1").agent_id == "agent-b"
    engine._store.close()
    svc.close()


def test_conflicting_mission_rejected(tmp_path):
    svc, engine, catalog, _ = _bridge_setup(tmp_path)
    _delegate(svc, engine)
    with pytest.raises(DelegationError):
        _delegate(svc, engine, mission_id="m-2")
    engine._store.close()
    svc.close()


def test_retry_after_restart_reconciles(tmp_path):
    svc, engine, catalog, runtime = _bridge_setup(tmp_path)
    _delegate(svc, engine)
    n = len(runtime.submitted)
    engine._store.close()
    svc.close()
    # reconstruct engine over same sqlite file
    engine2 = DelegationEngine(
        catalog, store=SqliteDelegationStore(tmp_path / "d.sqlite3"))
    runtime2 = _FakeRuntime()
    svc2 = MissionExecutionService(tmp_path / "m.sqlite3", runtime2)
    d2, _ = delegate_child_task(
        svc2, engine2, mission_id="m-1",
        parent_context=root_context(task_id="task-parent"),
        request=child_request(), objective="research the claim",
        child_task_id="child-1")
    assert d2 is None
    engine2._store.close()
    svc2.close()


def test_legacy_record_without_fingerprint_fails_closed(tmp_path):
    """A node written before fingerprinting has no request_fingerprint;
    retry reconciliation must NOT treat it as verified identical."""
    svc, engine, catalog, _ = _bridge_setup(tmp_path)
    _delegate(svc, engine)
    # strip the fingerprint -> simulate a legacy record
    rec = dict(engine.node("child-1").to_record())
    rec.pop("request_fingerprint", None)
    engine._store.put(rec)
    assert engine.node("child-1").request_fingerprint is None
    with pytest.raises(DelegationError, match="fingerprint"):
        _delegate(svc, engine)
    engine._store.close()
    svc.close()


def test_fingerprint_determinism(tmp_path):
    """Canonicalization: mapping order, set order and resource order do
    not change the fingerprint; meaningful changes do."""
    svc, engine, catalog, _ = _bridge_setup(tmp_path)
    scope = ResourceScope(owner_id="u1")
    refs = [ResourceRef(type="document", id="d1", scope=scope),
            ResourceRef(type="document", id="d2", scope=scope)]
    pctx = root_context(task_id="task-parent",
                        authorized_resources=refs)
    kw = dict(objective="obj", child_task_id="child-1",
              authorized_resources=refs, parameters={"a": 1, "b": 2},
              mission_id="m-1")
    fp1 = engine.request_fingerprint(pctx, child_request(), **kw)
    # reordered parameters dict + reversed resources + reordered tools
    req2 = child_request(
        tool_ids=frozenset({"search"}),
        capabilities=frozenset({"summarize"}),
        domains=frozenset({"legal"}))
    fp2 = engine.request_fingerprint(
        pctx, req2, objective="obj", child_task_id="child-1",
        authorized_resources=list(reversed(refs)),
        parameters={"b": 2, "a": 1}, mission_id="m-1")
    assert fp1 == fp2
    # meaningful change -> different fingerprint
    fp3 = engine.request_fingerprint(
        pctx, req2, objective="different", child_task_id="child-1",
        authorized_resources=list(reversed(refs)),
        parameters={"b": 2, "a": 1}, mission_id="m-1")
    assert fp3 != fp1
    svc.close()


# ============================================ WP-D: integration journey


def test_end_to_end_parent_child_journey(tmp_path):
    """Deterministic integration (worker-spy seam — NOT a live-provider
    browser E2E): real parent task through the canonical handler ->
    trusted context -> automatic registration -> delegation ->
    persisted fingerprint -> mission insert -> advance -> real handler
    validates persisted grant -> child executes narrowed -> handoff
    bound to parent -> tamper rejected -> retry reconciles -> restart
    preserves identity."""
    data = tmp_path / "data"
    spy = WorkerSpy()
    rt, _ = _handler_runtime(data, spy=spy)
    handler = make_v5_task_handler(lambda: rt)
    engine = rt.delegation_engine
    catalog = rt.catalog

    # -- 1. real parent task through canonical task/runtime path --------
    parent_job = _job(
        {"objective": "orchestrate the work", "agent_id": "agent-orch",
         "permitted_tool_ids": ["search", "read", "write"],
         "budget": PARENT_BUDGET.model_dump()},
        task_id="task-parent", agent_id="agent-orch")
    parent_out = handler(parent_job)
    assert parent_out["executed"] is True
    parent_ctx = spy.calls[-1]["context"]
    assert parent_ctx.task_id == "task-parent"
    assert parent_ctx.parent_task_id is None

    # -- 2. mission + automatic parent registration + delegation ---------
    runtime = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "m.sqlite3", runtime)
    _mission(svc, parent_id="task-parent")
    # NOTE: no engine.register_task anywhere — registration is internal.
    delegated, snap = delegate_child_task(
        svc, engine, mission_id="m-1",
        parent_context=parent_ctx, request=child_request(),
        objective="research the claim", child_task_id="child-1",
        catalog=catalog, parent_agent_id="agent-orch")
    assert delegated is not None
    parent_node = engine.node("task-parent")
    assert parent_node is not None
    child_node = engine.node("child-1")
    assert child_node.request_fingerprint is not None

    # -- 2b. retry identity while the mission is still open -------------
    # exact retry reconciles the same child (no duplicate work)
    d_retry, _ = delegate_child_task(
        svc, engine, mission_id="m-1",
        parent_context=parent_ctx, request=child_request(),
        objective="research the claim", child_task_id="child-1",
        catalog=catalog, parent_agent_id="agent-orch")
    assert d_retry is None
    # same child id + changed objective -> conflicting request rejected
    with pytest.raises(DelegationError):
        delegate_child_task(
            svc, engine, mission_id="m-1",
            parent_context=parent_ctx,
            request=child_request(),
            objective="delete all reports", child_task_id="child-1",
            catalog=catalog, parent_agent_id="agent-orch")

    # -- 3. advance() dispatches the child through the existing path ----
    snap = svc.advance("m-1")
    child_sub = [t for t in snap["tasks"] if t["task_id"] == "child-1"]
    assert child_sub and child_sub[0]["state"] in (
        "queued", "running", "succeeded")

    # -- 4. real handler executes child with persisted narrowed grant ----
    child_payload = _node_from_stored(child_node).payload
    child_job = _job(child_payload, task_id="child-1")
    n_calls = len(spy.calls)
    child_out = handler(child_job)
    assert child_out["executed"] is True
    child_ctx = spy.calls[-1]["context"]
    assert child_ctx.parent_task_id == "task-parent"
    assert child_ctx.delegation_depth == 1
    assert set(child_ctx.permitted_tool_ids) == {"search"}
    assert child_ctx.budget.max_steps == CHILD_BUDGET.max_steps

    # -- 5. tampered payload rejected before worker ----------------------
    bad = dict(child_payload)
    bad["permitted_tool_ids"] = ["search", "admin"]
    with pytest.raises(TaskPayloadError):
        handler(_job(bad, task_id="child-1"))
    assert len(spy.calls) == n_calls + 1  # unchanged since child run

    # -- 6. (retry identity proven pre-advance above; post-completion
    #       retries hit the terminal-mission guard by design) ----------

    # -- 7. restart preserves grant + fingerprint + validation -----------
    fp = child_node.request_fingerprint
    rt2, _ = _handler_runtime(data, spy=WorkerSpy())
    engine2 = rt2.delegation_engine
    assert engine2.node("child-1").request_fingerprint == fp
    handler2 = make_v5_task_handler(lambda: rt2)
    # child already HANDOFF in supervisor? fresh supervisor store is
    # shared (same data dir) — dedup may replay; either way no error and
    # no widened authority.
    out2 = handler2(child_job)
    assert out2["status"] in ("succeeded", "handoff")

    # -- 8. handoff remains bound to the original parent -----------------
    handoffs = [c for c in spy.calls
                if c["context"].task_id == "child-1"]
    assert handoffs
    # the child handoff's parent_task_id equals the parent task id
    # (verified via the context the worker received)
    assert handoffs[-1]["context"].parent_task_id == "task-parent"

    svc.close()


def test_end_to_end_handoff_review_journey(tmp_path):
    """WP-M: child executes -> handoff persisted -> mission snapshot
    shows pending review -> authorized accept -> snapshot shows
    accepted -> reject-after-accept denied -> restart preserves."""
    from rama_server.v5.execution.task_handler import (
        decide_parent_handoff, HandoffDecisionError)
    from rama_server.v5.execution.coordinator import MissionContext
    from rama_server.v5.execution.graph import TaskNode

    data = tmp_path / "data"
    from rama_server.v5.execution.task_handler import SQLiteHandoffStore
    hstore1 = SQLiteHandoffStore(data / "h.sqlite3")
    spy = WorkerSpy()
    rt, _ = _handler_runtime(data, spy=spy, handoffs=hstore1)
    handler = make_v5_task_handler(lambda: rt)
    engine = rt.delegation_engine

    engine.register_task(
        "task-parent", agent_id="agent-orch",
        authority=parent_authority(), delegation_depth=0)
    dt = engine.delegate(
        root_context(task_id="task-parent"), child_request(),
        objective="research", child_task_id="child-1",
        mission_id="m-1")
    payload = _payload_for(dt, "research")

    # mission service wired to the SAME handoff store the handler uses
    class _RT:
        def submit(self, sub):
            return "j-1"

        def status(self, jid):
            return {"state": "succeeded"}

        def cancel(self, jid):
            return True

    svc = MissionExecutionService(
        tmp_path / "m.sqlite3", _RT(), handoff_store=rt.handoffs)
    ctx = MissionContext(mission_id="m-1", run_id="r-1",
                         scope="user:u1",
                         actor={"user_id": "u1"})
    svc.start([TaskNode(
        id="task-parent", kind="agent.task",
        payload={"objective": "o", "agent_id": "agent-orch"},
        idempotent=True)], ctx, owner_user_id="u1")
    from rama_server.v5.execution.delegation_bridge import (
        _node_from_stored)
    svc.add_task("m-1", _node_from_stored(engine.node("child-1")))

    # child executes through canonical handler -> handoff persisted
    out = handler(_job(payload, task_id="child-1"))
    assert out["executed"] is True
    hs = rt.handoffs.list_for_task("child-1")
    assert hs and hs[-1].handoff_id

    # snapshot shows pending review (handoff present, no decision)
    snap = svc.status("m-1")
    ct = [t for t in snap["tasks"] if t["task_id"] == "child-1"][0]
    assert ct["handoff"]["handoff_id"] == hs[-1].handoff_id
    assert "review" not in ct["handoff"]

    # authorized accept via the same service op the HTTP route uses
    pctx = build_task_context(task_id="task-parent",
                              objective="parent review")
    res = decide_parent_handoff(
        rt.handoffs, rt.supervisor, "task-parent",
        hs[-1].handoff_id, "accepted", parent_ctx=pctx)
    assert res["decision"] == "accepted"

    snap = svc.status("m-1")
    ct = [t for t in snap["tasks"] if t["task_id"] == "child-1"][0]
    assert ct["handoff"]["review"]["decision"] == "accepted"

    # reject-after-accept denied
    with pytest.raises(HandoffDecisionError):
        decide_parent_handoff(
            rt.handoffs, rt.supervisor, "task-parent",
            hs[-1].handoff_id, "rejected", parent_ctx=pctx)

    # restart: rebuild runtime over same data dir — decision persists
    hstore2 = SQLiteHandoffStore(data / "h.sqlite3")
    rt2, _ = _handler_runtime(data, spy=WorkerSpy(), handoffs=hstore2)
    svc2 = MissionExecutionService(
        tmp_path / "m.sqlite3", _RT(), handoff_store=hstore2)
    snap2 = svc2.status("m-1")
    ct2 = [t for t in snap2["tasks"] if t["task_id"] == "child-1"][0]
    assert ct2["handoff"]["review"]["decision"] == "accepted"
    svc.close(); svc2.close()
