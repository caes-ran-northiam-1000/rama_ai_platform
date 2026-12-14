"""V5 task-runtime HTTP surface — /api/v5/tasks*.

WP-05 "runtime integration": a thin V5-facing read/cancel layer over the
EXISTING durable-job runtime (``app.state.sydney.jobs`` →
``SydneyJobRuntime``/``JobStore``). No new queue, no new worker pool, no new
storage — the same sqlite store and handlers back both ``/api/sydney/jobs*``
and this surface.

Gating: ``v5.task_runtime_v2`` (v5 FlagRegistry; config section ``v5``, key
``task_runtime_v2_v1``). Flag off → 404. Flag on but the underlying Sydney
job runtime is unavailable (``sydney_jobs_v1`` off or overlay missing) →
503, mirroring ``/api/sydney/jobs``.

Authz: admin-only, identical to ``/api/sydney/jobs*`` — job rows/payloads
can contain file paths and user ids, and cancel is a consequential action.
Nothing here bypasses or widens the existing authorization matrix.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..security import (Principal, require_admin, require_user,
                        require_verified)
from ..v5.flags import flag_enabled
from ..v5 import task_runtime as tr

router = APIRouter(tags=["v5-tasks"])

TASK_FLAG = "v5.task_runtime_v2"


def require_task_admin(request: Request) -> Principal:
    """Auth → flag → admin, in that order.

    ``require_admin`` alone resolves BEFORE the in-body flag check, so a
    flag-off non-admin got 403 — leaking that the route exists. Here the
    flag gate runs after authentication (anonymous callers still get 401,
    never a flag-dependent answer) but before the admin check, so flag-off
    404s uniformly for every authenticated caller.
    """
    p = require_user(request)
    if not flag_enabled(request.app.state.settings, TASK_FLAG):
        raise HTTPException(404, "Not Found.")
    return require_admin(require_verified(p))


def _jobs_runtime(request: Request) -> Any:
    """Flag gate + runtime resolution. 404 when the V5 flag is off; 503 when
    the underlying durable-job runtime is not available."""
    if not flag_enabled(request.app.state.settings, TASK_FLAG):
        raise HTTPException(404, "Not Found.")
    rt = getattr(request.app.state, "sydney", None)
    jobs = getattr(rt, "jobs", None) if rt is not None else None
    if jobs is None:
        raise HTTPException(
            status_code=503,
            detail="Task runtime unavailable (sydney job runtime disabled).")
    return jobs


@router.get("/api/v5/tasks")
def v5_tasks_list(request: Request,
                  status: str | None = Query(default=None, max_length=20),
                  kind: str | None = Query(default=None, max_length=100),
                  limit: int = Query(default=100, ge=1, le=1000),
                  p: Principal = Depends(require_task_admin)) -> dict:
    """List durable jobs (newest first) with per-state counts.

    Every lifecycle state is distinguishable in the payload: ``status`` /
    ``state`` carry queued|running|succeeded|failed|cancelled verbatim,
    ``terminal`` marks states that cannot transition, ``error`` is populated
    on failed jobs and ``result`` on succeeded ones.
    """
    jobs = _jobs_runtime(request)
    try:
        return tr.list_tasks(jobs, status=status, kind=kind, limit=limit)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/api/v5/tasks/{job_id}")
def v5_task_detail(job_id: str, request: Request,
                   p: Principal = Depends(require_task_admin)) -> dict:
    """Single job detail — full state incl. result/error/timestamps."""
    jobs = _jobs_runtime(request)
    task = tr.get_task(jobs, job_id)
    if task is None:
        raise HTTPException(404, "Job not found.")
    return {"schema_version": tr.SCHEMA_VERSION, "task": task}


@router.post("/api/v5/tasks/{job_id}/cancel")
def v5_task_cancel(job_id: str, request: Request,
                   p: Principal = Depends(require_task_admin)) -> dict:
    """Cancel a queued/running job (same semantics as /api/sydney/jobs).

    Queued → cancelled immediately; running → cooperative cancel_requested.
    Terminal jobs → 409; unknown → 404.
    """
    jobs = _jobs_runtime(request)
    try:
        return tr.cancel_task(jobs, job_id)
    except KeyError:
        raise HTTPException(404, "Job not found.") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/api/v5/tasks/{job_id}/retry")
def v5_task_retry(job_id: str, request: Request,
                  p: Principal = Depends(require_task_admin)) -> dict:
    """Re-enqueue a failed job as a new row, preserving the original record."""
    jobs = _jobs_runtime(request)
    try:
        return tr.retry_task(jobs, job_id)
    except KeyError:
        raise HTTPException(404, "Job not found.") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from None
