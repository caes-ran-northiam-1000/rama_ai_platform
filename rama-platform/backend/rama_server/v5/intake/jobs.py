"""Intake↔job bridge — the ``v5.intake_index`` Sydney job kind.

Worker-side half of the Part-3 mission-adopt work: the ``index`` action
(parse → chunk → embed → add_chunks via ``rag.ingest.ingest_path``) is the
long pole of source intake, so when ``sydney_jobs_v1`` is on the router
enqueues it on ``SydneyJobRuntime`` instead of awaiting it in-request.
The synchronous in-request path remains the fallback when the runtime is
absent — flag-off behavior is byte-for-byte unchanged.

- :func:`make_handler` builds a ``(payload, ctx=None) -> Mapping`` handler
  compatible with ``SydneyJobRuntime.handlers`` / ``WorkerPool`` (same
  convention as ``v5.research.jobs.make_handler``). The handler is
  synchronous: it drives ``SourceIntakeService.index_source`` (a
  coroutine) via ``asyncio.run`` on the worker thread — the same pattern
  ``sydney.jobs_runtime`` uses for ``ingest_path``.
- :func:`register_handler` mirrors the ``_ensure_job_handler`` lazy
  pattern: patch ``jobs.handlers`` AND the live ``WorkerPool`` copies
  (``pool.handlers`` / ``pool._takes_ctx``), starting the pool when the
  runtime was built after lifespan.
- :func:`enqueue_index` dispatches with the deterministic idempotency key
  ``v5.intake_index:<source_id>`` — re-indexing the same source while a
  job is queued returns the existing job row (index itself is idempotent:
  an already-``ready`` document short-circuits inside the service).

No second store: source/snapshot/document rows stay in the intake +
knowledge stores; provenance still lands in ``v5_parse.sqlite3`` inside
the service call.
"""
from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any
from collections.abc import Callable, Mapping

log = logging.getLogger(__name__)

INTAKE_INDEX_JOB_KIND = "v5.intake_index"
INTAKE_INDEX_JOB_PREFIX = "v5.intake_index:"


def intake_index_key(source_id: str) -> str:
    """Deterministic idempotency key for one source's index run."""
    return f"{INTAKE_INDEX_JOB_PREFIX}{source_id}"


def _principal_from_payload(data: Mapping[str, Any] | None) -> Any:
    """Rebuild the minimal principal surface ``index_source`` needs.

    ``SourceIntakeService._authorize`` reads ``user_id`` and ``is_admin``
    only; a ``SimpleNamespace`` keeps the worker payload JSON-safe without
    dragging the HTTP ``Principal`` (which wraps the user dict) along.
    """
    data = dict(data or {})
    return SimpleNamespace(
        user_id=str(data.get("user_id") or ""),
        is_admin=bool(data.get("is_admin")),
    )


def principal_payload(principal: Any) -> dict[str, Any]:
    """JSON-safe principal slice for the job payload."""
    return {
        "user_id": str(getattr(principal, "user_id", "") or ""),
        "is_admin": bool(getattr(principal, "is_admin", False)),
    }


async def _await_result(awaitable: Any) -> Any:
    return await awaitable


def make_handler(
    service_factory: Callable[[], Any],
    index: Any,
    models: Any,
    embedding_model: str,
) -> Callable[[Mapping[str, Any], Any], Mapping[str, Any]]:
    """Build the ``v5.intake_index`` job handler.

    Parameters
    ----------
    service_factory:
        Zero-arg callable returning a fresh
        :class:`SourceIntakeService` — called per job so sqlite stores
        (intake + parse provenance) live on the worker thread that uses
        them.
    index, models:
        The live ``KnowledgeIndex`` / ``ModelManager`` (same objects the
        synchronous path uses — worker-thread sqlite access is the
        established ``sydney.jobs_runtime`` convention).
    embedding_model:
        Embedding model name resolved at enqueue time
        (``pipeline._embedding_model_name``).

    Payload::

        {"source_id": "src_...", "principal": {user_id, is_admin}}
    """

    def handler(payload: Mapping[str, Any],
                ctx: Any = None) -> Mapping[str, Any]:
        raise_cancelled = getattr(ctx, "raise_if_cancelled", None)
        if callable(raise_cancelled):
            raise_cancelled()
        source_id = str((payload or {}).get("source_id") or "")
        if not source_id:
            raise ValueError("v5.intake_index requires source_id")
        principal = _principal_from_payload(
            (payload or {}).get("principal"))
        service = service_factory()
        maybe = service.index_source(
            source_id, principal, index, models, embedding_model)
        if asyncio.iscoroutine(maybe):
            out = asyncio.run(_await_result(maybe))
        else:
            out = maybe
        if callable(raise_cancelled):
            raise_cancelled()
        out = dict(out or {})
        return {
            "job_kind": INTAKE_INDEX_JOB_KIND,
            "source_id": source_id,
            "action": out.get("action", "index"),
            "status": out.get("status"),
            "document_id": out.get("document_id"),
            "already_indexed": bool(out.get("already_indexed")),
            "ingest_status": ((out.get("ingest") or {}).get("status")
                              if isinstance(out.get("ingest"), Mapping)
                              else None),
        }

    handler.job_kind = INTAKE_INDEX_JOB_KIND  # type: ignore[attr-defined]
    return handler


def register_handler(jobs: Any, handler: Callable) -> Callable:
    """Register ``handler`` on a Sydney job runtime + live worker pool.

    Mirrors ``v5.research.jobs.register_handler`` /
    ``routers/v4_research.py::_ensure_job_handler``: patch
    ``jobs.handlers`` plus the live ``WorkerPool`` copies, start the pool
    when the runtime was built lazily after lifespan.
    """
    kind = str(getattr(handler, "job_kind", None) or INTAKE_INDEX_JOB_KIND)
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
            takes_ctx[kind] = True  # make_handler(payload, ctx=None)
    if getattr(jobs, "pool", None) is None:
        start = getattr(jobs, "start", None)
        if callable(start):
            try:
                start()
            except Exception:  # noqa: BLE001 - enqueue still queues
                log.warning("v5.intake_index: job workers failed to start",
                            exc_info=True)
    return handler


def enqueue_index(
    jobs: Any,
    source_id: str,
    principal: Any,
    *,
    max_attempts: int = 1,
) -> dict[str, Any]:
    """Enqueue ``v5.intake_index`` for ``source_id``.

    Uses the deterministic idempotency key ``v5.intake_index:<source_id>``:
    JobStore returns the existing job on key collision, so a source has at
    most one queued/running index job — matching the service's own
    idempotent re-index semantics.
    """
    return jobs.enqueue(
        INTAKE_INDEX_JOB_KIND,
        {"source_id": str(source_id),
         "principal": principal_payload(principal)},
        idempotency_key=intake_index_key(str(source_id)),
        max_attempts=max_attempts,
    )
