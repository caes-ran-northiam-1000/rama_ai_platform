"""Compute↔job bridge — the ``v5.compute_run`` Sydney job kind.

Worker-side half of the Part-3 mission-adopt work: long-running
``ComputeService.submit`` executions can run on ``SydneyJobRuntime``
worker threads when ``sydney_jobs_v1`` is on, while the router keeps the
synchronous in-request path as the fallback when the runtime is absent.

- :func:`make_handler` builds a ``(payload, ctx=None) -> Mapping`` handler
  compatible with ``SydneyJobRuntime.handlers`` / ``WorkerPool`` (same
  convention as ``v5.research.jobs.make_handler``). The handler is
  synchronous — ``ComputeService.submit`` already is — and honours
  cooperative cancellation via ``ctx``.
- :func:`register_handler` mirrors
  ``routers/v4_research.py::_ensure_job_handler`` / ``v5.research.jobs.
  register_handler``: patch ``jobs.handlers`` AND the live ``WorkerPool``
  copies (``pool.handlers`` / ``pool._takes_ctx``), starting the pool when
  the runtime was built after lifespan.
- :func:`enqueue_compute` dispatches a ``ComputationJob`` with the
  deterministic idempotency key ``v5.compute_run:<job_id>`` — JobStore
  returns the existing job row on key collision.

No second store: the ``ComputationJob`` contract travels inside the job
payload (JSON round-trip via ``model_dump``/``model_validate``); the
``ComputeResult`` artifact still lands in ``<data_root>/v5_compute`` via
the unchanged ``ComputeService._persist``.
"""
from __future__ import annotations

import logging
from typing import Any
from collections.abc import Callable, Mapping

from .contracts import ComputationJob

log = logging.getLogger(__name__)

COMPUTE_JOB_KIND = "v5.compute_run"
COMPUTE_JOB_PREFIX = "v5.compute_run:"


def compute_job_key(job_id: str) -> str:
    """Deterministic idempotency key for one computation job."""
    return f"{COMPUTE_JOB_PREFIX}{job_id}"


def make_handler(
    service_factory: Callable[[], Any],
) -> Callable[[Mapping[str, Any], Any], Mapping[str, Any]]:
    """Build the ``v5.compute_run`` job handler.

    Parameters
    ----------
    service_factory:
        Zero-arg callable returning a :class:`ComputeService` (or any
        object with ``submit(job) -> ComputeResult``). Called per job so
        the worker thread gets a service built in its own context —
        cheap (mkdir + executor) and avoids sharing request-scoped state.

    Payload::

        {"job": <ComputationJob.model_dump(mode="json")>}

    The handler re-validates the contract (``model_validate`` re-checks
    ``code_hash`` shape etc.); the executor re-verifies ``code_hash``
    against the spec before running, so a tampered payload fails closed.
    """

    def handler(payload: Mapping[str, Any],
                ctx: Any = None) -> Mapping[str, Any]:
        raise_cancelled = getattr(ctx, "raise_if_cancelled", None)
        if callable(raise_cancelled):
            raise_cancelled()
        raw_job = (payload or {}).get("job")
        if not isinstance(raw_job, Mapping):
            raise ValueError("v5.compute_run requires payload.job")
        job = ComputationJob.model_validate(dict(raw_job))
        service = service_factory()
        result = service.submit(job)
        if callable(raise_cancelled):
            raise_cancelled()
        # ComputeResult contract — tolerate a plain mapping too.
        if isinstance(result, Mapping):
            result_id = result.get("result_id")
            status = result.get("status")
        else:
            result_id = getattr(result, "result_id", None)
            status = getattr(result, "status", None)
        status_value = getattr(status, "value", status)
        return {
            "job_kind": COMPUTE_JOB_KIND,
            "job_id": job.job_id,
            "result_id": result_id,
            "status": status_value,
        }

    handler.job_kind = COMPUTE_JOB_KIND  # type: ignore[attr-defined]
    return handler


def register_handler(jobs: Any, handler: Callable) -> Callable:
    """Register ``handler`` on a Sydney job runtime + live worker pool.

    Mirrors ``v5.research.jobs.register_handler``: the runtime's
    ``handlers`` map is what ``enqueue`` validates against, but a running
    ``WorkerPool`` copied the map at ``start()`` — patch ``pool.handlers``
    and ``pool._takes_ctx`` too, and start the pool when the runtime was
    built lazily after lifespan.
    """
    kind = str(getattr(handler, "job_kind", None) or COMPUTE_JOB_KIND)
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
                log.warning("v5.compute_run: job workers failed to start",
                            exc_info=True)
    return handler


def enqueue_compute(
    jobs: Any,
    job: ComputationJob,
    *,
    max_attempts: int = 1,
) -> dict[str, Any]:
    """Enqueue ``v5.compute_run`` for ``job``.

    Uses the deterministic idempotency key ``v5.compute_run:<job_id>``:
    JobStore returns the existing job on key collision, so a computation
    job has at most one durable run.
    """
    return jobs.enqueue(
        COMPUTE_JOB_KIND,
        {"job": job.model_dump(mode="json")},
        idempotency_key=compute_job_key(job.job_id),
        max_attempts=max_attempts,
    )
