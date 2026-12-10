"""v4 automation HTTP surface — ``/api/v4/automation/*``.

Thin FastAPI adapter over ``rama_server.v4.automation``:

- ``WorkflowService`` (CRUD + run history) over a dedicated sqlite store at
  ``<data_root>/v4_automation.sqlite3`` — the same path
  ``v4.automation.engine.make_handlers`` resolves for the
  ``v4.workflow_tick`` / ``v4.workflow_run`` job kinds.
- ``WorkflowEngine`` for manual runs (``trigger_manual`` /
  ``run_workflow``) — actions resolve against the agent ``ToolRegistry``,
  policy-gated deny-by-default, approval-gated actions park the run in
  ``awaiting_approval`` (the ``v4.missions.approvals`` service is wired in
  per request so gates can actually be satisfied).

Gated by ``v4_core_v1`` via ``v4.http`` helpers — 404 while disabled, same
posture as the other v4 routers. Errors use the platform ``{"detail": ...}``
shape; automation domain errors are mapped locally (404/409/400) because
``v4.http._exc_map`` does not know the automation exception types.

Mount (parent-owned)::

    from .routers import v4_auto
    app.include_router(v4_auto.automation_router)
"""
from __future__ import annotations

from ..data_paths import store_path
import functools
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal
from ..v4 import http as v4http
from ..v4.automation import (
    WorkflowConflictError,
    WorkflowDefinitionError,
    WorkflowEngine,
    WorkflowError,
    WorkflowNotFoundError,
    WorkflowService,
)

automation_router = APIRouter(tags=["v4-automation"])
# Convention alias so ``include_router(routers.v4_auto.router)`` also works.
router = automation_router

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# error mapping (automation exceptions are not in v4.http._exc_map)
# ---------------------------------------------------------------------------

