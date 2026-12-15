"""DelegationEngine tests — runtime delegation, tree caps, circular denial."""
from __future__ import annotations

import pytest

import rama_server.v5.agents.delegation_engine as engine_mod
from rama_server.v5.agents.catalog import CatalogService
from rama_server.v5.agents.context import build_task_context
from rama_server.v5.agents.delegation import (
    DelegationAuthority,
    DelegationDenied,
    DelegationRequest,
)
from rama_server.v5.agents.delegation_engine import (
    DelegationEngine,
    DuplicateTaskError,
    UnknownParentTaskError,
)
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.contracts import TaskBudget


ORCH = AgentProfile(
    agent_type="orchestrator",
    version="1.0.0",
    capabilities=frozenset({"plan", "summarize", "verify", "special"}),
    tool_ids=frozenset({"search", "read", "write"}),
    domains=frozenset({"legal", "finance"}),
    max_delegation_depth=3,
    max_child_agents=3,
)

RESEARCHER = AgentProfile(
    agent_type="researcher",
    version="1.0.0",
    capabilities=frozenset({"summarize"}),
    tool_ids=frozenset({"search"}),
    domains=frozenset({"legal"}),
    max_delegation_depth=2,
    max_child_agents=2,
)

ANALYST = AgentProfile(
    agent_type="analyst",
    version="1.0.0",
    capabilities=frozenset({"verify"}),
    tool_ids=frozenset({"read"}),
    domains=frozenset({"finance"}),
    max_delegation_depth=0,
    max_child_agents=0,
)


def make_catalog() -> CatalogService:
    catalog = CatalogService([(ORCH, RESEARCHER, ANALYST)])
    catalog.register_agent_type("agent-orch", "orchestrator")
    catalog.register_agent_type("agent-a", "orchestrator")
    catalog.register_agent_type("agent-b", "researcher")
    catalog.register_agent_type("agent-c", "analyst")
    return catalog


def parent_authority(**kw) -> DelegationAuthority:
    base = dict(
        agent_id="agent-orch",
        agent_type="orchestrator",
        capabilities=frozenset({"plan", "summarize", "verify", "special"}),
        tool_ids=frozenset({"search", "read", "write"}),
        domains=frozenset({"legal", "finance"}),
        max_delegation_depth=3,
        max_child_agents=3,
        budget=TaskBudget(max_steps=100, max_duration_seconds=3600,
                          max_cost=5.0),
    )
    base.update(kw)
    return DelegationAuthority(**base)


def child_request(agent_id="agent-b", agent_type="researcher", **kw) -> DelegationRequest:
    base = dict(
        child_agent_id=agent_id,
        child_agent_type=agent_type,
        capabilities=frozenset({"summarize"}),
        tool_ids=frozenset({"search"}),
        domains=frozenset({"legal"}),
        max_delegation_depth=1,
        max_child_agents=1,
        budget=TaskBudget(max_steps=40, max_duration_seconds=1800,
                          max_cost=2.0),
        reason="need research pass",
    )
    base.update(kw)
    return DelegationRequest(**base)


@pytest.fixture
def engine() -> DelegationEngine:
    return DelegationEngine(make_catalog())


def root_context(task_id="task-root"):
    return build_task_context(
        task_id=task_id,
        objective="orchestrate the work",
        permitted_tool_ids={"search", "read", "write"},
        budget=TaskBudget(max_steps=100, max_duration_seconds=3600,
                          max_cost=5.0),
        trace_id="trace-1",
        correlation_id="corr-1",
    )


def register_root(engine: DelegationEngine, task_id="task-root", **kw):
    engine.register_task(
        task_id,
        agent_id="agent-orch",
        authority=parent_authority(**kw),
        delegation_depth=0,
    )
    return root_context(task_id)


# --------------------------------------------------------------- happy path


