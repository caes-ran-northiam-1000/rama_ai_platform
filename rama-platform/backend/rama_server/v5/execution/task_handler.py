"""``v5.task`` worker handler — executes ``SydneyJobAdapter`` jobs for real.

Wave-4 of MA Part-3/Part-4: :class:`~.job_adapter.SydneyJobAdapter` already
enqueues validated ``v5.job_payload/1`` payloads under the ``"v5.task"``
kind, but until now NO worker handler was registered for that kind — jobs
sat ``queued`` forever (or failed with ``no handler``). This module is the
missing worker half:

- :func:`make_v5_task_handler` builds a ``(payload, ctx=None) -> Mapping``
  handler compatible with ``SydneyJobRuntime.handlers`` / ``WorkerPool``
  (same convention as ``v5.research.jobs.make_handler`` /
  ``v5.intake.jobs.make_handler``). It rehydrates the serialized
  :class:`~.coordinator.TaskSubmission` fields, resolves the agent through
  the catalog, checks supervisor liveness/cancellation, builds the
  least-privilege :class:`~..agents.context.AgentTaskContext`, runs the
  :class:`~..agents.worker.AgentWorkerAdapter`, persists the resulting
  ``AgentHandoff`` through an injected store, emits normalized
  :class:`~.events.TaskEvent`s and returns a truthful result dict.
- :func:`register_handler` is the lazy-registration pattern mirrored from
  ``routers/v4_research.py::_ensure_job_handler`` / ``v5.intake.jobs.
  register_handler``: patch ``jobs.handlers`` AND the live ``WorkerPool``
  copies (``pool.handlers`` / ``pool._takes_ctx``), starting the pool when
  the runtime was built after lifespan.
- :func:`build_v5_agent_runtime` is the composition root used by
  ``app.py``/``sydney.jobs_runtime`` when the ``v5.agent_runtime`` flag is
  on: catalog (default profiles) + supervisor (sqlite-backed) + worker
  adapter + handoff store, all under ``data_root``.

Payload contract (written by ``SydneyJobAdapter._job_payload``)::

    {"schema": "v5.job_payload/1", "adapter": "v5.job_adapter/1",
     "mission_id", "run_id", "scope", "task_id", "task_kind",
     "fingerprint", "idempotent", "max_attempts", "dependencies",
     "task_payload": {...}, "task_metadata": {...}}

Agent tasks (``task_kind == "agent.task"``) additionally require
``task_payload.agent_id`` and ``task_payload.objective`` (or ``prompt``).
Optional ``task_payload`` keys: ``parent_task_id``, ``to_agent_id``,
``permitted_tool_ids``, ``parameters``, ``delegation_depth``, ``budget``,
``authorized_resources``, ``trace_id``. ``task_metadata.trace_id`` is also
honored. Unknown ``task_kind`` values fail loudly — the multiplexed kind
must never silently no-op.

Cancellation honesty:

- A job-level ``JobContext`` cancel raises ``JobCancelled`` before/after
  the run (worker pool marks the job ``cancelled``, never ``failed``).
- A supervisor-side cancelled task (``TaskRunState.CANCELLED``) or an
  agent with ``cancel_requested`` returns ``{"status": "cancelled",
  "executed": False}`` WITHOUT running the implementation — a truthful
  no-op, not a fabricated success.
- A task already in ``HANDOFF``/``REVIEWED`` replays its persisted handoff
  status (``deduplicated: True``) so at-least-once redelivery is safe.

Known gaps (honest, not faked)
------------------------------
- **No per-principal tool binding yet**: the worker's ``ToolGateway`` port
  is whatever the runtime was built with (``None`` by default → tool calls
  raise ``WorkerError``). ``v5.tools.real_tools.build_tool_gateway`` exists
  but binds a ``ToolCaller`` per principal; job payloads do not yet carry a
  principal, so tool-using implementations need a later WP.
- **``attempt`` is always 0** in emitted events: ``JobStore.claim`` owns
  the attempt counter and the handler is not handed the job row.
"""
from __future__ import annotations

from ...data_paths import store_path
import json
import logging
import sqlite3
import threading
from dataclasses import asdict, replace
from datetime import datetime, UTC
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Protocol
from collections.abc import Callable, Iterable, Mapping

from ..agents.catalog import CatalogService
from ..agents.context import build_task_context
from ..agents.default_profiles import DEFAULT_PROFILES
from ..agents.handoff import (
    AgentHandoff,
    ArtifactRef,
    EvidenceRef,
    HandoffStatus,
)
from ..agents.supervisor import (
    AgentHealth,
    AgentNotRegisteredError,
    AgentSupervisor,
    InMemoryAgentStore,
    SQLiteAgentStore,
    TaskRunState,
)
from ..agents.worker import AgentCancelled, AgentWorkerAdapter
from ..contracts import ResourceRef, TaskBudget
from ...sydney.platform_hardening.sydney_workers import JobCancelled
from .checkpoints import InMemoryCheckpointStore, SQLiteCheckpointStore
from .events import TaskEvent
from .idempotency import canonical_json, request_fingerprint
from .job_adapter import DEFAULT_JOB_KIND, JOB_PAYLOAD_SCHEMA

log = logging.getLogger(__name__)

SCHEMA_VERSION = "v5.task_handler/1"
V5_TASK_JOB_KIND = DEFAULT_JOB_KIND  # "v5.task"
AGENT_TASK_KIND = "agent.task"

#: Health states from which the supervisor may assign new work (mirrors
#: ``supervisor._ASSIGNABLE_HEALTH`` — kept local to avoid importing a
#: private name).
_ASSIGNABLE_HEALTH = frozenset(
    {AgentHealth.REGISTERED, AgentHealth.AVAILABLE, AgentHealth.DEGRADED}
)


class V5TaskError(Exception):
    """Base class for ``v5.task`` handler failures."""


class TaskPayloadError(V5TaskError, ValueError):
    """The job payload is not a valid ``v5.job_payload/1`` agent task."""


class AgentNotRunnableError(V5TaskError):
    """The resolved agent cannot take work right now (health/cancel)."""


# ------------------------------------------------------------ handoff store


class HandoffStore(Protocol):
    """Persistence seam for produced ``AgentHandoff`` objects.

    Implementations must be safe for worker-thread use (the job pool calls
    ``put`` from whichever thread claimed the job).
    """

    def put(self, handoff: AgentHandoff) -> None: ...
    def get(self, handoff_id: str) -> AgentHandoff | None: ...
    def list_for_task(self, task_id: str) -> list[AgentHandoff]: ...
    def list_for_parent(self, parent_task_id: str) -> list[AgentHandoff]: ...


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _handoff_to_dict(handoff: AgentHandoff) -> dict[str, Any]:
    return {
        "handoff_id": handoff.handoff_id,
        "from_agent_id": handoff.from_agent_id,
        "to_agent_id": handoff.to_agent_id,
        "task_id": handoff.task_id,
        "status": handoff.status.value,
        "summary": handoff.summary,
        "artifacts": [asdict(a) for a in handoff.artifacts],
        "evidence": [asdict(e) for e in handoff.evidence],
        "acceptance_criteria": list(handoff.acceptance_criteria),
        "unresolved_criteria": list(handoff.unresolved_criteria),
        "approval_ref": handoff.approval_ref,
        "parent_task_id": handoff.parent_task_id,
        "trace_id": handoff.trace_id,
        "created_at": handoff.created_at.isoformat(),
        "schema_version": handoff.schema_version,
    }