def _auto_api(fn):
    """Like ``v4http.v4_api`` but maps the automation domain errors."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except HTTPException:
            raise
        except WorkflowNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except WorkflowConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (WorkflowDefinitionError, WorkflowError, ValueError) as exc:
            raise HTTPException(
                status_code=400, detail=str(exc) or "bad request") from exc
    return wrapper


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class WorkflowRunBody(BaseModel):
    payload: dict[str, Any] | None = None
    # Manual runs may target a disabled workflow only when forced; default
    # mirrors ``WorkflowEngine.trigger_manual`` (force=True) so an explicit
    # POST /run always executes — the enabled flag gates *triggers*, not
    # operator intent.
    force: bool = True


class WorkflowPatch(BaseModel):
    name: str | None = Field(default=None, max_length=300)
    enabled: bool | None = None


# ---------------------------------------------------------------------------
# service factories
# ---------------------------------------------------------------------------

def _db_path(request: Request) -> Path:
    """Dedicated automation store (matches ``engine.make_handlers`` default)."""
    return store_path(request.app.state.settings.data_root, "v4", "v4_automation.sqlite3")


@contextmanager
def _workflow_service(request: Request) -> Iterator[WorkflowService]:
    with WorkflowService(_db_path(request)) as svc:
        yield svc


@contextmanager
def _engine(request: Request) -> Iterator[WorkflowEngine]:
    """Per-request engine over the automation store + live approvals.

    The approvals service is opened on the shared ``v4.sqlite3`` so
    approval-gated workflow actions can find/create real grants; it is
    closed when the context exits. ``WorkflowEngine`` does not own the
    ``WorkflowService`` we hand it, so closing is handled by the contexts.
    """
    with _workflow_service(request) as svc, \
            v4http.approval_service(request) as approvals:
        yield WorkflowEngine(service=svc, approvals=approvals)


def _tenant(request: Request) -> str:
    return v4http.v4_tenant(request)


# ---------------------------------------------------------------------------
# ownership scoping (F2: tenant is shared "default" — created_by is the
# per-user boundary; runs inherit their workflow's ownership)
# ---------------------------------------------------------------------------

def _workflow_visible(wf: dict[str, Any], p: Principal) -> bool:
    """Owner check. ``created_by`` NULL (rows predating owner tracking)
    fails closed for non-admins; admins see the whole tenant."""
    return p.is_admin or wf.get("created_by") == p.user_id


def _get_workflow_or_404(svc: WorkflowService, tenant: str,
                         workflow_id: str, p: Principal) -> dict[str, Any]:
    """Fetch a workflow; 404 on missing *or* foreign-owned (no leak)."""
    wf = svc.get(tenant, workflow_id)  # WorkflowNotFoundError -> 404
    if not _workflow_visible(wf, p):
        raise HTTPException(status_code=404, detail="Not found.")
    return wf


def _run_visible(svc: WorkflowService, tenant: str,
                 run: dict[str, Any], p: Principal) -> bool:
    """Runs inherit workflow ownership; also enforce the tenant stamp
    (``get_run`` is id-keyed only). Orphaned runs (workflow deleted) are
    admin-readable only."""
    if run.get("tenant_id") != tenant:
        return False
    try:
        wf = svc.get(tenant, str(run.get("workflow_id")))
    except WorkflowNotFoundError:
        return p.is_admin
    return _workflow_visible(wf, p)


# ---------------------------------------------------------------------------
# workflow CRUD
# ---------------------------------------------------------------------------

@automation_router.post("/api/v4/automation/workflows", status_code=201)
@_auto_api
def automation_workflow_create(request: Request,
                                body: dict[str, Any],
                                p: Principal = Auth) -> dict:
    if not isinstance(body, dict):
        raise HTTPException(status_code=400,
                            detail="workflow definition must be a JSON object")
    with _workflow_service(request) as svc:
        return svc.create(body, tenant_id=_tenant(request),
                          created_by=p.user_id)


@automation_router.get("/api/v4/automation/workflows")
@_auto_api
def automation_workflow_list(request: Request,
                             enabled: bool | None = Query(default=None),
                             limit: int = Query(default=200, ge=1, le=1000),
                             p: Principal = Auth) -> dict:
    with _workflow_service(request) as svc:
        items = svc.list(_tenant(request), enabled=enabled, limit=limit)
        if not p.is_admin:
            # Non-admins only see workflows they created (created_by NULL
            # fails closed).
            items = [w for w in items if w.get("created_by") == p.user_id]
    return {"items": items, "count": len(items)}


@automation_router.get("/api/v4/automation/workflows/{workflow_id}")
@_auto_api
def automation_workflow_get(workflow_id: str, request: Request,
                            p: Principal = Auth) -> dict:
    with _workflow_service(request) as svc:
        return _get_workflow_or_404(svc, _tenant(request), workflow_id, p)


@automation_router.put("/api/v4/automation/workflows/{workflow_id}")
@_auto_api
def automation_workflow_replace(workflow_id: str, request: Request,
                                body: dict[str, Any],
                                p: Principal = Auth) -> dict:
    """Replace the stored definition (``workflow_id`` may be omitted — the
    path id wins; a mismatched id is a 409)."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400,
                            detail="workflow definition must be a JSON object")
    merged = dict(body)
    merged.setdefault("workflow_id", workflow_id)
    with _workflow_service(request) as svc:
        _get_workflow_or_404(svc, _tenant(request), workflow_id, p)
        return svc.update(_tenant(request), workflow_id, definition=merged)


@automation_router.patch("/api/v4/automation/workflows/{workflow_id}")
@_auto_api
def automation_workflow_patch(workflow_id: str, body: WorkflowPatch,
                              request: Request,
                              p: Principal = Auth) -> dict:
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update.")
    with _workflow_service(request) as svc:
        _get_workflow_or_404(svc, _tenant(request), workflow_id, p)
        return svc.update(_tenant(request), workflow_id, **fields)


@automation_router.post("/api/v4/automation/workflows/{workflow_id}/enable")
@_auto_api
def automation_workflow_enable(workflow_id: str, request: Request,
                               p: Principal = Auth) -> dict:
    with _workflow_service(request) as svc:
        _get_workflow_or_404(svc, _tenant(request), workflow_id, p)
        return svc.set_enabled(_tenant(request), workflow_id, True)