def test_valid_delegation_returns_narrowed_child(engine):
    ctx = register_root(engine)
    granted = engine.delegate(
        ctx,
        child_request(),
        objective="research the claim",
        child_task_id="task-child-1",
    )

    assert granted.spec.child_task_id == "task-child-1"
    assert granted.spec.parent_task_id == "task-root"
    assert granted.spec.agent_id == "agent-b"
    assert granted.spec.agent_profile_key == "researcher@1.0.0"
    assert granted.spec.delegation_depth == 1
    assert granted.spec.authority.agent_id == "agent-b"
    assert granted.spec.authority.capabilities == frozenset({"summarize"})

    child_ctx = granted.context
    assert child_ctx.task_id == "task-child-1"
    assert child_ctx.parent_task_id == "task-root"
    assert child_ctx.delegation_depth == 1
    assert child_ctx.agent_profile_key == "researcher@1.0.0"
    assert child_ctx.objective == "research the claim"
    assert child_ctx.permitted_tool_ids == frozenset({"search"})
    assert child_ctx.budget.max_steps == 40
    # correlation spine propagates
    assert child_ctx.trace_id == "trace-1"
    assert child_ctx.correlation_id == "corr-1"

    # tree edge recorded
    root = engine.node("task-root")
    assert root.children == ("task-child-1",)
    child = engine.node("task-child-1")
    assert child.parent_task_id == "task-root"
    assert child.agent_id == "agent-b"
    assert engine.ancestors("task-child-1")[0].task_id == "task-root"


def test_child_inherits_parent_resources_by_default(engine):
    from rama_server.v5.contracts import ResourceRef, ResourceScope

    scope = ResourceScope(owner_id="u1")
    ref = ResourceRef(type="document", id="doc-1", scope=scope)
    ctx = build_task_context(
        task_id="task-root",
        objective="work",
        authorized_resources=[ref],
        permitted_tool_ids={"search"},
    )
    engine.register_task(
        "task-root", agent_id="agent-orch",
        authority=parent_authority(budget=None),
    )
    granted = engine.delegate(ctx, child_request(
        budget=TaskBudget(max_steps=10)))
    assert granted.context.authorized_resources == (ref,)


def test_resource_outside_parent_denied(engine):
    from rama_server.v5.contracts import ResourceRef, ResourceScope

    scope = ResourceScope(owner_id="u1")
    outside = ResourceRef(type="document", id="other", scope=scope)
    ctx = register_root(engine, budget=None)
    with pytest.raises(DelegationDenied) as ei:
        engine.delegate(
            ctx, child_request(budget=TaskBudget(max_steps=10)),
            authorized_resources=[outside],
        )
    assert any("authorized_resources" in r for r in ei.value.reasons)


def test_unknown_parent_task_denied(engine):
    with pytest.raises(UnknownParentTaskError):
        engine.delegate(root_context(), child_request())


def test_auto_register_parent_via_authority(engine):
    ctx = root_context()
    granted = engine.delegate(
        ctx, child_request(),
        child_task_id="t-child",
        authority=parent_authority(),
    )
    assert granted.spec.child_task_id == "t-child"
    assert engine.node("task-root") is not None


def test_duplicate_child_task_id_denied(engine):
    ctx = register_root(engine)
    engine.delegate(ctx, child_request(), child_task_id="dup")
    with pytest.raises(DuplicateTaskError):
        engine.delegate(ctx, child_request(child_agent_id="agent-c", child_agent_type="analyst",
            capabilities=frozenset({"verify"}),
            tool_ids=frozenset({"read"}),
            domains=frozenset({"finance"}),
            max_delegation_depth=0, max_child_agents=0,
            budget=TaskBudget(max_steps=5, max_duration_seconds=60,
                              max_cost=0.5)), child_task_id="dup")


# ------------------------------------------------------------- circular


def test_circular_delegation_denied(engine):
    ctx = register_root(engine)
    # root (agent-orch) -> agent-b
    child = engine.delegate(ctx, child_request(), child_task_id="t-b")
    # agent-b -> agent-orch would close the cycle
    with pytest.raises(DelegationDenied) as ei:
        engine.delegate(
            child.context,
            child_request(
                agent_id="agent-orch", agent_type="orchestrator",
                capabilities=frozenset({"summarize"}),
                tool_ids=frozenset({"search"}),
                domains=frozenset({"legal"}),
                max_delegation_depth=0, max_child_agents=0,
                budget=TaskBudget(max_steps=5, max_duration_seconds=60,
                                  max_cost=0.5),
            ),
        )
    assert any("circular" in r for r in ei.value.reasons)


