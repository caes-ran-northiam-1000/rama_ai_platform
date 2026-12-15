"""V5 task-runtime surface — thin read/cancel adapter over the existing
durable-job runtime (``SydneyJobRuntime`` + ``JobStore``).

WP-05 "runtime integration": NO new queue, NO new runtime. This module only
normalizes job rows into a UI-consumable shape and exposes list/status/cancel
semantics. The underlying store already distinguishes every lifecycle state
(``queued`` / ``running`` / ``succeeded`` / ``failed`` / ``cancelled``); the
adapter surfaces that verbatim plus derived ``state``/``terminal`` fields and
the ``error``/``result`` payloads the typed ``Job`` dataclass drops.

Authz is NOT handled here — routers gate on ``require_admin`` exactly like
the existing ``/api/sydney/jobs*`` surface (job payloads can carry file paths
and user ids, so the whole surface stays admin-only).
"""
from __future__ import annotations

import uuid
from typing import Any

# Canonical lifecycle states — mirrors JobStore transitions. ``failed`` is
# terminal only after max_attempts; earlier failures requeue as ``queued``.
JOB_STATES: tuple[str, ...] = (
    "queued", "running", "succeeded", "failed", "cancelled")
TERMINAL_STATES: frozenset[str] = frozenset({"succeeded", "failed", "cancelled"})

SCHEMA_VERSION = "v5.tasks/1"


def normalize_task(row: dict[str, Any]) -> dict[str, Any]:
    """Project a JobStore row dict into the V5 task shape.

    ``status`` is kept verbatim (it IS the lifecycle state); ``state`` is an
    alias for UI convenience and ``terminal`` marks states that can never
    transition again. Unknown statuses pass through with ``terminal=False``
    rather than being silently reclassified.
    """
    status = str(row.get("status") or "unknown")
    out = dict(row)
    out["state"] = status
    out["terminal"] = status in TERMINAL_STATES
    out["cancelable"] = status in ("queued", "running")
    return out


def list_tasks(jobs: Any, *, status: str | None = None,
               kind: str | None = None, limit: int = 100) -> dict[str, Any]:
    """List recent jobs, newest first, with per-state counts.

    ``jobs`` is a ``SydneyJobRuntime`` (or compatible object exposing
    ``.store`` — a ``JobStore``). ``status`` must be one of ``JOB_STATES``;
    anything else raises ``ValueError`` (router maps to 422).
    """
    if status is not None and status not in JOB_STATES:
        raise ValueError(
            f"unknown job status '{status}'; expected one of {list(JOB_STATES)}")
    store = getattr(jobs, "store", jobs)
    rows = store.list_details(status=status, kind=kind or None, limit=limit)
    counts = store.status_counts()
    return {
        "schema_version": SCHEMA_VERSION,
        "tasks": [normalize_task(r) for r in rows],
        "counts": {s: counts.get(s, 0) for s in JOB_STATES},
        "filters": {"status": status, "kind": kind, "limit": limit},
    }


def get_task(jobs: Any, job_id: str) -> dict[str, Any] | None:
    """Single task detail incl. ``result``/``error``/timestamps, or None."""
    store = getattr(jobs, "store", jobs)
    row = store.detail(job_id)
    return normalize_task(row) if row is not None else None


def cancel_task(jobs: Any, job_id: str) -> dict[str, Any]:
    """Cancel a queued/running job via the existing runtime.

    Delegates to ``SydneyJobRuntime.cancel`` → ``JobStore.cancel``: queued
    jobs transition to ``cancelled`` immediately; running jobs get a
    cooperative ``cancel_requested`` flag (handlers observe it between work
    units). Propagates ``KeyError`` (unknown job → 404) and ``ValueError``
    (terminal job → 409) unchanged so the router can map them.
    """
    job = jobs.cancel(job_id)
    detail = get_task(jobs, job_id) or dict(job)
    return {"schema_version": SCHEMA_VERSION, "task": detail}


def retry_task(jobs: Any, job_id: str) -> dict[str, Any]:
    """Create a new durable attempt for a terminally failed job.

    The failed row remains immutable history. A fresh idempotency key and job
    id prevent the original terminal record from suppressing the retry.
    """
    store = getattr(jobs, "store", jobs)
    original = store.detail(job_id)
    if original is None:
        raise KeyError("job not found")
    if original.get("status") != "failed":
        raise ValueError("only failed jobs can be retried")
    kind = str(original.get("kind") or "")
    handlers = getattr(jobs, "handlers", {})
    if handlers and kind not in handlers:
        raise ValueError(f"no registered handler for job kind {kind!r}")
    retry_key = f"manual-retry:{job_id}:{uuid.uuid4().hex}"
    enqueue = getattr(jobs, "enqueue", None)
    if callable(enqueue):
        created = enqueue(kind, original.get("payload") or {},
                          idempotency_key=retry_key,
                          max_attempts=max(1, int(original.get("max_attempts") or 3)))
        task = get_task(jobs, str(created["job_id"]))
    else:
        created = store.enqueue(
            kind, original.get("payload") or {},
            idempotency_key=retry_key,
            max_attempts=max(1, int(original.get("max_attempts") or 3)))
        task = get_task(jobs, created.job_id)
    if task is None:
        raise RuntimeError("retry job was enqueued but could not be read back")
    return {"schema_version": SCHEMA_VERSION, "task": task,
            "retried_from": job_id}
