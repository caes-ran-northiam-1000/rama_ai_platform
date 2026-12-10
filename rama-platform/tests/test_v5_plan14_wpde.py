"""Plan 14 WP-D/E — handoff review decisions + delegation service path."""
from __future__ import annotations

import pytest

from rama_server.v5.agents import AgentHandoff, HandoffStatus
from rama_server.v5.agents.catalog import CatalogService
from rama_server.v5.agents.context import build_task_context
from rama_server.v5.agents.delegation import DelegationRequest
from rama_server.v5.agents.delegation_engine import DelegationEngine
from rama_server.v5.agents.delegation_store_sqlite import (
    SqliteDelegationStore)
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.agents.supervisor import (
    AgentSupervisor, SQLiteAgentStore, TaskRunState)
from rama_server.v5.contracts import TaskBudget
from rama_server.v5.execution.task_handler import (
    HandoffDecisionError, InMemoryHandoffStore, SQLiteHandoffStore,
    decide_parent_handoff, review_parent_handoffs)

ORCH = AgentProfile(agent_type="orchestrator", version="1.0.0",
                    capabilities=frozenset({"plan"}),
                    tool_ids=frozenset({"search"}),
                    domains=frozenset({"legal"}),
                    max_delegation_depth=3, max_child_agents=3)
RES = AgentProfile(agent_type="researcher", version="1.0.0",
                   capabilities=frozenset({"summarize"}),
                   tool_ids=frozenset({"search"}),
                   domains=frozenset({"legal"}),
                   max_delegation_depth=1, max_child_agents=1)


def _catalog():
    c = CatalogService([(ORCH, RES)])
    c.register_agent_type("agent-orch", "orchestrator")
    c.register_agent_type("agent-b", "researcher")
    return c


def _handoff(hid="h-1", task="child-1", parent="task-parent"):
    return AgentHandoff(
        handoff_id=hid, from_agent_id="agent-b", to_agent_id="agent-orch",
        task_id=task, status=HandoffStatus.SUCCEEDED, summary="done",
        artifacts=[], evidence=[], acceptance_criteria=[],
        unresolved_criteria=[], parent_task_id=parent)


def _stack(tmp_path, store_cls=InMemoryHandoffStore):
    sup = AgentSupervisor(SQLiteAgentStore(tmp_path / "sup.sqlite3"))
    sup.register("agent-b", "researcher@1.0.0")
    sup.assign("agent-b", "child-1", run_id="r")
    sup.start_run("agent-b", "child-1")
    sup.submit_handoff("agent-b", "child-1")  # -> HANDOFF
    hs = store_cls(tmp_path / "h.sqlite3") if store_cls is SQLiteHandoffStore \
        else store_cls()
    hs.put(_handoff())
    return sup, hs


def test_accept_marks_reviewed_and_persists(tmp_path):
    sup, hs = _stack(tmp_path)
    out = decide_parent_handoff(hs, sup, "task-parent", "h-1", "accepted")
    assert out["decision"] == "accepted"
    assert sup.task_state("agent-b", "child-1") is TaskRunState.REVIEWED
    assert hs.get_review("h-1")["decision"] == "accepted"


def test_reject_persists_reason_not_reviewed(tmp_path):
    sup, hs = _stack(tmp_path)
    out = decide_parent_handoff(hs, sup, "task-parent", "h-1", "rejected",
                                reason="insufficient evidence")
    assert out["decision"] == "rejected"
    assert sup.task_state("agent-b", "child-1") is TaskRunState.HANDOFF
    assert hs.get_review("h-1")["reason"] == "insufficient evidence"


def test_duplicate_accept_idempotent(tmp_path):
    sup, hs = _stack(tmp_path)
    decide_parent_handoff(hs, sup, "task-parent", "h-1", "accepted")
    out = decide_parent_handoff(hs, sup, "task-parent", "h-1", "accepted")
    assert out["idempotent"] is True


