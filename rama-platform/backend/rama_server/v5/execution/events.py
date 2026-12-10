"""Normalized task-event projection for V5 execution — pure dataclass.

:class:`TaskEvent` is the single event shape every executor/runtime adapter
emits: it carries the full provenance tuple (mission / task / run / trace /
actor / scope) plus a normalized ``kind`` so downstream consumers (audit,
UI streams, replay) never parse runtime-specific payloads.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

SCHEMA_VERSION = "v5.events/1"

# Canonical event kinds — keep this list closed so projections stay
# normalized; runtime-specific verbs map onto these.
EVENT_KINDS: frozenset[str] = frozenset({
    "submitted", "started", "progress", "checkpoint",
    "succeeded", "failed", "retry_scheduled", "cancelled",
    # Plan 14 delegation lifecycle (payload["delegation_event"] carries
    # the specific fact; kind stays within the normalized vocabulary)
    "delegation",
})


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class TaskEvent:
    """One normalized lifecycle/progress event for a task attempt.

    ``kind`` must be one of :data:`EVENT_KINDS`. ``scope`` is the
    idempotency/tenant scope the event belongs to (matches the scope used
    for request fingerprints). ``payload`` is an optional opaque detail bag.
    """
    kind: str
    mission_id: str
    task_id: str
    run_id: str
    scope: str
    actor: str = "system"
    trace_id: str = ""
    attempt: int = 0
    failure_class: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION
    emitted_at: datetime = field(default_factory=_utcnow)

    def __post_init__(self) -> None:
        if self.kind not in EVENT_KINDS:
            raise ValueError(
                f"unknown event kind '{self.kind}'; "
                f"expected one of {sorted(EVENT_KINDS)}")
        for name in ("mission_id", "task_id", "run_id", "scope"):
            if not getattr(self, name):
                raise ValueError(f"TaskEvent.{name} must be non-empty")
        if self.attempt < 0:
            raise ValueError("attempt must be >= 0")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": self.kind,
            "mission_id": self.mission_id,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "actor": self.actor,
            "scope": self.scope,
            "attempt": self.attempt,
            "failure_class": self.failure_class,
            "payload": dict(self.payload),
            "emitted_at": self.emitted_at.isoformat(),
        }