def _handoff_from_dict(data: Mapping[str, Any]) -> AgentHandoff:
    created = data.get("created_at")
    kwargs: dict[str, Any] = {
        "handoff_id": str(data["handoff_id"]),
        "from_agent_id": str(data["from_agent_id"]),
        "to_agent_id": str(data["to_agent_id"]),
        "task_id": str(data["task_id"]),
        "status": HandoffStatus(str(data["status"])),
        "summary": str(data.get("summary") or ""),
        "artifacts": tuple(
            ArtifactRef(**dict(a)) for a in (data.get("artifacts") or ())),
        "evidence": tuple(
            EvidenceRef(**dict(e)) for e in (data.get("evidence") or ())),
        "acceptance_criteria": tuple(
            str(c) for c in (data.get("acceptance_criteria") or ())),
        "unresolved_criteria": tuple(
            str(c) for c in (data.get("unresolved_criteria") or ())),
        "approval_ref": data.get("approval_ref"),
        "parent_task_id": data.get("parent_task_id"),
        "trace_id": data.get("trace_id"),
        "schema_version": str(data.get("schema_version") or ""),
    }
    if created:
        kwargs["created_at"] = datetime.fromisoformat(str(created))
    return AgentHandoff(**kwargs)


class InMemoryHandoffStore:
    """Default process-local store — swap for sqlite in production."""

    def __init__(self) -> None:
        self._rows: dict[str, dict[str, Any]] = {}
        self._reviews: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def put(self, handoff: AgentHandoff) -> None:
        with self._lock:
            self._rows[handoff.handoff_id] = _handoff_to_dict(handoff)

    def get(self, handoff_id: str) -> AgentHandoff | None:
        with self._lock:
            row = self._rows.get(handoff_id)
        return _handoff_from_dict(row) if row is not None else None

    def list_for_task(self, task_id: str) -> list[AgentHandoff]:
        with self._lock:
            rows = [r for r in self._rows.values()
                    if r.get("task_id") == task_id]
        rows.sort(key=lambda r: str(r.get("created_at") or ""))
        return [_handoff_from_dict(r) for r in rows]

    def list_for_parent(self, parent_task_id: str) -> list[AgentHandoff]:
        """Parent inbox: handoffs whose ``parent_task_id`` matches."""
        with self._lock:
            rows = [r for r in self._rows.values()
                    if r.get("parent_task_id") == parent_task_id]
        rows.sort(key=lambda r: str(r.get("created_at") or ""))
        return [_handoff_from_dict(r) for r in rows]

    # -- parent review decisions (Plan 14 WP-E) -------------------------

    def get_review(self, handoff_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._reviews.get(str(handoff_id))
            return dict(row) if row is not None else None

    def put_review(self, handoff_id: str, *, decision: str,
                   reason: str | None = None) -> None:
        with self._lock:
            self._reviews[str(handoff_id)] = {
                "handoff_id": str(handoff_id),
                "decision": str(decision),
                "reason": reason,
                "decided_at": _utcnow().isoformat(),
            }


class SQLiteHandoffStore:
    """Durable handoff store — one JSON payload per ``handoff_id``.

    Same conventions as ``SQLiteAgentStore``: dedicated file under the
    data root, RLock-serialized connection safe across worker threads,
    caller owns :meth:`close`.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(
            str(path), timeout=5.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA journal_mode=DELETE")
        self._conn.execute("PRAGMA synchronous=FULL")
        if str(path) != ":memory:":
            import os
            os.chmod(self.path, 0o600)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS v5_agent_handoffs (
                handoff_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                from_agent_id TEXT NOT NULL,
                status TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_v5_handoffs_task "
            "ON v5_agent_handoffs(task_id)")
        # Additive migration: parent inbox column for databases created
        # before P0.5 (PRAGMA-guarded, idempotent).
        cols = {r[1] for r in self._conn.execute(
            "PRAGMA table_info(v5_agent_handoffs)")}
        if "parent_task_id" not in cols:
            self._conn.execute(
                "ALTER TABLE v5_agent_handoffs "
                "ADD COLUMN parent_task_id TEXT")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_v5_handoffs_parent "
                "ON v5_agent_handoffs(parent_task_id)")
        # Additive migration: durable parent review decisions
        # (Plan 14 WP-E) — accept/reject is a separate lifecycle fact
        # from handoff production and child completion.
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS v5_handoff_reviews (
                handoff_id TEXT PRIMARY KEY,
                decision TEXT NOT NULL,
                reason TEXT,
                decided_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("SQLiteHandoffStore is closed")

    def put(self, handoff: AgentHandoff) -> None:
        payload = json.dumps(_handoff_to_dict(handoff), ensure_ascii=False,
                             sort_keys=True, separators=(",", ":"))
        with self._lock:
            self._ensure_open()
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO v5_agent_handoffs
                        (handoff_id, task_id, from_agent_id, status,
                         payload, created_at, parent_task_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(handoff_id) DO UPDATE SET
                        task_id=excluded.task_id,
                        from_agent_id=excluded.from_agent_id,
                        status=excluded.status,
                        payload=excluded.payload,
                        created_at=excluded.created_at,
                        parent_task_id=excluded.parent_task_id
                    """,
                    (handoff.handoff_id, handoff.task_id,
                     handoff.from_agent_id, handoff.status.value,
                     payload, handoff.created_at.isoformat(),
                     handoff.parent_task_id),
                )

    def _decode(self, row: Any) -> AgentHandoff | None:
        try:
            return _handoff_from_dict(json.loads(row["payload"]))
        except (TypeError, ValueError, KeyError):
            return None

    def get(self, handoff_id: str) -> AgentHandoff | None:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT payload FROM v5_agent_handoffs WHERE handoff_id = ?",
                (str(handoff_id),),
            ).fetchone()
            return self._decode(row) if row else None

    def list_for_task(self, task_id: str) -> list[AgentHandoff]:
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(
                "SELECT payload FROM v5_agent_handoffs WHERE task_id = ? "
                "ORDER BY created_at, handoff_id",
                (str(task_id),),
            ).fetchall()
        out = []
        for row in rows:
            handoff = self._decode(row)
            if handoff is not None:
                out.append(handoff)
        return out

    def list_for_parent(self, parent_task_id: str) -> list[AgentHandoff]:
        """Parent inbox: handoffs bound to ``parent_task_id``."""
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(
                "SELECT payload FROM v5_agent_handoffs "
                "WHERE parent_task_id = ? "
                "ORDER BY created_at, handoff_id",
                (str(parent_task_id),),
            ).fetchall()
        out = []
        for row in rows:
            handoff = self._decode(row)
            if handoff is not None:
                out.append(handoff)
        return out

    # -- parent review decisions (Plan 14 WP-E) -------------------------

    def get_review(self, handoff_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT handoff_id, decision, reason, decided_at "
                "FROM v5_handoff_reviews WHERE handoff_id = ?",
                (str(handoff_id),),
            ).fetchone()
        return dict(row) if row is not None else None

    def put_review(self, handoff_id: str, *, decision: str,
                   reason: str | None = None) -> None:
        with self._lock:
            self._ensure_open()
            with self._conn:
                self._conn.execute(
                    "INSERT INTO v5_handoff_reviews "
                    "(handoff_id, decision, reason, decided_at) "
                    "VALUES (?,?,?,?) "
                    "ON CONFLICT(handoff_id) DO UPDATE SET "
                    "decision=excluded.decision, "
                    "reason=excluded.reason, "
                    "decided_at=excluded.decided_at",
                    (str(handoff_id), str(decision), reason,
                     _utcnow().isoformat()),
                )

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True


# ------------------------------------------------------------- payload parse


def _require_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TaskPayloadError(f"v5.task payload requires {name}")
    return value.strip()


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise TaskPayloadError("optional string fields must be non-empty str")
    return value.strip()