def test_conflicting_decisions_denied(tmp_path):
    sup, hs = _stack(tmp_path)
    decide_parent_handoff(hs, sup, "task-parent", "h-1", "accepted")
    with pytest.raises(HandoffDecisionError):
        decide_parent_handoff(hs, sup, "task-parent", "h-1", "rejected")
    # and the reverse order
    sup2, hs2 = _stack(tmp_path / "b")
    decide_parent_handoff(hs2, sup2, "task-parent", "h-1", "rejected")
    with pytest.raises(HandoffDecisionError):
        decide_parent_handoff(hs2, sup2, "task-parent", "h-1", "accepted")


def test_wrong_parent_inbox_denied(tmp_path):
    sup, hs = _stack(tmp_path)
    with pytest.raises(HandoffDecisionError):
        decide_parent_handoff(hs, sup, "task-other", "h-1", "accepted")


def test_unknown_handoff_denied(tmp_path):
    sup, hs = _stack(tmp_path)
    with pytest.raises(HandoffDecisionError):
        decide_parent_handoff(hs, sup, "task-parent", "h-ghost", "accepted")


def test_sqlite_store_review_roundtrip(tmp_path):
    sup, hs = _stack(tmp_path, SQLiteHandoffStore)
    decide_parent_handoff(hs, sup, "task-parent", "h-1", "accepted")
    hs.close()
    hs2 = SQLiteHandoffStore(tmp_path / "h.sqlite3")
    assert hs2.get_review("h-1")["decision"] == "accepted"
    hs2.close()


def test_review_parent_handoffs_then_decide(tmp_path):
    """Existing review path marks REVIEWED; decide() is then idempotent
    for accept and blocks reject."""
    sup, hs = _stack(tmp_path)
    outcomes = review_parent_handoffs(hs, sup, "task-parent")
    assert outcomes and outcomes[0]["verdict"] == "accepted"
    out = decide_parent_handoff(hs, sup, "task-parent", "h-1", "accepted")
    assert out["decision"] == "accepted"
    with pytest.raises(HandoffDecisionError):
        decide_parent_handoff(hs, sup, "task-parent", "h-1", "rejected")


# ------------------------------------------------- WP-H snapshot projection


def _svc_with_handoffs(tmp_path, store):
    from rama_server.v5.execution.coordinator import MissionContext
    from rama_server.v5.execution.graph import TaskNode
    from rama_server.v5.execution.mission_service import (
        MissionExecutionService)

    class _RT:
        def submit(self, sub):
            return "job-x"

        def status(self, jid):
            return {"state": "succeeded"}

        def cancel(self, jid):
            return True

    svc = MissionExecutionService(
        tmp_path / "m.sqlite3", _RT(), handoff_store=store)
    ctx = MissionContext(mission_id="m-1", run_id="r-1",
                         scope="user:u1",
                         actor={"user_id": "u1"})
    node = TaskNode(id="child-1", kind="agent.task",
                    payload={"objective": "c", "agent_id": "agent-b",
                             "delegation": {"delegation_id": "child-1",
                                            "parent_task_id": "task-parent"}},
                    idempotent=True)
    svc.start([node], ctx, owner_user_id="u1")
    return svc


def _snap_task(svc):
    return svc.status("m-1")["tasks"][0]


def test_snapshot_no_handoff(tmp_path):
    svc = _svc_with_handoffs(tmp_path, InMemoryHandoffStore())
    assert "handoff" not in _snap_task(svc)
    svc.close()


def test_snapshot_pending_handoff(tmp_path):
    store = InMemoryHandoffStore()
    store.put(_handoff())
    svc = _svc_with_handoffs(tmp_path, store)
    h = _snap_task(svc)["handoff"]
    assert h["handoff_id"] == "h-1"
    assert h["status"] == "succeeded"
    assert "review" not in h  # pending: no decision yet
    svc.close()


def test_snapshot_accepted_handoff(tmp_path):
    store = InMemoryHandoffStore()
    store.put(_handoff())
    sup, _ = _stack(tmp_path)
    decide_parent_handoff(store, sup, "task-parent", "h-1", "accepted")
    svc = _svc_with_handoffs(tmp_path, store)
    h = _snap_task(svc)["handoff"]
    assert h["review"]["decision"] == "accepted"
    assert h["review"]["decided_at"]
    svc.close()


