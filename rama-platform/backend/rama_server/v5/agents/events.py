"""Normalized agent event projection.

Every agent-runtime signal (delegation granted, child progress, handoff
submitted, route decision, cancellation) is projected into ONE flat shape
so downstream consumers (activity log, mission timeline, audit) never have
to know which subsystem emitted it.

``AgentEventProjection`` carries the correlation spine of agent work:

- ``parent_task_id`` / ``child_task_id`` — delegation edge (either may be
  ``None`` for root tasks or non-delegation events),
- ``task_id`` — the task the event is *about*,
- ``run_id`` — the agent run instance,
- ``trace_id`` — end-to-end trace correlation,
- ``actor_id`` — who/what caused the event (agent id, user id, or
  ``"system"``),
- ``scope`` — the ``ResourceScope`` the event is confined to,
- ``kind`` — normalized dotted kind (``agent.*`` namespace).

``normalize_agent_event`` accepts either a ``contracts.DomainEvent`` or a
plain mapping and returns a projection. Unknown/missing required fields
raise ``ValueError`` — projection never silently drops identity.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, UTC
from typing import Any
from collections.abc import Mapping

from ..contracts import DomainEvent, ResourceScope

SCHEMA_VERSION = "v5.agents.events/1"

# Keys recognized when extracting agent correlation fields from an event
# payload (checked in order; first non-empty wins).
_PARENT_KEYS = ("parent_task_id", "parentTaskId", "parent")
_CHILD_KEYS = ("child_task_id", "childTaskId", "child")
_TASK_KEYS = ("task_id", "taskId")
_RUN_KEYS = ("run_id", "runId", "agent_run_id")
_AGENT_KEYS = ("agent_id", "agentId", "from_agent_id", "to_agent_id")
_TRACE_KEYS = ("trace_id", "traceId")
_ACTOR_KEYS = ("actor_id", "actorId")
_SCOPE_KEYS = ("scope",)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _first(payload: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = payload.get(key)
        if value is not None and value != "":
            return value
    return None


def _as_scope(value: Any) -> ResourceScope | None:
    if value is None:
        return None
    if isinstance(value, ResourceScope):
        return value
    if isinstance(value, Mapping):
        return ResourceScope(**dict(value))
    raise ValueError(f"scope must be a ResourceScope or mapping, got {type(value)}")


@dataclass(frozen=True)
class AgentEventProjection:
    """Flat, normalized view of one agent-runtime event."""

    event_id: str
    kind: str
    at: datetime
    task_id: str | None = None
    parent_task_id: str | None = None
    child_task_id: str | None = None
    run_id: str | None = None
    agent_id: str | None = None
    trace_id: str | None = None
    actor_id: str | None = None
    scope: ResourceScope | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION


def normalize_agent_event(
    source: DomainEvent | Mapping[str, Any],
) -> AgentEventProjection:
    """Project ``source`` into an ``AgentEventProjection``.

    Accepts a ``contracts.DomainEvent`` (fields lifted from ``payload``)
    or a raw mapping with at least ``event_id``/``id`` and ``kind``.
    """
    if isinstance(source, DomainEvent):
        event_id = source.id
        kind = source.kind.value
        at = source.at
        actor_id = source.actor_id
        trace_id = source.trace_id
        payload: Mapping[str, Any] = source.payload or {}
        # DomainEvent.subject may carry the scope indirectly; agent events
        # are expected to place an explicit "scope" in the payload.
        scope_value = payload.get("scope")
    elif isinstance(source, Mapping):
        event_id = source.get("event_id") or source.get("id")
        kind = source.get("kind")
        at = source.get("at") or _utcnow()
        actor_id = source.get("actor_id")
        trace_id = source.get("trace_id")
        payload = dict(source.get("payload") or {})
        # Top-level correlation keys are also honored for raw mappings;
        # explicit payload values win over top-level duplicates.
        merged = {**source, **payload}
        scope_value = _first(merged, _SCOPE_KEYS)
        if actor_id is None:
            actor_id = _first(merged, _ACTOR_KEYS)
        if trace_id is None:
            trace_id = _first(merged, _TRACE_KEYS)
    else:
        raise TypeError(
            "source must be a contracts.DomainEvent or a mapping"
        )

    if not event_id or not str(event_id).strip():
        raise ValueError("agent event requires a non-empty event id")
    if not kind or not str(kind).strip():
        raise ValueError("agent event requires a non-empty kind")
    # Kinds are kept verbatim (contract EventKind values like
    # "task.succeeded" or caller-defined "agent.*" kinds) — the projection
    # stays faithful to the source rather than rewriting namespaces.

    if isinstance(source, DomainEvent):
        corr: Mapping[str, Any] = payload
    else:
        corr = merged  # top-level keys + payload overlay (payload wins)

    task_id = _first(corr, _TASK_KEYS)
    # For DomainEvent, fall back to subject id when no explicit task_id.
    if task_id is None and isinstance(source, DomainEvent) and source.subject:
        task_id = source.subject.id

    parent_task_id = _first(corr, _PARENT_KEYS)
    child_task_id = _first(corr, _CHILD_KEYS)
    run_id = _first(corr, _RUN_KEYS)
    agent_id = _first(corr, _AGENT_KEYS)
    if trace_id is None:
        trace_id = _first(corr, _TRACE_KEYS)
    if actor_id is None:
        actor_id = _first(corr, _ACTOR_KEYS)

    return AgentEventProjection(
        event_id=str(event_id).strip(),
        kind=str(kind).strip(),
        at=at if isinstance(at, datetime) else _utcnow(),
        task_id=str(task_id).strip() if task_id else None,
        parent_task_id=(
            str(parent_task_id).strip() if parent_task_id else None
        ),
        child_task_id=(
            str(child_task_id).strip() if child_task_id else None
        ),
        run_id=str(run_id).strip() if run_id else None,
        agent_id=str(agent_id).strip() if agent_id else None,
        trace_id=str(trace_id).strip() if trace_id else None,
        actor_id=str(actor_id).strip() if actor_id else None,
        scope=_as_scope(scope_value),
        payload=dict(payload),
    )
