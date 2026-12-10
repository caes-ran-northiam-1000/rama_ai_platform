"""Mission↔job bridge — the ``v5.research_mission_run`` Sydney job kind.

This is the worker-side half of the Part-3 mission/task bridge:

- :func:`make_handler` builds a ``(payload, ctx=None) -> Mapping`` handler
  compatible with ``SydneyJobRuntime.handlers`` / ``WorkerPool`` (same
  convention as ``v4.research.jobs.make_handler``). It runs
  ``ResearchMissionRunner.run`` inside ``asyncio.run`` on the worker
  thread and honours cooperative cancellation via ``ctx``.
- :func:`register_handler` is the lazy-registration pattern mirrored from
  ``routers/v4_research.py::_ensure_job_handler``: patch
  ``jobs.handlers`` AND the live ``WorkerPool`` copies
  (``pool.handlers`` / ``pool._takes_ctx``), starting the pool when the
  runtime was built after lifespan.
- :func:`enqueue_mission` dispatches a mission run with the deterministic
  idempotency key ``v5.research_mission_run:<mission_id>`` — the same key
  :meth:`ResearchMissionService._mission_job` uses for cancel propagation
  and :meth:`ResearchMissionService.job_link` for linkage queries.

No second store: mission rows stay in ``v5_research.sqlite3``; the job row
lives in ``sydney_jobs.sqlite3`` exactly like every other durable job.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any
from collections.abc import Callable, Mapping

from ...v4.missions._common import Principal
from .service import MISSION_JOB_KIND, mission_job_key

log = logging.getLogger(__name__)

__all__ = [
    "MISSION_JOB_KIND",
    "mission_job_key",
    "principal_payload",
    "principal_from_payload",
    "make_handler",
    "register_handler",
    "enqueue_mission",
]


def principal_payload(p: Principal) -> dict[str, Any]:
    """JSON-safe principal for the job payload (worker rebuilds it)."""
    return {
        "tenant_id": str(getattr(p, "tenant_id", "") or ""),
        "user_id": str(getattr(p, "user_id", "") or ""),
        "workspace_ids": [str(w) for w in
                          (getattr(p, "workspace_ids", None) or ())],
        "is_admin": bool(getattr(p, "is_admin", False)),
    }


def principal_from_payload(data: Mapping[str, Any] | None) -> Principal:
    data = dict(data or {})
    return Principal(
        tenant_id=str(data.get("tenant_id") or "default"),
        user_id=str(data.get("user_id") or ""),
        workspace_ids=tuple(
            str(w) for w in (data.get("workspace_ids") or ())),
        is_admin=bool(data.get("is_admin")),
    )


def _ctx_raise(ctx: Any) -> None:
    raise_cancelled = getattr(ctx, "raise_if_cancelled", None)
    if callable(raise_cancelled):
        raise_cancelled()


async def _await_result(awaitable: Any) -> Any:
    return await awaitable


def make_handler(
    service: Any,
    runner: Any,
) -> Callable[[Mapping[str, Any], Any], Mapping[str, Any]]:
    """Build the ``v5.research_mission_run`` job handler.

    Parameters
    ----------
    service:
        :class:`ResearchMissionService` (kept for symmetry/future use —
        the runner already owns it).
    runner:
        :class:`ResearchMissionRunner` (or any object with
        ``async run(principal, mission_id) -> Mapping``).

    Payload::

        {"mission_id": "rm_...", "principal": {tenant_id, user_id,
         workspace_ids, is_admin}}

    The handler is synchronous (worker-thread convention): it drives the
    runner coroutine via ``asyncio.run`` — the same pattern
    ``v4.research.jobs.make_handler`` uses for ``ResearchPipeline.run``.
    """
    del service  # runner owns the service; accepted for wiring symmetry

    def handler(payload: Mapping[str, Any],
                ctx: Any = None) -> Mapping[str, Any]:
        _ctx_raise(ctx)
        mission_id = str(payload.get("mission_id") or "")
        if not mission_id:
            raise ValueError("v5.research_mission_run requires mission_id")
        principal = principal_from_payload(payload.get("principal"))

        maybe = runner.run(principal, mission_id)
        if inspect.isawaitable(maybe):
            mission = asyncio.run(_await_result(maybe))
        else:
            mission = maybe
        _ctx_raise(ctx)
        mission = dict(mission or {})
        return {
            "job_kind": MISSION_JOB_KIND,
            "mission_id": mission_id,
            "status": mission.get("status"),
            "run_id": mission.get("run_id"),
        }

    handler.job_kind = MISSION_JOB_KIND  # type: ignore[attr-defined]
    return handler


def register_handler(jobs: Any, handler: Callable) -> Callable:
    """Register ``handler`` on a Sydney job runtime + live worker pool.

    Mirrors ``routers/v4_research.py::_ensure_job_handler``: the runtime's
    ``handlers`` map is what ``enqueue`` validates against, but a running
    ``WorkerPool`` copied the map at ``start()`` — patch ``pool.handlers``
    and ``pool._takes_ctx`` too, and start the pool when the runtime was
    built lazily after lifespan.
    """
    kind = str(getattr(handler, "job_kind", None) or MISSION_JOB_KIND)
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
                log.warning("v5.research_mission_run: job workers failed "
                            "to start", exc_info=True)
    return handler


def enqueue_mission(
    jobs: Any,
    mission_id: str,
    principal: Principal,
    *,
    max_attempts: int = 1,
    extra_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Enqueue ``v5.research_mission_run`` for ``mission_id``.

    Uses the deterministic idempotency key
    ``v5.research_mission_run:<mission_id>``: JobStore returns the existing
    job on key collision, so a mission has at most one run job — the same
    key the service's cancel-propagation and ``job_link`` lookup use.
    """
    payload: dict[str, Any] = {
        "mission_id": str(mission_id),
        "principal": principal_payload(principal),
    }
    if extra_payload:
        payload.update(dict(extra_payload))
    return jobs.enqueue(
        MISSION_JOB_KIND,
        payload,
        idempotency_key=mission_job_key(str(mission_id)),
        max_attempts=max_attempts,
    )
