"""Agent supervisor — liveness, leases, quarantine and cancel propagation.

The supervisor owns the *runtime health* view of registered agents. Where
``catalog.CatalogService`` answers "who could take work" and
``routing.select_agent`` picks a winner, the supervisor answers "is this
agent instance actually alive and behaving":

- **Agent health states** — ``REGISTERED → AVAILABLE``, with
  ``DEGRADED``/``UNHEALTHY`` driven by heartbeat/lease staleness and
  ``QUARANTINED`` driven by repeated invalid output.
- **Task run states** — per-assignment ``ASSIGNED → RUNNING →
  HANDOFF → REVIEWED`` (plus ``CANCELLED``/``FAILED``), tracked per
  ``agent_id``/``task_id`` pair.
- **Quarantine** — ``record_invalid_output`` counts consecutive bad
  outputs; at ``invalid_output_threshold`` the agent is quarantined and
  all its active tasks are cancelled through the cancel hooks. Only an
  explicit ``reinstate`` returns it to service.
- **Cancel propagation** — ``request_cancel`` marks the agent and its
  active tasks cancelled, then invokes injected ``cancel_hooks`` so the
  runtime layer (jobs, runners) can actually stop work. The supervisor
  itself never kills anything — hooks are the seam.
- **Persistence** — all state is snapshotted through an injected
  ``AgentStateStore`` protocol (``get``/``put``/``delete``/``all`` over
  plain dicts). ``InMemoryAgentStore`` is the default; a sqlite-backed
  store can be dropped in later without touching this module.

Pure-ish: no I/O beyond the injected store, no service imports, clock is
injectable for deterministic tests.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

SCHEMA_VERSION = "v5.agents.supervisor/1"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    """Normalize to an aware UTC datetime (naive input assumed UTC)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class AgentHealth(str, Enum):
    """Supervisor-owned health state of an agent *instance*."""

    REGISTERED = "registered"
    AVAILABLE = "available"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    QUARANTINED = "quarantined"


class TaskRunState(str, Enum):
    """Per-assignment run state tracked by the supervisor."""

    ASSIGNED = "assigned"
    RUNNING = "running"
    HANDOFF = "handoff"
    REVIEWED = "reviewed"
    CANCELLED = "cancelled"
    FAILED = "failed"


# Task states that still occupy the agent (count for cancel/quarantine
# sweeps and for "is this agent busy" queries).
_ACTIVE_TASK_STATES = frozenset(
    {TaskRunState.ASSIGNED, TaskRunState.RUNNING, TaskRunState.HANDOFF}
)

# Health states from which new work may be assigned.
_ASSIGNABLE_HEALTH = frozenset(
    {AgentHealth.REGISTERED, AgentHealth.AVAILABLE, AgentHealth.DEGRADED}
)


class SupervisorError(Exception):
    """Base class for supervisor failures."""


class AgentNotRegisteredError(SupervisorError):
    """Raised when operating on an unknown agent_id."""


class InvalidTransitionError(SupervisorError):
    """Raised when a state transition is not permitted."""


class AgentStateStore(Protocol):
    """Persistence seam — dict snapshots keyed by ``agent_id``.

    Implementations must be safe for the supervisor's usage pattern:
    ``put``/``delete`` are called synchronously on every mutation.
    """

    def get(self, agent_id: str) -> Mapping[str, Any] | None: ...
    def put(self, record: Mapping[str, Any]) -> None: ...
    def delete(self, agent_id: str) -> None: ...
    def all(self) -> Iterable[Mapping[str, Any]]: ...


class InMemoryAgentStore:
    """Default store — process-local dict. Swap for sqlite later."""

    def __init__(self) -> None:
        self._rows: dict[str, dict[str, Any]] = {}

    def get(self, agent_id: str) -> Mapping[str, Any] | None:
        row = self._rows.get(agent_id)
        return dict(row) if row is not None else None

    def put(self, record: Mapping[str, Any]) -> None:
        self._rows[str(record["agent_id"])] = dict(record)

    def delete(self, agent_id: str) -> None:
        self._rows.pop(agent_id, None)

    def all(self) -> Iterable[Mapping[str, Any]]:
        return [dict(r) for r in self._rows.values()]