def test_snapshot_rejected_handoff_with_reason(tmp_path):
    store = InMemoryHandoffStore()
    store.put(_handoff())
    sup, _ = _stack(tmp_path)
    decide_parent_handoff(store, sup, "task-parent", "h-1", "rejected",
                          reason="bad evidence")
    svc = _svc_with_handoffs(tmp_path, store)
    h = _snap_task(svc)["handoff"]
    assert h["review"]["decision"] == "rejected"
    assert h["review"]["reason"] == "bad evidence"
    svc.close()


def test_snapshot_survives_store_reconstruction(tmp_path):
    store = SQLiteHandoffStore(tmp_path / "h.sqlite3")
    store.put(_handoff())
    sup = AgentSupervisor(SQLiteAgentStore(tmp_path / "sup.sqlite3"))
    sup.register("agent-b", "researcher@1.0.0")
    sup.assign("agent-b", "child-1", run_id="r")
    sup.start_run("agent-b", "child-1")
    sup.submit_handoff("agent-b", "child-1")
    decide_parent_handoff(store, sup, "task-parent", "h-1", "accepted")
    store.close()
    svc = _svc_with_handoffs(tmp_path, SQLiteHandoffStore(
        tmp_path / "h.sqlite3"))
    h = _snap_task(svc)["handoff"]
    assert h["handoff_id"] == "h-1"
    assert h["review"]["decision"] == "accepted"
    svc.close()


# ------------------------------------------- WP-K snapshot linkage races


def test_handoff_persisted_before_snapshot_read(tmp_path):
    """Handoff written to store is visible to the NEXT snapshot read —
    persistence precedes projection, never the reverse."""
    store = InMemoryHandoffStore()
    svc = _svc_with_handoffs(tmp_path, store)
    assert "handoff" not in _snap_task(svc)
    store.put(_handoff())
    h = _snap_task(svc)["handoff"]
    assert h["handoff_id"] == "h-1"
    svc.close()


def test_repeated_snapshot_reads_no_duplicate(tmp_path):
    store = InMemoryHandoffStore()
    store.put(_handoff())
    svc = _svc_with_handoffs(tmp_path, store)
    for _ in range(3):
        hs = _snap_task(svc)["handoff"]
        assert hs["handoff_id"] == "h-1"
        assert hs.get("count", 1) == 1
    svc.close()


def test_decision_visible_after_reconstruction(tmp_path):
    store = SQLiteHandoffStore(tmp_path / "h.sqlite3")
    store.put(_handoff())
    sup = AgentSupervisor(SQLiteAgentStore(tmp_path / "sup.sqlite3"))
    sup.register("agent-b", "researcher@1.0.0")
    sup.assign("agent-b", "child-1", run_id="r")
    sup.start_run("agent-b", "child-1")
    sup.submit_handoff("agent-b", "child-1")
    decide_parent_handoff(store, sup, "task-parent", "h-1", "rejected",
                          reason="race check")
    store.close()
    # fresh store instance over same file — decision survives
    svc = _svc_with_handoffs(tmp_path, SQLiteHandoffStore(
        tmp_path / "h.sqlite3"))
    h = _snap_task(svc)["handoff"]
    assert h["review"]["decision"] == "rejected"
    assert h["review"]["reason"] == "race check"
    svc.close()


def test_missing_handoff_never_reads_as_accepted(tmp_path):
    """A task with delegation but no handoff record shows NO review
    decision — absence is never projected as accepted."""
    svc = _svc_with_handoffs(tmp_path, InMemoryHandoffStore())
    t = _snap_task(svc)
    assert "handoff" not in t or "review" not in t.get("handoff", {})
    svc.close()



# ------------------------------------------------- WP-L observability