@automation_router.post("/api/v4/automation/workflows/{workflow_id}/disable")
@_auto_api
def automation_workflow_disable(workflow_id: str, request: Request,
                                p: Principal = Auth) -> dict:
    with _workflow_service(request) as svc:
        _get_workflow_or_404(svc, _tenant(request), workflow_id, p)
        return svc.set_enabled(_tenant(request), workflow_id, False)


@automation_router.delete("/api/v4/automation/workflows/{workflow_id}")
@_auto_api
def automation_workflow_delete(workflow_id: str, request: Request,
                               p: Principal = Auth) -> dict:
    with _workflow_service(request) as svc:
        _get_workflow_or_404(svc, _tenant(request), workflow_id, p)
        svc.delete(_tenant(request), workflow_id)
    return {"deleted": True, "workflow_id": workflow_id}


# ---------------------------------------------------------------------------
# runs
# ---------------------------------------------------------------------------

@automation_router.post("/api/v4/automation/workflows/{workflow_id}/run")
@_auto_api
def automation_workflow_run(workflow_id: str, request: Request,
                            body: WorkflowRunBody | None = None,
                            p: Principal = Auth) -> dict:
    """Execute one manual run inline (bounded by the definition's limits).

    Approval-gated actions park the run in ``awaiting_approval``; resume by
    deciding the approval via ``/api/v4/approvals/{id}/decide`` then
    re-running or scheduling.
    """
    body = body or WorkflowRunBody()
    with _engine(request) as engine:
        # Runs inherit workflow ownership — gate before executing.
        _get_workflow_or_404(engine.service, _tenant(request),
                             workflow_id, p)
        run = engine.trigger_manual(
            workflow_id,
            payload=body.payload,
            tenant_id=_tenant(request),
            force=body.force,
        )
    return run


@automation_router.get("/api/v4/automation/workflows/{workflow_id}/runs")
@_auto_api
def automation_workflow_runs(workflow_id: str, request: Request,
                             status: str | None = Query(default=None,
                                                        max_length=40),
                             limit: int = Query(default=50, ge=1, le=500),
                             p: Principal = Auth) -> dict:
    with _workflow_service(request) as svc:
        _get_workflow_or_404(svc, _tenant(request), workflow_id, p)
        items = svc.list_runs(workflow_id, tenant_id=_tenant(request),
                             status=status, limit=limit)
    return {"items": items, "count": len(items)}


@automation_router.get("/api/v4/automation/runs")
@_auto_api
def automation_run_list(request: Request,
                        workflow_id: str | None = Query(default=None,
                                                         max_length=200),
                        status: str | None = Query(default=None,
                                                   max_length=40),
                        limit: int = Query(default=50, ge=1, le=500),
                        p: Principal = Auth) -> dict:
    with _workflow_service(request) as svc:
        items = svc.list_runs(workflow_id, tenant_id=_tenant(request),
                             status=status, limit=limit)
        if not p.is_admin:
            # Cross-workflow run list: non-admins only see runs of
            # workflows they own.
            owned = {w["workflow_id"] for w in svc.list(_tenant(request))
                     if w.get("created_by") == p.user_id}
            items = [r for r in items if r.get("workflow_id") in owned]
    return {"items": items, "count": len(items)}


@automation_router.get("/api/v4/automation/runs/{run_id}")
@_auto_api
def automation_run_get(run_id: str, request: Request,
                       p: Principal = Auth) -> dict:
    with _workflow_service(request) as svc:
        run = svc.get_run(run_id)
        if run is None or not _run_visible(svc, _tenant(request), run, p):
            raise HTTPException(status_code=404,
                                detail=f"run {run_id!r} not found")
        steps = svc.list_steps(run_id)
    return {"run": run, "steps": steps}


@automation_router.get("/api/v4/automation/runs/{run_id}/steps")
@_auto_api
def automation_run_steps(run_id: str, request: Request,
                         p: Principal = Auth) -> dict:
    with _workflow_service(request) as svc:
        run = svc.get_run(run_id)
        if run is None or not _run_visible(svc, _tenant(request), run, p):
            raise HTTPException(status_code=404,
                                detail=f"run {run_id!r} not found")
        items = svc.list_steps(run_id)
    return {"items": items, "count": len(items)}


__all__ = ["automation_router", "router"]