def _str_list(value: Any, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise TaskPayloadError(f"{name} must be a list of strings")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise TaskPayloadError(f"{name} entries must be non-empty strings")
        out.append(item.strip())
    return tuple(out)


def _resources(value: Any) -> tuple[ResourceRef, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise TaskPayloadError(
            "authorized_resources must be a list of ResourceRef/dict")
    out: list[ResourceRef] = []
    for item in value:
        if isinstance(item, ResourceRef):
            out.append(item)
        elif isinstance(item, Mapping):
            try:
                out.append(ResourceRef.model_validate(dict(item)))
            except Exception as exc:  # noqa: BLE001 - pydantic ValidationError
                raise TaskPayloadError(
                    f"invalid authorized_resources entry: {exc}") from exc
        else:
            raise TaskPayloadError(
                "authorized_resources entries must be ResourceRef or dict")
    return tuple(out)


def _budget(value: Any) -> TaskBudget | None:
    if value is None:
        return None
    if isinstance(value, TaskBudget):
        return value
    if not isinstance(value, Mapping):
        raise TaskPayloadError("budget must be a TaskBudget or dict")
    try:
        return TaskBudget.model_validate(dict(value))
    except Exception as exc:  # noqa: BLE001
        raise TaskPayloadError(f"invalid budget: {exc}") from exc


def _depth(value: Any) -> int:
    if value is None:
        return 0
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise TaskPayloadError("delegation_depth must be a non-negative int")
    return value


def _parameters(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TaskPayloadError("parameters must be a dict")
    # AgentTaskContext.__post_init__ rejects secret/history keys loudly.
    return dict(value)


def parse_job_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a ``v5.job_payload/1`` row and extract handler fields.

    Returns a plain dict; raises :class:`TaskPayloadError` on any contract
    violation (bad schema, missing ids, non-dict task payloads, unsupported
    ``task_kind``).
    """
    if not isinstance(payload, Mapping):
        raise TaskPayloadError("job payload must be a mapping")
    schema = payload.get("schema")
    if schema != JOB_PAYLOAD_SCHEMA:
        raise TaskPayloadError(
            f"unsupported v5 task payload schema: {schema!r} "
            f"(expected {JOB_PAYLOAD_SCHEMA!r})")
    task_kind = _require_str(payload.get("task_kind"), "task_kind")
    if task_kind != AGENT_TASK_KIND:
        raise TaskPayloadError(
            f"unsupported v5 task_kind {task_kind!r}; "
            f"this handler executes {AGENT_TASK_KIND!r} only")

    task_payload = payload.get("task_payload")
    if task_payload is None:
        task_payload = {}
    if not isinstance(task_payload, Mapping):
        raise TaskPayloadError("task_payload must be a dict")
    task_metadata = payload.get("task_metadata")
    if task_metadata is None:
        task_metadata = {}
    if not isinstance(task_metadata, Mapping):
        raise TaskPayloadError("task_metadata must be a dict")

    agent_id = _require_str(
        task_payload.get("agent_id") or task_metadata.get("agent_id"),
        "task_payload.agent_id")
    objective = (
        _opt_str(task_payload.get("objective"))
        or _opt_str(task_payload.get("prompt"))
        or _opt_str(task_metadata.get("objective"))
    )
    if objective is None:
        raise TaskPayloadError(
            "agent tasks require task_payload.objective (or prompt)")

    return {
        "mission_id": _require_str(payload.get("mission_id"), "mission_id"),
        "run_id": _require_str(payload.get("run_id"), "run_id"),
        "scope": _require_str(payload.get("scope"), "scope"),
        "task_id": _require_str(payload.get("task_id"), "task_id"),
        "task_kind": task_kind,
        "fingerprint": _opt_str(payload.get("fingerprint")),
        "agent_id": agent_id,
        "objective": objective,
        "parent_task_id": (
            _opt_str(task_payload.get("parent_task_id"))
            or _opt_str(task_metadata.get("parent_task_id"))),
        "to_agent_id": _opt_str(task_payload.get("to_agent_id")),
        "permitted_tool_ids": _str_list(
            task_payload.get("permitted_tool_ids"), "permitted_tool_ids"),
        "parameters": _parameters(task_payload.get("parameters")),
        "delegation_depth": _depth(task_payload.get("delegation_depth")),
        "budget": _budget(task_payload.get("budget")),
        "authorized_resources": _resources(
            task_payload.get("authorized_resources")),
        "trace_id": (
            _opt_str(task_metadata.get("trace_id"))
            or _opt_str(task_payload.get("trace_id"))),
        # Trusted actor: top-level adapter-written field only. Anything
        # inside task_payload/task_metadata is caller-controlled and is
        # deliberately NOT consulted for identity.
        "actor": payload.get("actor"),
    }


# -------------------------------------------------------------- runtime glue


def _get(runtime: Any, name: str) -> Any:
    """Attribute-or-mapping lookup on the resolved agent runtime."""
    if isinstance(runtime, Mapping):
        return runtime.get(name)
    return getattr(runtime, name, None)


def _resolve_runtime(runtime_resolver: Any) -> Any:
    """Resolve the agent runtime — callable factories are invoked per job
    (they may cache internally); plain objects/mappings pass through."""
    if callable(runtime_resolver) and not isinstance(
            runtime_resolver, (Mapping, type)):
        return runtime_resolver()
    return runtime_resolver


def _principal_from_actor(actor: Any) -> Any:
    """Reconstruct a principal-like binding from the trusted ``actor``.

    ``actor`` is the adapter-written top-level payload field carrying the
    server-side ``MissionContext.actor`` (typically a ``Principal.
    actor_json()`` mapping). Only mappings with a non-empty ``user_id``
    are accepted — strings (e.g. the ``"system"`` default), missing or
    malformed actors all yield ``None`` so execution stays on the
    no-tool/denied boundary. Never reads task_payload/task_metadata.
    """
    if not isinstance(actor, Mapping):
        return None
    user_id = actor.get("user_id")
    if not isinstance(user_id, str) or not user_id.strip():
        return None
    return actor


def _raise_if_cancelled(ctx: Any) -> None:
    fn = getattr(ctx, "raise_if_cancelled", None)
    if callable(fn):
        fn()


class _JobCancelToken:
    """Adapt a ``JobContext`` to the worker ``CancelToken`` protocol."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx

    def cancelled(self) -> bool:
        fn = getattr(self._ctx, "is_cancelled", None)
        return bool(fn()) if callable(fn) else False


# -------------------------------------------------------- durable checkpoints
#
# Checkpoint safe points (bounded, no secrets):
#   * ``dispatched``  — after all validation gates pass, BEFORE
#     ``worker.run``: the durable record that this exact input fingerprint
#     began execution.
#   * ``completed``   — after the ``AgentHandoff`` is persisted, BEFORE the
#     job result is returned (persist-before-ack): the durable record that
#     execution produced ``handoff_id``.
# Cancelled/dedup-replay paths write nothing — no new execution happened.
# ``state`` carries only phase/ids/status; task parameters and any
# secret-looking keys are rejected by the store itself.


def _checkpoint_owner(actor: Any) -> str | None:
    """Owner binding for checkpoint rows — same derivation the mission
    service uses (``MissionExecutionService._actor_user_id``)."""
    if isinstance(actor, Mapping):
        uid = actor.get("user_id")
        return str(uid) if uid else None
    if isinstance(actor, str) and actor.strip():
        return actor.strip()
    return None


def _task_input_fingerprint(parsed: Mapping[str, Any]) -> str:
    """Fingerprint binding the checkpoint to this exact task input.

    Mission-dispatched jobs carry the scope-bound submission fingerprint
    (``TaskSubmission.fingerprint``) — used verbatim so the mission
    service's resume validation compares like with like. Fingerprint-less
    payloads get a deterministic fallback over the identity fields.
    """
    fp = parsed.get("fingerprint")
    if fp:
        return str(fp)
    return request_fingerprint(parsed["scope"], {
        "mission_id": parsed["mission_id"],
        "run_id": parsed["run_id"],
        "task_id": parsed["task_id"],
        "task_kind": parsed["task_kind"],
        "agent_id": parsed["agent_id"],
        "objective": parsed["objective"],
    })


def _persist_checkpoint(runtime: Any, parsed: Mapping[str, Any],
                        *, phase: str,
                        extra_state: Mapping[str, Any] | None = None
                        ) -> None:
    """Append a durable checkpoint; failures fail the job loudly.

    A runtime without a ``checkpoints`` store (legacy/test compositions)
    skips silently — checkpointing is additive durability, not a new
    execution precondition. Once a store IS configured, a failed write
    raises :class:`V5TaskError` so the job is never acked without its
    durable record.
    """
    store = _get(runtime, "checkpoints")
    append = getattr(store, "append", None) if store is not None else None
    if not callable(append):
        return
    state: dict[str, Any] = {"phase": phase, "agent_id": parsed["agent_id"]}
    if extra_state:
        state.update(extra_state)
    try:
        append(
            scope=parsed["scope"],
            mission_id=parsed["mission_id"],
            task_id=parsed["task_id"],
            run_id=parsed["run_id"],
            input_fingerprint=_task_input_fingerprint(parsed),
            state=state,
            metadata={"source": SCHEMA_VERSION, "phase": phase},
            owner=_checkpoint_owner(parsed.get("actor")),
        )
    except V5TaskError:
        raise
    except Exception as exc:  # noqa: BLE001 - store/IO/validation
        raise V5TaskError(
            f"checkpoint persist failed at phase {phase!r}: "
            f"{type(exc).__name__}: {exc}") from exc


def _emit(runtime: Any, kind: str, parsed: Mapping[str, Any], *,
          attempt: int = 0, failure_class: str = "",
          payload: Mapping[str, Any] | None = None) -> None:
    """Best-effort normalized TaskEvent emission via ``runtime.on_event``."""
    sink = _get(runtime, "on_event") or _get(runtime, "event_sink")
    if not callable(sink):
        return
    try:
        sink(TaskEvent(
            kind=kind,
            mission_id=parsed["mission_id"],
            task_id=parsed["task_id"],
            run_id=parsed["run_id"],
            scope=parsed["scope"],
            actor="v5.task_handler",
            trace_id=parsed.get("trace_id") or "",
            attempt=attempt,
            failure_class=failure_class,
            payload=dict(payload or {}),
        ))
    except Exception:  # noqa: BLE001 - telemetry must not fail the job
        log.debug("v5.task event emit failed", exc_info=True)


def _result_base(parsed: Mapping[str, Any], agent_id: str,
                 profile_key: str | None) -> dict[str, Any]:
    return {
        "job_kind": V5_TASK_JOB_KIND,
        "schema": SCHEMA_VERSION,
        "mission_id": parsed["mission_id"],
        "run_id": parsed["run_id"],
        "scope": parsed["scope"],
        "task_id": parsed["task_id"],
        "task_kind": parsed["task_kind"],
        "agent_id": agent_id,
        "agent_profile_key": profile_key,
    }


def _cancelled_result(parsed: Mapping[str, Any], agent_id: str,
                      profile_key: str | None, reason: str) -> dict[str, Any]:
    out = _result_base(parsed, agent_id, profile_key)
    out.update({
        "status": "cancelled",
        "executed": False,
        "reason": reason,
    })
    return out


def _canon(v: Any) -> Any:
    """Canonical form for grant comparison — sorted sets, model dumps."""
    if isinstance(v, (set, frozenset, tuple, list)):
        return sorted(_canon(x) for x in v)
    if isinstance(v, Mapping):
        return {str(k): _canon(v[k]) for k in sorted(v)}
    if hasattr(v, "model_dump"):
        return _canon(v.model_dump())
    return v


def _budget_eq(a: Any, b: Any) -> bool:
    da = a.model_dump() if hasattr(a, "model_dump") else (dict(a) if isinstance(a, Mapping) else None)
    db = b.model_dump() if hasattr(b, "model_dump") else (dict(b) if isinstance(b, Mapping) else None)
    return _canon(da) == _canon(db)


def _resource_key(resource: Any) -> str:
    """Order-insensitive canonical key for one ResourceRef/dict."""
    form = (resource.model_dump(mode="json")
            if hasattr(resource, "model_dump")
            else dict(resource))
    return canonical_json(form)


def _parameters_eq(a: Any, b: Any) -> bool:
    """Canonical equality for task parameters (nested mapping order is
    irrelevant; unencodable values fail closed as a mismatch)."""
    try:
        return canonical_json(dict(a or {})) == canonical_json(
            dict(b or {}))
    except Exception:  # noqa: BLE001 - unencodable -> cannot verify
        return False


def _resources_eq(a: Any, b: Any) -> bool:
    """Canonical equality for authorized-resource collections — order
    is not semantically meaningful, content is."""
    return sorted(_resource_key(r) for r in (a or ())) == sorted(
        _resource_key(r) for r in (b or ()))


def _delegation_node(engine: Any, task_id: str) -> Any:
    """Resolve the persisted DelegationNode, failing closed on any
    store/record corruption (malformed records must reject, never be
    silently trusted or bypassed)."""
    try:
        return engine.node(task_id)
    except Exception as exc:  # noqa: BLE001 - corrupt record -> reject
        raise TaskPayloadError(
            f"delegation record for {task_id!r} is malformed: {exc}"
        ) from exc


def _validate_delegated_grant(runtime: Any, parsed: Mapping[str, Any],
                              task_payload: Mapping[str, Any],
                              *, task_id: str) -> dict[str, Any] | None:
    """Persisted-grant validation for delegated children (Plan 14).

    Returns the EFFECTIVE grant fields (from the stored DelegationNode)
    when the task is delegated and the payload matches; raises
    ``TaskPayloadError`` on any mismatch/missing record so the worker is
    never invoked. Returns ``None`` for non-delegated tasks (existing
    path unchanged).

    Coverage (closeout): child task id (the lookup key itself), parent
    task id, child agent id, agent type, delegation depth, permitted
    tool ids, authorized resources, budget, parameters and objective —
    plus delegation-relationship consistency (the stored parent node
    must exist and list this child). The payload is transport: every
    grant field must faithfully equal the persisted record, and the
    effective context is built FROM the record, never the payload.
    """
    # MissionExecutionService uses parent_task_id == mission_id to
    # route ordinary task handoffs into the mission inbox. That is not an
    # agent-delegation relationship. Real delegated children carry the
    # explicit persisted delegation grant; legacy payloads are treated as
    # delegated only when their parent differs from the enclosing mission.
    parent_task_id = parsed.get("parent_task_id")
    is_delegated = bool(task_payload.get("delegation")) or bool(
        parent_task_id and parent_task_id != parsed.get("mission_id"))
    if not is_delegated:
        return None
    engine = getattr(runtime, "delegation_engine", None)
    if engine is None:
        raise TaskPayloadError(
            "delegated task but no delegation engine composed")
    node = _delegation_node(engine, task_id)
    if node is None:
        raise TaskPayloadError(
            f"delegated task {task_id!r} has no persisted delegation "
            "record — refusing execution")
    auth = node.authority
    # identity binding
    if node.parent_task_id != parsed.get("parent_task_id"):
        raise TaskPayloadError("delegation parent mismatch")
    if str(node.agent_id) != str(parsed.get("agent_id")):
        raise TaskPayloadError("delegation child agent mismatch")
    if int(node.delegation_depth) != int(parsed.get("delegation_depth") or 0):
        raise TaskPayloadError("delegation depth mismatch")
    # agent-type / profile identity is a MANDATORY binding for delegated
    # execution: absent or mismatched -> reject (fail closed).
    payload_agent_type = task_payload.get("agent_type")
    if payload_agent_type is None or str(payload_agent_type) != str(
            node.agent_type):
        raise TaskPayloadError("delegation agent_type missing/mismatch")
    # delegation sub-record consistency (written by the bridge)
    deleg = task_payload.get("delegation")
    if isinstance(deleg, Mapping):
        if deleg.get("delegation_id") is not None and str(
                deleg.get("delegation_id")) != str(node.task_id):
            raise TaskPayloadError("delegation id mismatch")
        if deleg.get("parent_task_id") is not None and str(
                deleg.get("parent_task_id")) != str(node.parent_task_id):
            raise TaskPayloadError("delegation parent mismatch")
        if deleg.get("delegation_depth") is not None and int(
                deleg.get("delegation_depth") or 0) != int(
                node.delegation_depth):
            raise TaskPayloadError("delegation depth mismatch")
    # relationship consistency: the persisted parent node must exist
    # and actually list this child — a node whose linkage is broken is
    # not a valid delegation relationship.
    if node.parent_task_id is not None:
        parent_node = _delegation_node(engine, str(node.parent_task_id))
        if parent_node is None or str(node.task_id) not in set(
                parent_node.children):
            raise TaskPayloadError(
                "delegation relationship inconsistent: parent node "
                "missing or does not list this child")
    # grant equality vs payload (payload must faithfully carry the grant)
    if set(parsed.get("permitted_tool_ids") or ()) != set(auth.tool_ids or ()):
        raise TaskPayloadError("permitted_tool_ids mismatch vs persisted grant")
    if not _budget_eq(parsed.get("budget"), auth.budget):
        raise TaskPayloadError("budget mismatch vs persisted grant")
    if not _resources_eq(parsed.get("authorized_resources"),
                         node.authorized_resources):
        raise TaskPayloadError(
            "authorized_resources mismatch vs persisted grant")
    if not _parameters_eq(parsed.get("parameters"), node.parameters):
        raise TaskPayloadError("parameters mismatch vs persisted grant")
    if str(node.objective or "") != str(parsed.get("objective") or ""):
        raise TaskPayloadError("objective mismatch vs persisted grant")
    # effective context built FROM the stored record — never payload
    return {
        "parent_task_id": node.parent_task_id,
        "delegation_depth": int(node.delegation_depth),
        "permitted_tool_ids": tuple(sorted(auth.tool_ids or ())),
        "authorized_resources": tuple(node.authorized_resources or ()),
        "budget": auth.budget,
        "parameters": dict(node.parameters or {}),
    }


def _dedup_result(parsed: Mapping[str, Any], agent_id: str,
                  profile_key: str | None, handoffs: Any) -> dict[str, Any]:
    """Replay result for a task whose supervisor state is already terminal."""
    latest = None
    if handoffs is not None:
        try:
            rows = handoffs.list_for_task(parsed["task_id"])
            latest = rows[-1] if rows else None
        except Exception:  # noqa: BLE001 - dedup lookup is best-effort
            log.debug("v5.task handoff lookup failed", exc_info=True)
    out = _result_base(parsed, agent_id, profile_key)
    out.update({
        "status": (latest.status.value if latest is not None
                   else "handoff"),
        "executed": False,
        "deduplicated": True,
        "handoff_id": latest.handoff_id if latest is not None else None,
    })
    return out


def _mark_task_failed(supervisor: Any, agent_id: str, task_id: str,
                      reason: str) -> None:
    """Best-effort supervisor failure bookkeeping (never masks the error)."""
    try:
        supervisor.fail_task(agent_id, task_id)
    except Exception:  # noqa: BLE001
        log.debug("v5.task supervisor fail_task failed", exc_info=True)
    try:
        supervisor.record_invalid_output(agent_id, reason=reason)
    except Exception:  # noqa: BLE001
        log.debug("v5.task record_invalid_output failed", exc_info=True)


def _mark_task_cancelled(supervisor: Any, agent_id: str, task_id: str,
                         reason: str) -> None:
    """Best-effort per-task cancel; clears the agent-level flag afterwards
    so one cancelled job does not poison the agent for later tasks."""
    try:
        supervisor.request_cancel(agent_id, reason=reason, task_id=task_id)
    except Exception:  # noqa: BLE001
        log.debug("v5.task supervisor request_cancel failed",
                  exc_info=True)
        return
    try:
        supervisor.clear_cancel(agent_id)
    except Exception:  # noqa: BLE001
        log.debug("v5.task supervisor clear_cancel failed", exc_info=True)


def make_v5_task_handler(
    runtime_resolver: Any,
) -> Callable[[Mapping[str, Any], Any], Mapping[str, Any]]:
    """Build the ``v5.task`` job handler.

    Parameters
    ----------
    runtime_resolver:
        Zero-arg callable returning the agent runtime (or the runtime
        object/mapping itself). The runtime must expose ``catalog``
        (``CatalogService``), ``supervisor`` (``AgentSupervisor``),
        ``worker`` (``AgentWorkerAdapter``) and ``handoffs`` (a
        :class:`HandoffStore`); ``on_event``/``event_sink`` callbacks are
        optional. See :func:`build_v5_agent_runtime`.

    Payload::

        {"schema": "v5.job_payload/1", ..., "task_kind": "agent.task",
         "task_payload": {"agent_id", "objective", ...}}
    """

    def handler(payload: Mapping[str, Any],
                ctx: Any = None) -> Mapping[str, Any]:
        parsed = parse_job_payload(payload)  # raises before any runtime I/O
        _raise_if_cancelled(ctx)
        runtime = _resolve_runtime(runtime_resolver)

        catalog = _get(runtime, "catalog")
        supervisor = _get(runtime, "supervisor")
        worker = _get(runtime, "worker")
        handoffs = _get(runtime, "handoffs")
        for name, value in (("catalog", catalog), ("supervisor", supervisor),
                            ("worker", worker)):
            if value is None:
                raise V5TaskError(
                    f"v5 agent runtime is missing {name!r}")

        agent_id = parsed["agent_id"]
        task_id = parsed["task_id"]
        # Preserve mission inbox correlation before stripping it from the
        # execution context. It is routing metadata, never delegation authority.
        mission_inbox_parent_id = (
            parsed.get("parent_task_id")
            if parsed.get("parent_task_id") == parsed.get("mission_id")
            else None
        )

        # -- persisted-grant validation (Plan 14 closeout WP-F/G) ---------
        # Delegated tasks prove their payload grant matches the
        # authoritative DelegationNode BEFORE catalog/supervisor
        # resolution, BEFORE any dedup replay, BEFORE any supervisor
        # registration/assignment mutation and BEFORE any
        # execution-capable context or worker exists. Payload is
        # transport, never authority; a rejected task leaves zero
        # execution-state residue.
        _raw_tp = payload.get("task_payload")
        _grant = _validate_delegated_grant(
            runtime, parsed,
            _raw_tp if isinstance(_raw_tp, Mapping) else {},
            task_id=task_id)
        if _grant is not None:
            parsed = dict(parsed)
            parsed.update(_grant)  # effective ctx from STORED record
        elif parsed.get("parent_task_id") == parsed.get("mission_id"):
            # Ordinary mission tasks use parent_task_id only as a durable
            # mission-inbox correlation key. They are NOT delegated and
            # cannot bring their own tool/resource grant in task_payload.
            parsed = dict(parsed)
            parsed.update({
                "parent_task_id": None,
                "to_agent_id": None,
                "permitted_tool_ids": [],
                "delegation_depth": 0,
                "budget": None,
                "authorized_resources": [],
            })

        # -- catalog resolution: unknown agents fail the job loudly --------
        try:
            registration = catalog.get_registration(agent_id)
        except Exception as exc:  # noqa: BLE001 - UnknownAgentError etc.
            _emit(runtime, "failed", parsed, failure_class="unknown_agent",
                  payload={"error": str(exc)})
            raise
        profile_key = registration.profile_key

        # -- supervisor liveness/cancel gate -------------------------------
        try:
            record = supervisor.get(agent_id)
        except AgentNotRegisteredError:
            # Catalog-bound but not yet supervised: register the instance
            # lazily so liveness tracking starts at first dispatch.
            record = supervisor.register(agent_id, profile_key)

        assignment = record.tasks.get(task_id)
        if (record.cancel_requested
                or (assignment is not None
                    and assignment.state is TaskRunState.CANCELLED)):
            reason = (record.cancel_reason
                      or "task cancelled before dispatch")
            _emit(runtime, "cancelled", parsed,
                  payload={"reason": reason, "executed": False})
            return _cancelled_result(parsed, agent_id, profile_key, reason)

        if record.health not in _ASSIGNABLE_HEALTH:
            raise AgentNotRunnableError(
                f"agent {agent_id!r} is not assignable: health="
                f"{record.health.value}")

        # -- dedup replay (read-only; no execution-capable context) --------
        if assignment is not None and assignment.state in (
                TaskRunState.HANDOFF, TaskRunState.REVIEWED):
            # At-least-once redelivery: the task already produced output —
            # replay the persisted handoff instead of re-running.
            _emit(runtime, "succeeded", parsed,
                  payload={"deduplicated": True})
            return _dedup_result(parsed, agent_id, profile_key, handoffs)

        # -- trusted-principal worker binding (post-validation only) ------
        # A validated actor gets a principal-bound worker via the
        # canonical runtime; anything else keeps the shared no-tool
        # worker. Bound only AFTER grant validation so a rejected task
        # never materializes an execution-capable worker.
        principal = _principal_from_actor(parsed.get("actor"))
        bound_factory = _get(runtime, "worker_for_principal")
        if principal is not None and callable(bound_factory):
            worker = bound_factory(principal)

        # -- assignment lifecycle ------------------------------------------
        if assignment is None:
            supervisor.assign(agent_id, task_id, run_id=parsed["run_id"])
            supervisor.start_run(agent_id, task_id)
        elif assignment.state is TaskRunState.ASSIGNED:
            supervisor.start_run(agent_id, task_id)
        # RUNNING falls through: a retried attempt resumes the same run.

        # -- least-privilege context ---------------------------------------
        task_ctx = build_task_context(
            task_id=task_id,
            objective=parsed["objective"],
            agent_profile_key=profile_key,
            parent_task_id=(
                parsed["parent_task_id"]
                if parsed["parent_task_id"] != parsed["mission_id"]
                else None),
            delegation_depth=parsed["delegation_depth"],
            authorized_resources=parsed["authorized_resources"],
            permitted_tool_ids=parsed["permitted_tool_ids"],
            budget=parsed["budget"],
            trace_id=parsed["trace_id"],
            correlation_id=parsed["fingerprint"]
            or f"{parsed['mission_id']}:{parsed['run_id']}",
            parameters=parsed["parameters"],
        )

        _emit(runtime, "started", parsed,
              payload={"agent_id": agent_id,
                       "agent_profile_key": profile_key})

        # -- durable checkpoint: dispatch boundary -----------------------
        # Persisted BEFORE worker.run — if the durable record cannot be
        # written the job fails here rather than executing untracked.
        _persist_checkpoint(runtime, parsed, phase="dispatched")

        # -- execute --------------------------------------------------------
        try:
            handoff = worker.run(
                agent_id, task_ctx,
                cancel=_JobCancelToken(ctx),
                to_agent_id=parsed["to_agent_id"])
            # Keep mission inbox correlation separate from delegated-parent
            # authority. Root mission tasks have no parent task in their
            # AgentTaskContext, but their handoffs still belong to the
            # enclosing mission's inbox.
            if mission_inbox_parent_id and not handoff.parent_task_id:
                handoff = replace(
                    handoff, parent_task_id=mission_inbox_parent_id)
        except AgentCancelled as exc:
            _mark_task_cancelled(supervisor, agent_id, task_id,
                                 reason=str(exc))
            _emit(runtime, "cancelled", parsed,
                  failure_class="cancelled",
                  payload={"error": str(exc)})
            raise JobCancelled(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - fail + record, then raise
            _mark_task_failed(supervisor, agent_id, task_id, reason=str(exc))
            _emit(runtime, "failed", parsed,
                  failure_class=type(exc).__name__,
                  payload={"error": str(exc)})
            raise

        _raise_if_cancelled(ctx)

        # -- persist handoff + completion checkpoint, then close the
        #    supervisor loop. The checkpoint is written BEFORE the job
        #    result is returned (persist-before-ack): a failed write fails
        #    the job honestly instead of acking without a durable record.
        try:
            if handoffs is not None:
                handoffs.put(handoff)
            _persist_checkpoint(
                runtime, parsed, phase="completed",
                extra_state={"handoff_id": handoff.handoff_id,
                             "handoff_status": handoff.status.value})
        except Exception as exc:  # noqa: BLE001
            _mark_task_failed(supervisor, agent_id, task_id,
                              reason=f"handoff/checkpoint persist failed: {exc}")
            _emit(runtime, "failed", parsed,
                  failure_class="handoff_persist",
                  payload={"error": str(exc)})
            raise

        try:
            supervisor.submit_handoff(agent_id, task_id)
            supervisor.record_valid_output(agent_id)
        except Exception:  # noqa: BLE001 - bookkeeping must not fail work
            log.warning("v5.task supervisor handoff transition failed "
                        "for %s/%s", agent_id, task_id, exc_info=True)

        _emit(runtime, "succeeded", parsed,
              payload={"handoff_id": handoff.handoff_id,
                       "status": handoff.status.value})

        out = _result_base(parsed, agent_id, profile_key)
        out.update({
            "status": handoff.status.value,
            "executed": True,
            "handoff_id": handoff.handoff_id,
            "handoff_status": handoff.status.value,
            "summary": handoff.summary,
        })
        return out

    handler.job_kind = V5_TASK_JOB_KIND  # type: ignore[attr-defined]
    return handler


# ---------------------------------------------------- parent handoff review


def review_parent_handoffs(
    handoffs: Any,
    supervisor: Any,
    parent_task_id: str,
    parent_ctx: Any = None,
    *,
    resolver: Any = None,
    approval_verifier: Any = None,
) -> list[dict[str, Any]]:
    """Parent-side receiving contract for persisted child handoffs.

    Lists the durable handoff inbox for ``parent_task_id`` and runs the
    EXISTING ``validate_handoff`` gate (structural integrity, correlation,
    terminality, acceptance criteria, ref resolution, approval) against
    each. Accepted handoffs transition the child task HANDOFF → REVIEWED
    via ``supervisor.mark_reviewed``; rejected handoffs are reported with
    reasons and counted as invalid output — never silently accepted.

    Idempotent: already-REVIEWED child tasks report ``already_reviewed``
    without re-validation side effects. Delivery failure cannot lose the
    handoff — it stays durable in the store regardless of outcome.
    """
    from ..agents.context import build_task_context
    from ..agents.handoff import HandoffValidationError
    from ..agents.handoff_validation import validate_handoff

    if parent_ctx is None:
        parent_ctx = build_task_context(
            task_id=parent_task_id,
            objective=f"parent task {parent_task_id}")

    rows = handoffs.list_for_parent(parent_task_id) \
        if handoffs is not None else []
    outcomes: list[dict[str, Any]] = []
    for handoff in rows:
        base = {
            "handoff_id": handoff.handoff_id,
            "task_id": handoff.task_id,
            "from_agent_id": handoff.from_agent_id,
            "parent_task_id": handoff.parent_task_id,
            "trace_id": handoff.trace_id,
        }
        # Idempotent redelivery: an already-reviewed child task is
        # reported, not re-validated or re-transitioned.
        try:
            state = supervisor.task_state(
                handoff.from_agent_id, handoff.task_id)
        except Exception:  # noqa: BLE001 - unregistered/unknown -> reviewable
            state = None
        if state is TaskRunState.REVIEWED:
            # Already validated once — content stays usable for the
            # parent, but no re-transition happens (idempotent).
            outcomes.append({
                **base, "verdict": "already_reviewed",
                "content": {
                    "summary": handoff.summary,
                    "evidence_ids": [e.evidence_id
                                     for e in handoff.evidence],
                    "artifact_ids": [a.artifact_id
                                     for a in handoff.artifacts],
                }})
            continue

        try:
            validate_handoff(
                parent_ctx, handoff,
                resolver=resolver, approval_verifier=approval_verifier)
        except HandoffValidationError as exc:
            reasons = list(exc.reasons)
            try:
                supervisor.record_invalid_output(
                    handoff.from_agent_id,
                    reason="; ".join(reasons)[:200])
            except Exception:  # noqa: BLE001 - bookkeeping best-effort
                log.debug("review: invalid-output record failed",
                          exc_info=True)
            outcomes.append({**base, "verdict": "rejected",
                             "reasons": reasons})
            continue
        except Exception as exc:  # noqa: BLE001 - resolver backend errors
            outcomes.append({**base, "verdict": "error",
                             "reasons": [f"{type(exc).__name__}: {exc}"]})
            continue

        # Validated content for accepted verdicts — the parent synthesizes
        # from THIS, never from rejected output. Rejected/errored
        # outcomes carry identifiers + reasons only.
        content = {
            "summary": handoff.summary,
            "evidence_ids": [e.evidence_id for e in handoff.evidence],
            "artifact_ids": [a.artifact_id for a in handoff.artifacts],
            "acceptance_criteria": list(handoff.acceptance_criteria),
            "unresolved_criteria": list(handoff.unresolved_criteria),
        }

        # Only a HANDOFF-state child task may transition to REVIEWED;
        # anything else is reported honestly rather than forced.
        if state is TaskRunState.HANDOFF:
            try:
                supervisor.mark_reviewed(
                    handoff.from_agent_id, handoff.task_id)
            except Exception as exc:  # noqa: BLE001
                outcomes.append({**base, "verdict": "error",
                                 "reasons": [
                                     f"mark_reviewed failed: {exc}"]})
                continue
            outcomes.append({**base, "verdict": "accepted",
                             "content": content})
        else:
            outcomes.append({**base, "verdict": "accepted_untracked",
                             "content": content,
                             "task_state": state.value
                             if state is not None else None})
    return outcomes


# ------------------------------------------------- parent review decision


class HandoffDecisionError(V5TaskError):
    """Parent accept/reject could not be applied (not found, invalid
    state, conflicting prior decision, failed validation)."""


def decide_parent_handoff(
    handoffs: Any,
    supervisor: Any,
    parent_task_id: str,
    handoff_id: str,
    decision: str,
    *,
    reason: str | None = None,
    parent_ctx: Any = None,
    resolver: Any = None,
    approval_verifier: Any = None,
) -> dict[str, Any]:
    """Durable parent accept/reject for one persisted handoff (WP-E).

    Distinct lifecycle facts preserved: handoff production (worker) ≠
    validation (``validate_handoff``) ≠ parent decision (this function)
    ≠ mission completion (``MissionExecutionService`` policy).

    - ``decision`` is ``"accepted"`` or ``"rejected"``.
    - The handoff must belong to ``parent_task_id``'s inbox.
    - A prior durable decision wins: identical retry is idempotent,
      a conflicting decision raises ``HandoffDecisionError`` — an
      accepted handoff can never be silently rejected and vice versa.
    - Acceptance runs the existing ``validate_handoff`` gate then the
      supervisor HANDOFF→REVIEWED transition; rejection records the
      structured reason and invalid output without marking REVIEWED.
    """
    from ..agents.context import build_task_context
    from ..agents.handoff import HandoffValidationError
    from ..agents.handoff_validation import validate_handoff

    if decision not in ("accepted", "rejected"):
        raise HandoffDecisionError(
            f"decision must be 'accepted' or 'rejected', got {decision!r}")
    if handoffs is None:
        raise HandoffDecisionError("handoff store unavailable")

    rows = handoffs.list_for_parent(parent_task_id)
    handoff = next((h for h in rows if h.handoff_id == handoff_id), None)
    if handoff is None:
        raise HandoffDecisionError(
            f"handoff {handoff_id!r} not found in parent inbox "
            f"{parent_task_id!r}")

    get_review = getattr(handoffs, "get_review", None)
    prior = get_review(handoff_id) if callable(get_review) else None
    if prior is not None:
        if prior.get("decision") == decision:
            return {"handoff_id": handoff_id, "decision": decision,
                    "idempotent": True,
                    "task_id": handoff.task_id,
                    "parent_task_id": parent_task_id}
        raise HandoffDecisionError(
            f"handoff {handoff_id!r} already decided "
            f"{prior.get('decision')!r}; conflicting {decision!r} denied")

    if parent_ctx is None:
        parent_ctx = build_task_context(
            task_id=parent_task_id,
            objective=f"parent task {parent_task_id}")

    try:
        validate_handoff(
            parent_ctx, handoff,
            resolver=resolver, approval_verifier=approval_verifier)
    except HandoffValidationError as exc:
        raise HandoffDecisionError(
            f"handoff validation failed: {'; '.join(exc.reasons)}"
        ) from exc

    if decision == "accepted":
        try:
            state = supervisor.task_state(
                handoff.from_agent_id, handoff.task_id)
        except Exception:  # noqa: BLE001
            state = None
        if state is TaskRunState.HANDOFF:
            supervisor.mark_reviewed(handoff.from_agent_id,
                                     handoff.task_id)
        elif state is not TaskRunState.REVIEWED:
            raise HandoffDecisionError(
                f"child task {handoff.task_id!r} is not reviewable "
                f"(state={state.value if state is not None else 'unknown'})")
    else:
        try:
            supervisor.record_invalid_output(
                handoff.from_agent_id,
                reason=f"parent rejected handoff {handoff_id}: "
                       f"{reason or 'no reason'}"[:200])
        except Exception:  # noqa: BLE001 - bookkeeping best-effort
            log.debug("reject: invalid-output record failed",
                      exc_info=True)

    put_review = getattr(handoffs, "put_review", None)
    if callable(put_review):
        put_review(handoff_id, decision=decision, reason=reason)

    _emit_decision_event(handoffs, parent_task_id, handoff, decision,
                         reason)
    return {"handoff_id": handoff_id, "decision": decision,
            "idempotent": False, "task_id": handoff.task_id,
            "parent_task_id": parent_task_id,
            "reason": reason}


def _emit_decision_event(handoffs: Any, parent_task_id: str,
                         handoff: Any, decision: str,
                         reason: str | None) -> None:
    """Best-effort activity signal via the runtime event sink when the
    store exposes one; decisions are already durable regardless."""
    sink = getattr(handoffs, "on_event", None) or getattr(
        handoffs, "event_sink", None)
    if not callable(sink):
        return
    try:
        sink(TaskEvent(
            kind="v5.handoff_review",
            mission_id="", task_id=str(handoff.task_id),
            run_id="", scope="",
            actor="v5.task_handler",
            trace_id=getattr(handoff, "trace_id", None) or "",
            attempt=0, failure_class="",
            payload={"decision": decision, "reason": reason,
                     "handoff_id": handoff.handoff_id,
                     "parent_task_id": parent_task_id}))
    except Exception:  # noqa: BLE001 - telemetry must not fail review
        log.debug("handoff decision event emit failed", exc_info=True)


# ------------------------------------------------------------- registration


def register_handler(jobs: Any, handler: Callable) -> Callable:
    """Register ``handler`` on a Sydney job runtime + live worker pool.

    Mirrors ``v5.research.jobs.register_handler`` /
    ``v5.intake.jobs.register_handler`` /
    ``routers/v4_research.py::_ensure_job_handler``: patch
    ``jobs.handlers`` plus the live ``WorkerPool`` copies
    (``pool.handlers`` / ``pool._takes_ctx``), and start the pool when the
    runtime was built lazily after lifespan.
    """
    kind = str(getattr(handler, "job_kind", None) or V5_TASK_JOB_KIND)
    handlers = getattr(jobs, "handlers", None)
    if isinstance(handlers, dict):
        handlers[kind] = handler
    pool = getattr(jobs, "pool", None)
    if pool is not None:
        pool_handlers = getattr(pool, "handlers", None)
        if isinstance(pool_handlers, dict):
            pool_handlers[kind] = handler
        takes_ctx = getattr(pool, "_takes_ctx", None)
        if isinstance(takes_ctx, dict):
            takes_ctx[kind] = True  # make_v5_task_handler(payload, ctx=None)
    if getattr(jobs, "pool", None) is None:
        start = getattr(jobs, "start", None)
        if callable(start):
            try:
                start()
            except Exception:  # noqa: BLE001 - enqueue still queues
                log.warning("v5.task: job workers failed to start",
                            exc_info=True)
    return handler


# ------------------------------------------------------------- composition


def _supervisor_availability(supervisor: AgentSupervisor):
    """Catalog availability predicate backed by supervisor health."""

    def _check(registration: Any) -> bool:
        try:
            record = supervisor.get(registration.agent_id)
        except AgentNotRegisteredError:
            return True  # unsupervised agents stay dispatchable; the
            # handler lazily registers them at first run.
        return (record.health in _ASSIGNABLE_HEALTH
                and not record.cancel_requested)

    return _check


def build_v5_agent_runtime(
    *,
    settings: Any = None,
    data_root: str | Path | None = None,
    catalog: CatalogService | None = None,
    supervisor: AgentSupervisor | None = None,
    worker: AgentWorkerAdapter | None = None,
    handoffs: HandoffStore | None = None,
    implementations: Any = None,
    tool_gateway: Any = None,
    agent_store: Any = None,
    handoff_store: HandoffStore | None = None,
    delegation_engine: Any = None,
    delegation_store: Any = None,
    checkpoints: Any = None,
    on_event: Callable[[TaskEvent], None] | None = None,
) -> SimpleNamespace:
    """Compose the agent runtime behind ``v5.task`` job execution.

    Defaults (all injectable for tests):

    - ``catalog``: ``CatalogService`` over ``DEFAULT_PROFILES`` with
      supervisor-health availability.
    - ``supervisor``: ``AgentSupervisor`` over ``SQLiteAgentStore`` at
      ``<data_root>/v5_agent_supervisor.sqlite3`` (in-memory when
      ``data_root`` is ``None``).
    - ``worker``: ``AgentWorkerAdapter`` bound to the catalog; the tool
      gateway defaults to ``None`` (tool calls fail closed — see module
      docstring "Known gaps").
    - ``handoffs``: ``SQLiteHandoffStore`` at
      ``<data_root>/v5_agent_handoffs.sqlite3`` (in-memory fallback).
    - ``checkpoints``: durable ``CheckpointEnvelope`` store at
      ``<data_root>/v5_checkpoints.sqlite3`` (in-memory fallback). The
      handler appends ``dispatched``/``completed`` checkpoints around
      ``worker.run`` — see :func:`_persist_checkpoint`.

    ``settings`` is accepted for symmetry with other composition roots;
    tool-gateway wiring from settings lands with the principal-carrying
    payload WP.
    """
    del settings  # reserved for tool-gateway/principal wiring
    root = Path(data_root) if data_root is not None else None

    if supervisor is None:
        store = agent_store or (
            SQLiteAgentStore(store_path(root, "v5", "v5_agent_supervisor.sqlite3"))
            if root is not None else InMemoryAgentStore())
        supervisor = AgentSupervisor(store)

    if catalog is None:
        catalog = CatalogService(
            profile_sources=[DEFAULT_PROFILES],
            availability=_supervisor_availability(supervisor),
        )

    if worker is None:
        worker = AgentWorkerAdapter(
            catalog, tool_gateway=tool_gateway,
            implementations=implementations)

    if handoffs is None:
        handoffs = handoff_store or (
            SQLiteHandoffStore(store_path(root, "v5", "v5_agent_handoffs.sqlite3"))
            if root is not None else InMemoryHandoffStore())

    # ---- durable execution checkpoints (Part-3 WP) ---------------------
    # Same degrade-don't-crash convention as the delegation store: a
    # checkpoint-store failure leaves checkpoints=None (handler skips
    # writes) rather than blocking agent execution composition.
    if checkpoints is None:
        try:
            checkpoints = (
                SQLiteCheckpointStore(store_path(root, "v5", "v5_checkpoints.sqlite3"))
                if root is not None else InMemoryCheckpointStore())
        except Exception:  # noqa: BLE001 - degrade, never crash
            log.warning("v5 task runtime: checkpoint store unavailable",
                        exc_info=True)
            checkpoints = None

    # ---- optional: durable delegation engine (Plan 14 closeout) ---------
    # Parity with ``agents.composition.build_agent_runtime``: the
    # persisted DelegationNode is the authoritative grant the handler
    # validates delegated children against. Degrades to ``None`` (the
    # validator then fails delegated tasks closed) on any failure.
    if (delegation_engine is None and delegation_store is None
            and root is not None):
        try:
            from ..agents.delegation_store_sqlite import (
                SqliteDelegationStore,
            )
            delegation_store = SqliteDelegationStore(
                store_path(root, "v5", "v5_delegation.sqlite3"))
        except Exception:  # noqa: BLE001 - degrade, never crash
            log.warning("v5 task runtime: delegation store unavailable",
                        exc_info=True)
            delegation_store = None
    if delegation_engine is None:
        try:
            from ..agents.delegation_engine import DelegationEngine
            delegation_engine = DelegationEngine(
                catalog, store=delegation_store)
        except Exception:  # noqa: BLE001 - delegation degrades
            log.warning("v5 task runtime: delegation engine unavailable",
                        exc_info=True)
            delegation_engine = None
            if delegation_store is not None:
                try:
                    delegation_store.close()
                except Exception:  # noqa: BLE001
                    pass
                delegation_store = None

    return SimpleNamespace(
        catalog=catalog,
        supervisor=supervisor,
        worker=worker,
        handoffs=handoffs,
        delegation_engine=delegation_engine,
        delegation_store=delegation_store,
        checkpoints=checkpoints,
        on_event=on_event,
    )


__all__ = [
    "AGENT_TASK_KIND",
    "AgentNotRunnableError",
    "HandoffStore",
    "InMemoryCheckpointStore",
    "InMemoryHandoffStore",
    "SQLiteCheckpointStore",
    "SCHEMA_VERSION",
    "SQLiteHandoffStore",
    "TaskPayloadError",
    "V5TaskError",
    "V5_TASK_JOB_KIND",
    "build_v5_agent_runtime",
    "make_v5_task_handler",
    "parse_job_payload",
    "register_handler",
]
