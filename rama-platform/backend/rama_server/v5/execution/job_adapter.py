"""V5 execution -> Sydney durable-job adapter (``JobRuntimePort`` impl).

Wave-2 of MA Part-3: this is the first *real* runtime behind the
:class:`~rama_server.v5.execution.coordinator.JobRuntimePort` protocol.
It wraps a :class:`~rama_server.sydney.platform_hardening.sydney_jobs.JobStore`
(the same SQLite store behind ``SydneyJobRuntime``/``/api/v5/tasks*``) — no
new queue, no new schema.

Contract mapping
----------------
- ``submit(submission)`` -> ``store.enqueue`` with a **namespaced,
  scope-bound idempotency key** (P3 audit gap #8: ``sydney_jobs.
  idempotency_key`` is globally UNIQUE across kinds, so raw fingerprints
  could silently dedup against an unrelated job). The key embeds scope,
  mission, run, task id and the submission fingerprint; non-idempotent
  submissions get a per-call nonce so re-dispatch is NOT deduped.
- Dedup returns the existing job — but ONLY after verifying the stored row
  really is this submission (kind + fingerprint match). A cross-kind key
  collision raises :class:`IdempotencyCollisionError` instead of silently
  returning someone else's job (``JobStore.enqueue`` itself does not check
  kind on the IntegrityError path — sydney_jobs.py L132-139).
- ``status``/``get`` project ``store.detail`` rows into a normalized dict;
  the five job lifecycle states pass through verbatim as ``state`` (they
  are valid ``contracts.TaskState`` values). The four extra ``TaskState``
  values (``planning``, ``waiting_approval``, ``paused``,
  ``partially_succeeded``) are NOT representable at the job layer — see
  "Known gaps" below.
- ``cancel`` delegates to ``store.cancel``: queued -> ``cancelled``
  immediately, running -> cooperative ``cancel_requested`` flag polled by
  ``JobContext``. Returns ``True`` when the request was accepted (including
  already-cancelled), ``False`` for unknown/terminal jobs.
- ``list_jobs`` wraps ``store.list_details`` for scoped read surfaces.

Job kind
--------
All submissions enqueue under one configurable ``job_kind`` (default
``"v5.task"``); the node ``kind`` travels inside the payload as
``task_kind``. A single registered handler can therefore multiplex the
whole V5 task surface and dispatch on ``payload["task_kind"]`` — register
it on ``SydneyJobRuntime.handlers`` AND the live ``pool.handlers``/
``pool._takes_ctx`` using the ``routers/v4_research.py::_ensure_job_handler``
pattern (audit gap #2). ``SydneyJobRuntime.enqueue`` rejects unregistered
kinds, but this adapter talks to ``JobStore`` directly so enqueue always
succeeds; an unregistered kind simply never gets claimed.

Known gaps (honest, not faked)
------------------------------
- **No fencing token** (audit gap #5/#matrix): ``JobStore.claim`` issues no
  claimant token and ``complete``/``fail``/``heartbeat``/``mark_cancelled``
  check only ``status='running'``. A worker whose lease expired and was
  reclaimed can still complete the job -> at-least-once *visible*
  execution, possible double-completion writes. This adapter does not
  paper over that; handlers must be idempotent (``TaskNode.idempotent``)
  and side-effect writes must be guarded downstream.
- **No lease heartbeat from the worker loop**: ``WorkerPool`` never calls
  ``JobStore.heartbeat``; jobs running longer than ``lease_seconds``
  (default 300s) are reclaimable while still executing. Long V5 tasks need
  either heartbeat renewal via ``JobContext.set_progress``-adjacent hooks
  or a shorter task decomposition.
- **No TaskState encoding**: the 4 non-job states cannot be expressed;
  ``waiting_approval`` tasks must be modelled as separate job kinds or
  payload flags, not as a ``sydney_jobs.status`` value.
"""
from __future__ import annotations

import uuid
from typing import Any
from collections.abc import Mapping

from rama_server.sydney.platform_hardening.sydney_jobs import JobStore