def test_self_delegation_denied(engine):
    ctx = register_root(engine)
    with pytest.raises(DelegationDenied) as ei:
        engine.delegate(
            ctx,
            child_request(agent_id="agent-orch", agent_type="orchestrator"),
        )
    assert any("self-delegation" in r for r in ei.value.reasons)


# ------------------------------------------------------------ caps/budget


def test_engine_max_depth_cap(engine):
    shallow = DelegationEngine(make_catalog(), max_depth=1)
    ctx = register_root(shallow)
    child = shallow.delegate(ctx, child_request(), child_task_id="t-b")
    # child is at depth 1; grandchild would be depth 2 > max_depth 1.
    # agent-b's authority allows depth 1 further, but engine cap stops it.
    with pytest.raises(DelegationDenied) as ei:
        shallow.delegate(
            child.context,
            child_request(
                agent_id="agent-c", agent_type="analyst",
                capabilities=frozenset(), tool_ids=frozenset(),
                domains=frozenset(), max_delegation_depth=0,
                max_child_agents=0,
                budget=TaskBudget(max_steps=5, max_duration_seconds=60,
                                  max_cost=0.5),
            ),
        )
    assert any("max_depth" in r for r in ei.value.reasons)


def test_authority_depth_exhaustion(engine):
    # parent may delegate but children get max_delegation_depth=0 → leaf.
    ctx = register_root(engine)
    child = engine.delegate(
        ctx,
        child_request(max_delegation_depth=0, max_child_agents=0), child_task_id="t-b",
    )
    with pytest.raises(DelegationDenied) as ei:
        engine.delegate(
            child.context,
            child_request(
                agent_id="agent-c", agent_type="analyst",
                capabilities=frozenset({"verify"}),
                tool_ids=frozenset({"read"}),
                domains=frozenset({"finance"}),
                max_delegation_depth=0, max_child_agents=0,
                budget=TaskBudget(max_steps=5, max_duration_seconds=60,
                                  max_cost=0.5),
            ),
        )
    assert any("depth" in r or "quota" in r for r in ei.value.reasons)


def test_fanout_quota_exhaustion(engine):
    # parent max_child_agents=3 → 3 children max, 4th denied.
    # Budget is sized so only the fan-out quota can bind.
    ctx = register_root(
        engine,
        budget=TaskBudget(max_steps=1000, max_duration_seconds=100000,
                          max_cost=100.0),
    )
    for i in range(3):
        engine.delegate(
            ctx,
            child_request(), child_task_id=f"t-{i}",
        )
    with pytest.raises(DelegationDenied) as ei:
        engine.delegate(ctx, child_request(), child_task_id="t-3")
    assert any("quota" in r for r in ei.value.reasons)


def test_engine_max_fanout_cap(engine):
    tight = DelegationEngine(make_catalog(), max_fanout=1)
    ctx = register_root(tight)
    tight.delegate(ctx, child_request(), child_task_id="t-0")
    with pytest.raises(DelegationDenied) as ei:
        tight.delegate(ctx, child_request(), child_task_id="t-1")
    assert any("max_fanout" in r for r in ei.value.reasons)


def test_budget_consumption_enforced(engine):
    ctx = register_root(engine)  # max_steps=100
    engine.delegate(
        ctx,
        child_request(budget=TaskBudget(max_steps=60,
                                        max_duration_seconds=1800,
                                        max_cost=2.0)), child_task_id="t-0",
    )
    # remaining steps = 40; a 50-step child must be denied.
    with pytest.raises(DelegationDenied) as ei:
        engine.delegate(
            ctx,
            child_request(budget=TaskBudget(max_steps=50,
                                            max_duration_seconds=900,
                                            max_cost=1.0)), child_task_id="t-1",
        )
    assert any("exceeds parent" in r for r in ei.value.reasons)
    # but a 40-step child fits exactly.
    ok = engine.delegate(
        ctx,
        child_request(budget=TaskBudget(max_steps=40,
                                        max_duration_seconds=900,
                                        max_cost=1.0)), child_task_id="t-2",
    )
    assert ok.spec.child_task_id == "t-2"


