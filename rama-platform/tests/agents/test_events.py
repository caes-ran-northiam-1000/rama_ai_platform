"""Agent event projection tests — normalized correlation spine."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from rama_server.v5.agents.events import (
    AgentEventProjection,
    normalize_agent_event,
)
from rama_server.v5.contracts import DomainEvent, EventKind, ResourceScope


def test_project_domain_event_with_full_correlation():
    ev = DomainEvent(
        id="evt-1",
        kind=EventKind.TASK_STARTED,
        actor_id="agent-7",
        trace_id="trace-1",
        payload={
            "parent_task_id": "task-parent",
            "child_task_id": "task-child",
            "task_id": "task-child",
            "run_id": "run-3",
            "agent_id": "agent-7",
            "scope": {"owner_id": "u1", "visibility": "private"},
        },
    )
    p = normalize_agent_event(ev)
    assert isinstance(p, AgentEventProjection)
    assert p.event_id == "evt-1"
    assert p.kind == "task.started"
    assert p.task_id == "task-child"
    assert p.parent_task_id == "task-parent"
    assert p.child_task_id == "task-child"
    assert p.run_id == "run-3"
    assert p.agent_id == "agent-7"
    assert p.actor_id == "agent-7"
    assert p.trace_id == "trace-1"
    assert p.scope is not None and p.scope.owner_id == "u1"


def test_project_raw_mapping():
    p = normalize_agent_event(
        {
            "id": "evt-2",
            "kind": "agent.delegation_granted",
            "at": datetime(2026, 1, 1, tzinfo=timezone.utc),
            "parent_task_id": "tp",
            "child_task_id": "tc",
            "run_id": "r1",
            "trace_id": "tr",
            "actor_id": "sys",
            "scope": ResourceScope(owner_id="u2"),
        }
    )
    assert p.event_id == "evt-2"
    assert p.kind == "agent.delegation_granted"
    assert p.parent_task_id == "tp"
    assert p.scope.owner_id == "u2"


def test_domain_event_subject_fallback_for_task_id():
    from rama_server.v5.contracts import ResourceRef, ResourceType

    subject = ResourceRef(
        type=ResourceType.TASK, id="task-9", scope=ResourceScope()
    )
    ev = DomainEvent(id="e3", kind=EventKind.TASK_PROGRESS, subject=subject)
    p = normalize_agent_event(ev)
    assert p.task_id == "task-9"


def test_missing_id_rejected():
    with pytest.raises(ValueError, match="event id"):
        normalize_agent_event({"kind": "agent.x"})


def test_missing_kind_rejected():
    with pytest.raises(ValueError, match="kind"):
        normalize_agent_event({"id": "e1"})


def test_bad_type_rejected():
    with pytest.raises(TypeError):
        normalize_agent_event("not-an-event")  # type: ignore[arg-type]


def test_minimal_event_projection():
    p = normalize_agent_event({"id": "e4", "kind": "agent.ping"})
    assert p.task_id is None
    assert p.parent_task_id is None
    assert p.scope is None
    assert p.payload == {}
