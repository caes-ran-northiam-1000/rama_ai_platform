"""Agent supervisor tests — health, leases, quarantine, cancel hooks."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from rama_server.v5.agents.supervisor import (
    AgentHealth,
    AgentNotRegisteredError,
    AgentSupervisor,
    InMemoryAgentStore,
    InvalidTransitionError,
    SupervisorError,
    TaskRunState,
)

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


class FakeClock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def make_supervisor(**kw) -> tuple[AgentSupervisor, FakeClock]:
    clock = FakeClock()
    kw.setdefault("lease_ttl_s", 30.0)
    kw.setdefault("unhealthy_after_s", 90.0)
    kw.setdefault("invalid_output_threshold", 3)
    sup = AgentSupervisor(clock=clock, **kw)
    return sup, clock


# ---------------------------------------------------------- registration

def test_register_creates_registered_record():
    sup, _ = make_supervisor()
    rec = sup.register("a1", "researcher@1.0.0", region="eu")
    assert rec.health is AgentHealth.REGISTERED
    assert sup.health("a1") is AgentHealth.REGISTERED
    assert sup.get("a1").metadata["region"] == "eu"


def test_register_duplicate_rejected():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    with pytest.raises(SupervisorError):
        sup.register("a1", "validator@1.0.0")


def test_get_unknown_agent():
    sup, _ = make_supervisor()
    with pytest.raises(AgentNotRegisteredError):
        sup.get("ghost")


# ------------------------------------------------------------ heartbeat

def test_heartbeat_marks_available():
    sup, clock = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    assert sup.health("a1") is AgentHealth.AVAILABLE
    assert sup.get("a1").last_heartbeat_at == clock.now


def test_heartbeat_with_explicit_time():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1", at=T0 - timedelta(seconds=5))
    assert sup.get("a1").last_heartbeat_at == T0 - timedelta(seconds=5)


# --------------------------------------------------------------- sweep

def test_sweep_degrades_stale_agent():
    sup, clock = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    clock.advance(31)  # > lease_ttl, < unhealthy_after
    changes = sup.sweep()
    assert changes == [("a1", "available", "degraded")]
    assert sup.health("a1") is AgentHealth.DEGRADED


def test_sweep_marks_unhealthy():
    sup, clock = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    clock.advance(91)
    changes = sup.sweep()
    assert changes == [("a1", "available", "unhealthy")]
    assert sup.health("a1") is AgentHealth.UNHEALTHY


def test_sweep_recovers_via_heartbeat():
    sup, clock = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    clock.advance(120)
    sup.sweep()
    assert sup.health("a1") is AgentHealth.UNHEALTHY
    sup.heartbeat("a1")
    assert sup.health("a1") is AgentHealth.AVAILABLE


def test_sweep_leaves_fresh_registered_alone():
    sup, clock = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    clock.advance(10)
    assert sup.sweep() == []
    assert sup.health("a1") is AgentHealth.REGISTERED


def test_sweep_dead_on_arrival_registered():
    sup, clock = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    clock.advance(120)  # never heartbeated, past unhealthy_after
    changes = sup.sweep()
    assert changes == [("a1", "registered", "unhealthy")]


def test_sweep_never_touches_quarantined():
    sup, clock = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    for _ in range(3):
        sup.record_invalid_output("a1", "bad")
    assert sup.health("a1") is AgentHealth.QUARANTINED
    clock.advance(1000)
    assert sup.sweep() == []
    assert sup.health("a1") is AgentHealth.QUARANTINED


def test_sweep_accepts_explicit_now():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    later = T0 + timedelta(seconds=200)
    changes = sup.sweep(now=later)
    assert changes == [("a1", "available", "unhealthy")]


# ---------------------------------------------------------------- assign

def test_assign_and_task_lifecycle():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    a = sup.assign("a1", "task-1", run_id="run-1")
    assert a.state is TaskRunState.ASSIGNED
    sup.start_run("a1", "task-1")
    assert sup.task_state("a1", "task-1") is TaskRunState.RUNNING
    sup.submit_handoff("a1", "task-1")
    assert sup.task_state("a1", "task-1") is TaskRunState.HANDOFF
    sup.mark_reviewed("a1", "task-1")
    assert sup.task_state("a1", "task-1") is TaskRunState.REVIEWED


def test_assign_blocked_when_unhealthy_or_quarantined():
    sup, clock = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    clock.advance(200)
    sup.sweep()
    with pytest.raises(InvalidTransitionError):
        sup.assign("a1", "task-x")

    sup2, _ = make_supervisor()
    sup2.register("a2", "researcher@1.0.0")
    sup2.heartbeat("a2")
    for _ in range(3):
        sup2.record_invalid_output("a2")
    with pytest.raises(InvalidTransitionError):
        sup2.assign("a2", "task-x")


def test_assign_rejects_duplicate_active_task():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    sup.assign("a1", "t1")
    with pytest.raises(SupervisorError):
        sup.assign("a1", "t1")
    # After terminal state the task_id may be reused.
    sup.start_run("a1", "t1")
    sup.fail_task("a1", "t1")
    sup.assign("a1", "t1")


def test_invalid_task_transitions():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    sup.assign("a1", "t1")
    with pytest.raises(InvalidTransitionError):
        sup.submit_handoff("a1", "t1")  # must RUNNING first
    with pytest.raises(SupervisorError):
        sup.task_state("a1", "nope")


# -------------------------------------------------------- invalid output

def test_quarantine_on_repeated_invalid_output():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    assert sup.record_invalid_output("a1", "x") is False
    assert sup.record_invalid_output("a1", "y") is False
    assert sup.health("a1") is AgentHealth.AVAILABLE
    assert sup.record_invalid_output("a1", "z") is True
    assert sup.health("a1") is AgentHealth.QUARANTINED
    assert sup.get("a1").invalid_output_count == 3
    assert sup.get("a1").last_invalid_reason == "z"


def test_valid_output_resets_counter():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    sup.record_invalid_output("a1")
    sup.record_invalid_output("a1")
    sup.record_valid_output("a1")
    assert sup.get("a1").invalid_output_count == 0
    assert sup.record_invalid_output("a1") is False
    assert sup.record_invalid_output("a1") is False


def test_quarantine_cancels_active_tasks_and_calls_hooks():
    calls = []
    sup, _ = make_supervisor(cancel_hooks=[lambda a, t, r: calls.append((a, t, r))])
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    sup.assign("a1", "t1")
    sup.start_run("a1", "t1")
    sup.assign("a1", "t2")
    sup.record_invalid_output("a1", "bad")
    sup.record_invalid_output("a1", "bad")
    sup.record_invalid_output("a1", "bad")
    assert calls == [("a1", ["t1", "t2"], "quarantined: bad")]
    assert sup.task_state("a1", "t1") is TaskRunState.CANCELLED
    assert sup.task_state("a1", "t2") is TaskRunState.CANCELLED


def test_reinstate_returns_to_available():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    for _ in range(3):
        sup.record_invalid_output("a1")
    sup.reinstate("a1")
    assert sup.health("a1") is AgentHealth.AVAILABLE
    assert sup.get("a1").invalid_output_count == 0
    # Reinstate on non-quarantined agent is an error.
    with pytest.raises(InvalidTransitionError):
        sup.reinstate("a1")


def test_heartbeat_does_not_clear_quarantine():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    for _ in range(3):
        sup.record_invalid_output("a1")
    sup.heartbeat("a1")
    assert sup.health("a1") is AgentHealth.QUARANTINED


# ---------------------------------------------------------------- cancel

def test_request_cancel_marks_tasks_and_calls_hooks():
    calls = []
    sup, _ = make_supervisor(cancel_hooks=[lambda a, t, r: calls.append((a, t, r))])
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    sup.assign("a1", "t1")
    sup.start_run("a1", "t1")
    sup.assign("a1", "t2")
    cancelled = sup.request_cancel("a1", reason="user abort")
    assert sorted(cancelled) == ["t1", "t2"]
    assert calls == [("a1", ["t1", "t2"], "user abort")]
    assert sup.get("a1").cancel_requested is True
    assert sup.task_state("a1", "t1") is TaskRunState.CANCELLED


def test_request_cancel_single_task():
    calls = []
    sup, _ = make_supervisor(cancel_hooks=[lambda a, t, r: calls.append((a, t, r))])
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    sup.assign("a1", "t1")
    sup.assign("a1", "t2")
    cancelled = sup.request_cancel("a1", task_id="t1")
    assert cancelled == ["t1"]
    assert sup.task_state("a1", "t2") is TaskRunState.ASSIGNED


def test_clear_cancel():
    sup, _ = make_supervisor()
    sup.register("a1", "researcher@1.0.0")
    sup.request_cancel("a1", reason="stop")
    sup.clear_cancel("a1")
    assert sup.get("a1").cancel_requested is False
    # Assignable again.
    sup.assign("a1", "t1")


def test_cancel_hook_exceptions_propagate():
    def boom(agent_id, task_ids, reason):
        raise RuntimeError("cannot stop")

    sup, _ = make_supervisor(cancel_hooks=[boom])
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    sup.assign("a1", "t1")
    with pytest.raises(RuntimeError):
        sup.request_cancel("a1")


# ------------------------------------------------------------- persistence

def test_state_survives_store_roundtrip():
    store = InMemoryAgentStore()
    clock = FakeClock()
    sup = AgentSupervisor(store=store, clock=clock)
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    sup.assign("a1", "t1")
    sup.start_run("a1", "t1")

    # New supervisor over the same store sees identical state.
    sup2 = AgentSupervisor(store=store, clock=clock)
    rec = sup2.get("a1")
    assert rec.health is AgentHealth.AVAILABLE
    assert rec.tasks["t1"].state is TaskRunState.RUNNING


def test_corrupt_store_rows_are_skipped():
    store = InMemoryAgentStore()
    store.put({"agent_id": "bad", "profile_key": "x"})  # missing fields
    store.put({"agent_id": "ok", "profile_key": "p@1",
               "health": "available",
               "registered_at": T0.isoformat()})
    sup = AgentSupervisor(store=store, clock=FakeClock())
    assert [r.agent_id for r in sup.list_agents()] == ["ok"]


def test_remove_drops_record_and_store_row():
    store = InMemoryAgentStore()
    sup = AgentSupervisor(store=store, clock=FakeClock())
    sup.register("a1", "researcher@1.0.0")
    sup.remove("a1")
    assert sup.list_agents() == []
    assert store.get("a1") is None


# --------------------------------------------------------------- events

def test_event_sink_receives_transitions():
    events = []
    sup = AgentSupervisor(
        clock=FakeClock(), event_sink=lambda k, p: events.append((k, p))
    )
    sup.register("a1", "researcher@1.0.0")
    sup.heartbeat("a1")
    sup.assign("a1", "t1")
    kinds = [k for k, _ in events]
    assert "agent.registered" in kinds
    assert "agent.health_changed" in kinds
    assert "task.assigned" in kinds


def test_constructor_validation():
    with pytest.raises(ValueError):
        AgentSupervisor(unhealthy_after_s=10, lease_ttl_s=30)
    with pytest.raises(ValueError):
        AgentSupervisor(invalid_output_threshold=0)