# ------------------------------------------------------- privilege checks


def test_capability_escalation_denied(engine):
    ctx = register_root(engine)
    with pytest.raises(DelegationDenied) as ei:
        engine.delegate(
            ctx,
            child_request(capabilities=frozenset({"summarize", "admin"})),
        )
    assert any("capabilities exceed parent" in r for r in ei.value.reasons)


def test_tool_escalation_denied(engine):
    ctx = register_root(engine)
    with pytest.raises(DelegationDenied) as ei:
        engine.delegate(
            ctx,
            child_request(tool_ids=frozenset({"search", "shell"})),
        )
    assert any("tools exceed parent" in r for r in ei.value.reasons)


def test_profile_escalation_denied(engine):
    # 'special' is inside the PARENT authority but not in the researcher
    # profile — the child profile binding must still deny it.
    ctx = register_root(engine)
    with pytest.raises(DelegationDenied) as ei:
        engine.delegate(
            ctx,
            child_request(capabilities=frozenset({"special"})),
        )
    assert any("exceed profile" in r for r in ei.value.reasons)


def test_unknown_child_agent_type_denied(engine):
    ctx = register_root(engine)
    with pytest.raises(Exception) as ei:
        engine.delegate(
            ctx, child_request(agent_type="nonexistent"),
        )
    assert "nonexistent" in str(ei.value)


def test_child_context_rejects_secret_parameters(engine):
    ctx = register_root(engine)
    with pytest.raises(ValueError):
        engine.delegate(
            ctx, child_request(), parameters={"api_key": "sk-123"},
        )


# ----------------------------------------------------------------- events


def test_granted_and_denied_events_emitted(engine, monkeypatch):
    calls = []

    def fake_emit(target, **kwargs):
        calls.append(kwargs)
        return "evt-1"

    monkeypatch.setattr(engine_mod, "emit_event", fake_emit)
    eng = DelegationEngine(make_catalog(), event_target=object())
    ctx = register_root(eng)

    eng.delegate(ctx, child_request(), child_task_id="t-ok")
    with pytest.raises(DelegationDenied):
        eng.delegate(ctx, child_request(capabilities=frozenset({"admin"})), child_task_id="t-bad")

    kinds = [c["event_type"] for c in calls]
    assert "v5.agent_delegation.granted" in kinds
    assert "v5.agent_delegation.denied" in kinds
    granted = next(c for c in calls
                   if c["event_type"] == "v5.agent_delegation.granted")
    assert granted["object_id"] == "t-ok"
    assert granted["payload"]["child_agent_id"] == "agent-b"
    denied = next(c for c in calls
                  if c["event_type"] == "v5.agent_delegation.denied")
    assert denied["payload"]["reasons"]


def test_no_events_without_target(engine, monkeypatch):
    calls = []
    monkeypatch.setattr(engine_mod, "emit_event",
                        lambda *a, **k: calls.append(k) or "x")
    ctx = register_root(engine)  # engine fixture has event_target=None
    engine.delegate(ctx, child_request(), child_task_id="t-quiet")
    assert calls == []


def test_sqlite_backed_engine_persists_parent_child_edge_across_restart(tmp_path):
    from rama_server.v5.agents.delegation_store_sqlite import SqliteDelegationStore

    db = tmp_path / "delegation-graph.sqlite3"
    store = SqliteDelegationStore(db)
    first = DelegationEngine(make_catalog(), store=store)
    ctx = register_root(first)
    first.delegate(ctx, child_request(), child_task_id="durable-child")
    store.close()

    reopened = SqliteDelegationStore(db)
    recovered = DelegationEngine(make_catalog(), store=reopened)
    assert recovered.node("task-root").children == ("durable-child",)
    assert recovered.node("durable-child").parent_task_id == "task-root"
    assert recovered.children("task-root")[0].task_id == "durable-child"
    reopened.close()