def _obs_setup(tmp_path):
    from rama_server.v5.execution.coordinator import MissionContext
    from rama_server.v5.execution.graph import TaskNode
    from rama_server.v5.execution.mission_service import (
        MissionExecutionService)
    from rama_server.v5.execution.delegation_bridge import (
        delegate_child_task)

    class _RT:
        def submit(self, sub):
            return "j-obs"

        def status(self, jid):
            return {"state": "succeeded"}

        def cancel(self, jid):
            return True

    svc = MissionExecutionService(tmp_path / "m.sqlite3", _RT())
    ctx = MissionContext(mission_id="m-1", run_id="r-1",
                         scope="user:u1",
                         actor={"user_id": "u1"})
    node = TaskNode(id="task-parent", kind="agent.task",
                    payload={"objective": "o", "agent_id": "agent-orch"},
                    idempotent=True)
    svc.start([node], ctx, owner_user_id="u1")
    catalog = _catalog()
    store = SqliteDelegationStore(tmp_path / "d.sqlite3")
    engine = DelegationEngine(catalog, store=store)
    engine.register_task(
        "task-parent", agent_id="agent-orch",
        authority=_obs_parent_auth(), delegation_depth=0)
    return svc, engine, catalog, delegate_child_task


def _obs_parent_auth():
    from rama_server.v5.agents.delegation import DelegationAuthority
    return DelegationAuthority(
        agent_id="agent-orch", agent_type="orchestrator",
        capabilities=frozenset({"plan", "summarize"}),
        tool_ids=frozenset({"search"}),
        domains=frozenset({"legal"}),
        max_delegation_depth=3, max_child_agents=3,
        budget=TaskBudget(max_steps=50, max_duration_seconds=600,
                          max_cost=2.0))


def _obs_ctx():
    return build_task_context(
        task_id="task-parent", objective="o",
        permitted_tool_ids={"search"},
        budget=TaskBudget(max_steps=50, max_duration_seconds=600,
                          max_cost=2.0))


def _obs_req():
    from rama_server.v5.agents.delegation import DelegationRequest
    return DelegationRequest(
        child_agent_id="agent-b", child_agent_type="researcher",
        capabilities=frozenset({"summarize"}),
        tool_ids=frozenset({"search"}), domains=frozenset({"legal"}),
        max_delegation_depth=1, max_child_agents=1,
        budget=TaskBudget(max_steps=10, max_duration_seconds=60,
                          max_cost=0.5), reason="r")


def _obs_delegate(fn, svc, engine, events, **kw):
    args = dict(mission_id="m-1", parent_context=_obs_ctx(),
                request=_obs_req(), objective="obj",
                child_task_id="child-1", event_sink=events.append)
    args.update(kw)
    return fn(svc, engine, **args)


def test_delegation_created_and_reconciled_events(tmp_path):
    events = []
    svc, engine, catalog, fn = _obs_setup(tmp_path)
    _obs_delegate(fn, svc, engine, events)
    _obs_delegate(fn, svc, engine, events)  # exact retry
    def _ev(name):
        return [e for e in events
                if e.payload.get("delegation_event") == name]
    assert _ev("v5.delegation.created"), [e.payload for e in events]
    assert _ev("v5.delegation.retry_reconciled")
    assert all(e.kind == "delegation" for e in events)
    e = _ev("v5.delegation.created")[0]
    assert e.mission_id == "m-1"
    assert e.payload["parent_task_id"] == "task-parent"
    assert e.payload["child_agent_id"] == "agent-b"
    svc.close()
    engine._store.close()


def test_delegation_conflict_and_denied_events(tmp_path):
    events = []
    svc, engine, catalog, fn = _obs_setup(tmp_path)
    _obs_delegate(fn, svc, engine, events)
    with pytest.raises(Exception):
        _obs_delegate(fn, svc, engine, events,
                      objective="different objective")
    def _ev(name):
        return [e for e in events
                if e.payload.get("delegation_event") == name]
    assert _ev("v5.delegation.retry_conflict")
    # denied: request exceeding parent authority
    with pytest.raises(Exception):
        _obs_delegate(fn, svc, engine, events,
                      child_task_id="child-2",
                      request=_obs_req().__class__(
                          **{**_obs_req().__dict__,
                             "tool_ids": frozenset({"search", "write"})}))
    assert _ev("v5.delegation.denied")
    svc.close()
    engine._store.close()


def test_event_sink_failure_does_not_break_delegation(tmp_path):
    def bad_sink(ev):
        raise RuntimeError("sink down")
    svc, engine, catalog, fn = _obs_setup(tmp_path)
    delegated, snap = _obs_delegate(fn, svc, engine, [],
                                    event_sink=bad_sink)
    assert delegated is not None
    svc.close()
    engine._store.close()