class SQLiteAgentStore:
    """Durable SQLite implementation of :class:`AgentStateStore`.

    Stores one JSON-safe supervisor snapshot per agent. This is deliberately
    separate from SydneyJobRuntime/JobStore: it persists agent health,
    quarantine and task-assignment metadata, not executable job payloads.
    Use a dedicated path under the application's data root.

    A single connection is protected by an RLock for thread-safe synchronous
    use. Rollback-journal mode + FULL synchronous commits make each mutation durable
    before the supervisor method returns. The caller owns lifecycle and
    should call :meth:`close` during shutdown.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(
            str(path), timeout=5.0, check_same_thread=False
        )
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA journal_mode=DELETE")
        self._conn.execute("PRAGMA synchronous=FULL")
        if str(path) != ":memory:":
            os.chmod(self.path, 0o600)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS v5_agent_supervisor_state (
                agent_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("SQLiteAgentStore is closed")

    @staticmethod
    def _decode(payload: str, expected_agent_id: str | None = None) -> dict[str, Any] | None:
        try:
            value = json.loads(payload)
        except (TypeError, ValueError):
            return None
        if not isinstance(value, dict):
            return None
        agent_id = value.get("agent_id")
        if not isinstance(agent_id, str) or not agent_id.strip():
            return None
        if expected_agent_id is not None and agent_id != expected_agent_id:
            return None
        return value

    def get(self, agent_id: str) -> Mapping[str, Any] | None:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT payload FROM v5_agent_supervisor_state WHERE agent_id = ?",
                (str(agent_id),),
            ).fetchone()
            return self._decode(row[0], str(agent_id)) if row else None

    def put(self, record: Mapping[str, Any]) -> None:
        agent_id = record.get("agent_id")
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("agent record requires a non-empty agent_id")
        payload = json.dumps(
            dict(record), ensure_ascii=False, sort_keys=True,
            separators=(",", ":"),
        )
        updated_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._ensure_open()
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO v5_agent_supervisor_state(agent_id, payload, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(agent_id) DO UPDATE SET
                        payload=excluded.payload,
                        updated_at=excluded.updated_at
                    """,
                    (agent_id, payload, updated_at),
                )

    def delete(self, agent_id: str) -> None:
        with self._lock:
            self._ensure_open()
            with self._conn:
                self._conn.execute(
                    "DELETE FROM v5_agent_supervisor_state WHERE agent_id = ?",
                    (str(agent_id),),
                )

    def all(self) -> Iterable[Mapping[str, Any]]:
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(
                "SELECT agent_id, payload FROM v5_agent_supervisor_state ORDER BY agent_id"
            ).fetchall()
        records = []
        for agent_id, payload in rows:
            record = self._decode(payload, agent_id)
            if record is not None:
                records.append(record)
        return records

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True