from .coordinator import TaskSubmission

SCHEMA_VERSION = "v5.job_adapter/1"
JOB_PAYLOAD_SCHEMA = "v5.job_payload/1"
DEFAULT_JOB_KIND = "v5.task"
IDEMPOTENCY_PREFIX = "v5.task:"

# JobStore lifecycle states — identical strings to contracts.TaskState for
# the representable subset. Terminal = no further transitions.
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})
CANCELABLE_STATES = frozenset({"queued", "running"})


class IdempotencyCollisionError(RuntimeError):
    """The idempotency key resolved to a job that is NOT this submission.

    ``JobStore.enqueue`` dedups on the bare UNIQUE key without checking
    ``kind``; the adapter re-verifies kind + fingerprint and raises here so
    a cross-kind collision is loud instead of silently returning an
    unrelated job.
    """


class SydneyJobAdapter:
    """``JobRuntimePort`` over a real :class:`JobStore`.

    Parameters
    ----------
    store:
        An open ``JobStore`` (e.g. ``JobStore(data_root/"sydney_jobs.sqlite3")``
        or ``SydneyJobRuntime.store``). The adapter does not own or close it.
    job_kind:
        ``sydney_jobs.kind`` written for every submission (default
        ``"v5.task"``). Must have a registered worker handler before jobs
        will be claimed — see module docstring.
    priority:
        Default enqueue priority (higher claims first); per-submission
        priority is not part of ``TaskSubmission`` so this is uniform.
    """

    def __init__(self, store: JobStore, *, job_kind: str = DEFAULT_JOB_KIND,
                 priority: int = 0) -> None:
        if not job_kind:
            raise ValueError("job_kind must be a non-empty string")
        self._store = store
        self.job_kind = job_kind
        self.priority = priority

    # ------------------------------------------------------------- port API

    def submit(self, submission: TaskSubmission) -> str:
        """Enqueue ``submission``; return the ``sydney_jobs.job_id``.

        Idempotent submissions dedup on a namespaced key derived from the
        scope-bound fingerprint — re-submitting the same submission returns
        the existing job id. Non-idempotent submissions get a unique nonce
        per call (no dedup). Raises
        :class:`IdempotencyCollisionError` if the key resolves to a
        different job.
        """
        payload = self._job_payload(submission)
        key = self._idempotency_key(submission)
        job = self._store.enqueue(
            self.job_kind,
            payload,
            idempotency_key=key,
            priority=self.priority,
            max_attempts=max(1, int(submission.max_attempts)),
        )
        # Dedup path: enqueue may have returned a pre-existing row. Verify
        # it really is this submission before handing the id back.
        stored_fp = (job.payload or {}).get("fingerprint")
        if job.kind != self.job_kind or stored_fp != submission.fingerprint:
            raise IdempotencyCollisionError(
                f"idempotency key resolved to job {job.job_id} "
                f"(kind={job.kind!r}, fingerprint={stored_fp!r}) which does "
                f"not match submission {submission.node.id!r} "
                f"(kind={self.job_kind!r}, "
                f"fingerprint={submission.fingerprint!r})")
        return job.job_id

    def status(self, job_id: str) -> dict[str, Any]:
        """Normalized status dict; raises ``KeyError`` for unknown jobs."""
        row = self.get(job_id)
        if row is None:
            raise KeyError(f"job not found: {job_id}")
        return row

    def get(self, job_id: str) -> dict[str, Any] | None:
        """Full normalized row (``store.detail`` projection), or ``None``."""
        detail = self._store.detail(job_id)
        if detail is None:
            return None
        return self._normalize(detail)

    def cancel(self, job_id: str) -> bool:
        """Request cooperative cancellation; ``True`` if accepted.

        Queued jobs cancel immediately; running jobs get the
        ``cancel_requested`` flag (worker polls via ``JobContext``).
        ``True`` for queued/running and already-``cancelled`` jobs
        (``JobStore.cancel`` is idempotent there); ``False`` for unknown
        jobs and ``succeeded``/``failed`` terminals — the port contract is
        a bool, so ``KeyError``/``ValueError`` are folded in.
        """
        try:
            self._store.cancel(job_id)
        except (KeyError, ValueError):
            return False
        return True

    def list_jobs(self, *, status: str | None = None,
                  kind: str | None = None,
                  limit: int = 100) -> list[dict[str, Any]]:
        """Normalized job rows, newest first (``store.list_details``)."""
        rows = self._store.list_details(status=status, kind=kind,
                                        limit=limit)
        return [self._normalize(row) for row in rows]

    # ------------------------------------------------------------ internals

    @staticmethod
    def _idempotency_key(submission: TaskSubmission) -> str:
        """Namespaced, scope-bound key (audit gap #8).

        ``sydney_jobs.idempotency_key`` is globally UNIQUE across kinds, so
        the key carries an explicit ``v5.task:`` namespace plus scope /
        mission / run / task / fingerprint — two identical fingerprints
        under different scopes can never collide, and a V5 key can never
        collide with a ``v4.research_run:*`` or ``sydney.*`` key.
        Non-idempotent nodes get a per-call nonce: dedup would wrongly
        return the previous dispatch instead of re-executing.
        """
        base = (
            f"{IDEMPOTENCY_PREFIX}{submission.scope}:"
            f"{submission.mission_id}:{submission.run_id}:"
            f"{submission.node.id}:{submission.fingerprint}"
        )
        if submission.idempotent:
            return base
        return f"{base}:nonce:{uuid.uuid4().hex}"

    @staticmethod
    def _job_payload(submission: TaskSubmission) -> dict[str, Any]:
        """Serialize the submission for the worker to rehydrate."""
        node = submission.node
        return {
            "schema": JOB_PAYLOAD_SCHEMA,
            "adapter": SCHEMA_VERSION,
            "mission_id": submission.mission_id,
            "run_id": submission.run_id,
            "scope": submission.scope,
            "task_id": node.id,
            "task_kind": node.kind,
            "fingerprint": submission.fingerprint,
            "idempotent": submission.idempotent,
            "max_attempts": submission.max_attempts,
            "dependencies": list(node.dependencies),
            "task_payload": dict(node.payload),
            "task_metadata": dict(node.metadata),
            # Trusted actor — written by the adapter from the server-side
            # submission, OUTSIDE task_payload/task_metadata so caller-
            # controlled node fields can never forge it.
            "actor": submission.actor,
            # Mission trace correlation (Extra Prompt 06): additive field
            # so job -> agent -> tool joins are queryable on the job row.
            "trace_id": getattr(submission, "trace_id", "") or None,
        }

    @staticmethod
    def _normalize(detail: Mapping[str, Any]) -> dict[str, Any]:
        """Project a ``store.detail`` row into the V5 task shape.

        ``status``/``state`` are the raw job lifecycle state (the 5 states
        are valid ``TaskState`` values); ``terminal``/``cancelable`` are
        derived. Submission fields are lifted out of ``payload`` for
        convenience. ``error``/``result``/timestamps pass through.
        """
        payload = detail.get("payload") or {}
        status = str(detail.get("status") or "unknown")
        out = dict(detail)
        out.update({
            "schema": SCHEMA_VERSION,
            "state": status,  # identical string to contracts.TaskState
            "terminal": status in TERMINAL_STATES,
            "cancelable": status in CANCELABLE_STATES,
            "mission_id": payload.get("mission_id"),
            "run_id": payload.get("run_id"),
            "scope": payload.get("scope"),
            "task_id": payload.get("task_id"),
            "task_kind": payload.get("task_kind"),
            "fingerprint": payload.get("fingerprint"),
            "trace_id": payload.get("trace_id"),
        })
        return out


__all__ = [
    "CANCELABLE_STATES",
    "DEFAULT_JOB_KIND",
    "IDEMPOTENCY_PREFIX",
    "IdempotencyCollisionError",
    "JOB_PAYLOAD_SCHEMA",
    "SCHEMA_VERSION",
    "SydneyJobAdapter",
    "TERMINAL_STATES",
]