@dataclass
class TaskAssignment:
    """One unit of work assigned to an agent."""

    task_id: str
    run_id: str | None = None
    state: TaskRunState = TaskRunState.ASSIGNED
    assigned_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime = field(default_factory=_utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "run_id": self.run_id,
            "state": self.state.value,
            "assigned_at": self.assigned_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TaskAssignment":
        return cls(
            task_id=str(data["task_id"]),
            run_id=data.get("run_id"),
            state=TaskRunState(data["state"]),
            assigned_at=_aware(datetime.fromisoformat(data["assigned_at"])),
            updated_at=_aware(datetime.fromisoformat(data["updated_at"])),
        )


@dataclass
class AgentRecord:
    """Mutable supervisor state for one agent instance.

    Serialized verbatim through ``to_dict``/``from_dict`` — the store only
    ever sees plain JSON-safe data.
    """

    agent_id: str
    profile_key: str
    health: AgentHealth = AgentHealth.REGISTERED
    registered_at: datetime = field(default_factory=_utcnow)
    last_heartbeat_at: datetime | None = None
    tasks: dict[str, TaskAssignment] = field(default_factory=dict)
    invalid_output_count: int = 0
    last_invalid_reason: str = ""
    cancel_requested: bool = False
    cancel_reason: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    # ---------------------------------------------------------- helpers

    def active_tasks(self) -> list[TaskAssignment]:
        return [
            t for t in self.tasks.values() if t.state in _ACTIVE_TASK_STATES
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "profile_key": self.profile_key,
            "health": self.health.value,
            "registered_at": self.registered_at.isoformat(),
            "last_heartbeat_at": (
                self.last_heartbeat_at.isoformat()
                if self.last_heartbeat_at
                else None
            ),
            "tasks": {k: t.to_dict() for k, t in self.tasks.items()},
            "invalid_output_count": self.invalid_output_count,
            "last_invalid_reason": self.last_invalid_reason,
            "cancel_requested": self.cancel_requested,
            "cancel_reason": self.cancel_reason,
            "metadata": dict(self.metadata),
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AgentRecord":
        tasks = {
            str(k): TaskAssignment.from_dict(v)
            for k, v in (data.get("tasks") or {}).items()
        }
        hb = data.get("last_heartbeat_at")
        return cls(
            agent_id=str(data["agent_id"]),
            profile_key=str(data["profile_key"]),
            health=AgentHealth(data["health"]),
            registered_at=_aware(
                datetime.fromisoformat(data["registered_at"])
            ),
            last_heartbeat_at=(
                _aware(datetime.fromisoformat(hb)) if hb else None
            ),
            tasks=tasks,
            invalid_output_count=int(data.get("invalid_output_count", 0)),
            last_invalid_reason=str(data.get("last_invalid_reason", "")),
            cancel_requested=bool(data.get("cancel_requested", False)),
            cancel_reason=str(data.get("cancel_reason", "")),
            metadata=dict(data.get("metadata") or {}),
            schema_version=str(
                data.get("schema_version", SCHEMA_VERSION)
            ),
        )


# Cancel hook signature: (agent_id, [task_ids], reason) -> None.
# Hooks run synchronously; exceptions propagate to the caller of
# ``request_cancel``/quarantine — a hook that cannot stop work must be
# loud, not swallowed.
CancelHook = Callable[[str, list[str], str], None]
EventSink = Callable[[str, Mapping[str, Any]], None]
Clock = Callable[[], datetime]


class AgentSupervisor:
    """Tracks agent health, task runs, quarantine and cancellation.

    Parameters
    ----------
    store:
        ``AgentStateStore`` implementation; defaults to
        ``InMemoryAgentStore``. Existing rows are loaded at construction.
    clock:
        Zero-arg callable returning the current time; injectable for
        tests. Naive datetimes are treated as UTC.
    lease_ttl_s:
        Seconds without a heartbeat after which an agent is ``DEGRADED``.
    unhealthy_after_s:
        Seconds without a heartbeat after which an agent is ``UNHEALTHY``.
        Must be >= ``lease_ttl_s``.
    invalid_output_threshold:
        Consecutive invalid outputs that trigger ``QUARANTINED``.
    event_sink:
        Optional ``(kind, payload)`` callback for observability.
    cancel_hooks:
        Optional iterable of ``CancelHook`` invoked on cancel/quarantine.
    """

    def __init__(
        self,
        store: AgentStateStore | None = None,
        *,
        clock: Clock | None = None,
        lease_ttl_s: float = 30.0,
        unhealthy_after_s: float = 90.0,
        invalid_output_threshold: int = 3,
        event_sink: EventSink | None = None,
        cancel_hooks: Iterable[CancelHook] = (),
    ) -> None:
        self._store = store if store is not None else InMemoryAgentStore()
        self._clock = clock or _utcnow
        self.lease_ttl_s = float(lease_ttl_s)
        self.unhealthy_after_s = float(unhealthy_after_s)
        if self.unhealthy_after_s < self.lease_ttl_s:
            raise ValueError(
                "unhealthy_after_s must be >= lease_ttl_s"
            )
        if invalid_output_threshold < 1:
            raise ValueError("invalid_output_threshold must be >= 1")
        self.invalid_output_threshold = int(invalid_output_threshold)
        self._event_sink = event_sink
        self._cancel_hooks: list[CancelHook] = list(cancel_hooks)
        self._records: dict[str, AgentRecord] = {}
        self._load()

    # ------------------------------------------------------------ infra

    def _now(self) -> datetime:
        return _aware(self._clock())

    def _emit(self, kind: str, **fields: Any) -> None:
        if self._event_sink is not None:
            self._event_sink(kind, fields)

    def _persist(self, agent_id: str) -> None:
        record = self._records.get(agent_id)
        if record is not None:
            self._store.put(record.to_dict())

    def _load(self) -> None:
        for row in self._store.all() or ():
            try:
                record = AgentRecord.from_dict(row)
            except (KeyError, ValueError):
                continue  # corrupt row — skip rather than crash boot
            self._records[record.agent_id] = record

    def add_cancel_hook(self, hook: CancelHook) -> None:
        self._cancel_hooks.append(hook)

    # -------------------------------------------------------- registration

    def register(
        self,
        agent_id: str,
        profile_key: str,
        **metadata: Any,
    ) -> AgentRecord:
        """Register an agent instance; idempotent-safe via error on dup."""
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("agent_id must be a non-empty string")
        agent_id = agent_id.strip()
        if not isinstance(profile_key, str) or not profile_key.strip():
            raise ValueError("profile_key must be a non-empty string")
        if agent_id in self._records:
            raise SupervisorError(f"agent already registered: {agent_id!r}")
        record = AgentRecord(
            agent_id=agent_id,
            profile_key=profile_key.strip(),
            registered_at=self._now(),
            metadata=dict(metadata),
        )
        self._records[agent_id] = record
        self._persist(agent_id)
        self._emit("agent.registered", agent_id=agent_id,
                   profile_key=record.profile_key)
        return record

    def get(self, agent_id: str) -> AgentRecord:
        """Live record (mutable — callers should treat as read-only)."""
        try:
            return self._records[agent_id.strip()]
        except KeyError as exc:
            raise AgentNotRegisteredError(
                f"agent not registered: {agent_id!r}"
            ) from exc

    def health(self, agent_id: str) -> AgentHealth:
        return self.get(agent_id).health

    def list_agents(self) -> list[AgentRecord]:
        return [self._records[k] for k in sorted(self._records)]

    # ------------------------------------------------------------ heartbeat

    def heartbeat(self, agent_id: str, at: datetime | None = None) -> AgentRecord:
        """Record a liveness signal; recovers DEGRADED/UNHEALTHY agents.

        ``REGISTERED`` agents become ``AVAILABLE`` on first heartbeat.
        ``QUARANTINED`` agents keep their state — only ``reinstate``
        returns them to service — but the heartbeat is still recorded.
        """
        record = self.get(agent_id)
        record.last_heartbeat_at = _aware(at) if at is not None else self._now()
        if record.health in (
            AgentHealth.REGISTERED,
            AgentHealth.DEGRADED,
            AgentHealth.UNHEALTHY,
        ):
            old = record.health
            record.health = AgentHealth.AVAILABLE
            self._emit("agent.health_changed", agent_id=agent_id,
                       old=old.value, new=record.health.value)
        self._persist(agent_id)
        return record

    # -------------------------------------------------------------- assign

    def assign(
        self,
        agent_id: str,
        task_id: str,
        run_id: str | None = None,
    ) -> TaskAssignment:
        """Assign ``task_id`` to an agent; task starts in ``ASSIGNED``."""
        record = self.get(agent_id)
        if record.health not in _ASSIGNABLE_HEALTH:
            raise InvalidTransitionError(
                f"cannot assign to {agent_id!r}: health is "
                f"{record.health.value}"
            )
        if record.cancel_requested:
            raise InvalidTransitionError(
                f"cannot assign to {agent_id!r}: cancel requested"
            )
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError("task_id must be a non-empty string")
        task_id = task_id.strip()
        existing = record.tasks.get(task_id)
        if existing is not None and existing.state in _ACTIVE_TASK_STATES:
            raise SupervisorError(
                f"task {task_id!r} already active on agent {agent_id!r}"
            )
        assignment = TaskAssignment(
            task_id=task_id, run_id=run_id, state=TaskRunState.ASSIGNED
        )
        record.tasks[task_id] = assignment
        self._persist(agent_id)
        self._emit("task.assigned", agent_id=agent_id, task_id=task_id,
                   run_id=run_id)
        return assignment

    def _transition_task(
        self,
        agent_id: str,
        task_id: str,
        new_state: TaskRunState,
        *,
        allowed_from: frozenset[TaskRunState] | None = None,
    ) -> TaskAssignment:
        record = self.get(agent_id)
        assignment = record.tasks.get(task_id)
        if assignment is None:
            raise SupervisorError(
                f"task {task_id!r} not assigned to agent {agent_id!r}"
            )
        if allowed_from is not None and assignment.state not in allowed_from:
            raise InvalidTransitionError(
                f"task {task_id!r} on {agent_id!r} is "
                f"{assignment.state.value}; cannot move to {new_state.value}"
            )
        old = assignment.state
        assignment.state = new_state
        assignment.updated_at = self._now()
        self._persist(agent_id)
        self._emit("task.state_changed", agent_id=agent_id, task_id=task_id,
                   old=old.value, new=new_state.value)
        return assignment

    def start_run(self, agent_id: str, task_id: str) -> TaskAssignment:
        """ASSIGNED → RUNNING."""
        return self._transition_task(
            agent_id, task_id, TaskRunState.RUNNING,
            allowed_from=frozenset({TaskRunState.ASSIGNED}),
        )

    def submit_handoff(self, agent_id: str, task_id: str) -> TaskAssignment:
        """RUNNING → HANDOFF (agent produced output awaiting review)."""
        return self._transition_task(
            agent_id, task_id, TaskRunState.HANDOFF,
            allowed_from=frozenset({TaskRunState.RUNNING}),
        )

    def mark_reviewed(self, agent_id: str, task_id: str) -> TaskAssignment:
        """HANDOFF → REVIEWED (terminal success path)."""
        return self._transition_task(
            agent_id, task_id, TaskRunState.REVIEWED,
            allowed_from=frozenset({TaskRunState.HANDOFF}),
        )

    def fail_task(self, agent_id: str, task_id: str) -> TaskAssignment:
        """Any active state → FAILED (terminal)."""
        return self._transition_task(
            agent_id, task_id, TaskRunState.FAILED,
            allowed_from=_ACTIVE_TASK_STATES,
        )

    def task_state(self, agent_id: str, task_id: str) -> TaskRunState:
        record = self.get(agent_id)
        assignment = record.tasks.get(task_id)
        if assignment is None:
            raise SupervisorError(
                f"task {task_id!r} not assigned to agent {agent_id!r}"
            )
        return assignment.state

    # -------------------------------------------------------- invalid output

    def record_invalid_output(
        self, agent_id: str, reason: str = ""
    ) -> bool:
        """Count a consecutive invalid output; quarantine at threshold.

        Returns ``True`` when this call quarantined the agent. Quarantine
        cancels all active tasks through the registered cancel hooks —
        a quarantined agent's in-flight work is presumed untrustworthy.
        """
        record = self.get(agent_id)
        record.invalid_output_count += 1
        record.last_invalid_reason = reason or ""
        self._persist(agent_id)
        if record.invalid_output_count >= self.invalid_output_threshold:
            self._quarantine(agent_id, reason=reason or "repeated invalid output")
            return True
        self._emit("agent.invalid_output", agent_id=agent_id,
                   count=record.invalid_output_count, reason=reason)
        return False

    def record_valid_output(self, agent_id: str) -> AgentRecord:
        """Reset the consecutive-invalid counter after good output."""
        record = self.get(agent_id)
        record.invalid_output_count = 0
        record.last_invalid_reason = ""
        self._persist(agent_id)
        return record

    # ------------------------------------------------------------- health

    def _heartbeat_age(self, record: AgentRecord, now: datetime) -> float | None:
        """Seconds since last heartbeat; falls back to registered_at."""
        ref = record.last_heartbeat_at or record.registered_at
        return (now - ref).total_seconds()

    def sweep(self, now: datetime | None = None) -> list[tuple[str, str, str]]:
        """Recompute health from heartbeat staleness.

        Returns ``[(agent_id, old_health, new_health)]`` for every agent
        whose state changed. ``QUARANTINED`` agents are never touched —
        quarantine is explicit, not lease-derived.
        """
        now = _aware(now) if now is not None else self._now()
        changes: list[tuple[str, str, str]] = []
        for record in self.list_agents():
            age = self._heartbeat_age(record, now)
            if age is None:
                continue
            target = self._sweep_target(record, age)
            if target is not None and target is not record.health:
                old = record.health
                record.health = target
                self._persist(record.agent_id)
                self._emit("agent.health_changed", agent_id=record.agent_id,
                           old=old.value, new=target.value, age_s=age)
                changes.append((record.agent_id, old.value, target.value))
        return changes

    def _sweep_target(
        self, record: AgentRecord, age: float
    ) -> AgentHealth | None:
        """Desired health for ``record`` given heartbeat age.

        - Never-heartbeated REGISTERED agents are left alone: they have
          not yet had a chance to check in (registration ≠ liveness).
        - Agents that *have* heartbeated (or were AVAILABLE+) degrade on
          staleness; REGISTERED agents that somehow carry a heartbeat are
          treated like any other.
        """
        if record.health is AgentHealth.QUARANTINED:
            return None
        if record.last_heartbeat_at is None:
            # Never heartbeated: REGISTERED is pre-liveness, so staleness
            # cannot degrade it — but a registration that never checks in
            # within unhealthy_after_s is presumed dead on arrival.
            if age > self.unhealthy_after_s:
                return AgentHealth.UNHEALTHY
            return None
        if age > self.unhealthy_after_s:
            return AgentHealth.UNHEALTHY
        if age > self.lease_ttl_s:
            return AgentHealth.DEGRADED
        return AgentHealth.AVAILABLE

    # ------------------------------------------------------------- cancel

    def request_cancel(
        self,
        agent_id: str,
        reason: str = "",
        task_id: str | None = None,
    ) -> list[str]:
        """Propagate cancellation to an agent (or one of its tasks).

        Marks the agent ``cancel_requested`` and every targeted active
        task ``CANCELLED``, then invokes cancel hooks with the affected
        task ids. Returns the task ids that were cancelled. Hooks receive
        ``(agent_id, task_ids, reason)``.
        """
        record = self.get(agent_id)
        record.cancel_requested = True
        record.cancel_reason = reason or ""

        targets = (
            [task_id]
            if task_id is not None
            else [t.task_id for t in record.active_tasks()]
        )

        cancelled: list[str] = []
        for tid in targets:
            assignment = record.tasks.get(tid)
            if assignment is None or assignment.state not in _ACTIVE_TASK_STATES:
                continue
            assignment.state = TaskRunState.CANCELLED
            assignment.updated_at = self._now()
            cancelled.append(tid)
        self._persist(agent_id)
        self._emit("agent.cancel_requested", agent_id=agent_id,
                   task_ids=cancelled, reason=reason)
        if cancelled:
            self._run_cancel_hooks(agent_id, cancelled, reason)
        return cancelled

    def _run_cancel_hooks(
        self, agent_id: str, task_ids: list[str], reason: str
    ) -> None:
        for hook in self._cancel_hooks:
            hook(agent_id, list(task_ids), reason)

    def clear_cancel(self, agent_id: str) -> AgentRecord:
        """Clear the cancel flag after the runtime confirms stop."""
        record = self.get(agent_id)
        record.cancel_requested = False
        record.cancel_reason = ""
        self._persist(agent_id)
        return record

    # ------------------------------------------------------------ quarantine

    def _quarantine(self, agent_id: str, reason: str) -> None:
        record = self.get(agent_id)
        old = record.health
        record.health = AgentHealth.QUARANTINED
        self._persist(agent_id)
        self._emit("agent.quarantined", agent_id=agent_id,
                   old=old.value, reason=reason)
        # In-flight work from a quarantined agent is untrusted — cancel it.
        active = [t.task_id for t in record.active_tasks()]
        if active:
            for t in record.active_tasks():
                t.state = TaskRunState.CANCELLED
                t.updated_at = self._now()
            self._persist(agent_id)
            self._run_cancel_hooks(agent_id, active, f"quarantined: {reason}")

    def reinstate(self, agent_id: str) -> AgentRecord:
        """Explicitly return a QUARANTINED agent to AVAILABLE service."""
        record = self.get(agent_id)
        if record.health is not AgentHealth.QUARANTINED:
            raise InvalidTransitionError(
                f"agent {agent_id!r} is {record.health.value}, "
                "not quarantined"
            )
        record.health = AgentHealth.AVAILABLE
        record.invalid_output_count = 0
        record.last_invalid_reason = ""
        self._persist(agent_id)
        self._emit("agent.reinstated", agent_id=agent_id)
        return record

    # ------------------------------------------------------------ snapshots

    def snapshot(self, agent_id: str) -> dict[str, Any]:
        """JSON-safe view of one agent's supervisor state."""
        return self.get(agent_id).to_dict()

    def active_task_ids(self, agent_id: str) -> list[str]:
        return [t.task_id for t in self.get(agent_id).active_tasks()]

    def remove(self, agent_id: str) -> None:
        """Drop an agent from supervision (and the store)."""
        record = self.get(agent_id)
        del self._records[agent_id.strip()]
        self._store.delete(record.agent_id)
        self._emit("agent.removed", agent_id=record.agent_id)
