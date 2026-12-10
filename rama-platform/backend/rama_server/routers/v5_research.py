"""V5 research-mission HTTP surface — ``/api/v5/research/missions*``.

Thin adapter over the landed ``rama_server.v5.research`` package
(``ResearchMissionService`` lifecycle + approval gate,
``ResearchMissionStore`` on ``<data_root>/v5_research.sqlite3``,
``ResearchMissionRunner`` five-step driver) — wired in
``routers/v4_research.py::_mission_state`` so missions share the ONE V4
research pipeline (``V4PipelineExecutor``), the ``v4_research_runs`` store
and the Sydney ``v5.research_mission_run`` job kind. No second research
engine, no second store.

Gated by ``v5.research_missions`` (404 while off — the surface does not
exist) and ``require_user`` via ``require_scope`` deps (session users
unaffected; API keys need ``knowledge:read`` / ``knowledge:write`` — the
same convention as ``v5_intake``/``v5_context``).

Endpoints::

    POST /api/v5/research/missions              create (draft)
    GET  /api/v5/research/missions              list (owner/workspace scoped)
    GET  /api/v5/research/missions/{id}         detail (+ steps + job_link)
    POST /api/v5/research/missions/{id}/run     enqueue v5.research_mission_run
    GET  /api/v5/research/missions/{id}/job-link  mission↔job linkage

Error contract: ``MissionNotFoundError`` → 404, ``InvalidTransition`` →
409, ``ApprovalRequiredError``/``ValueError`` → 400.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..security import Principal, require_scope
from ..v4 import http as v4http
from ..v5.flags import flag_enabled
from ..v5.research import (
    ApprovalRequiredError,
    InvalidTransition,
    MissionNotFoundError,
)
from . import v4_research

router = APIRouter(prefix="/api/v5/research", tags=["v5-research"])

MISSION_FLAG = "v5.research_missions"

read_dep = require_scope("knowledge:read")
write_dep = require_scope("knowledge:write")

_RUNNABLE_STATUSES = frozenset({"draft", "planned"})


def require_research_missions(request: Request) -> None:
    """404 while the flag is off — flags gate availability, not authz."""
    if not flag_enabled(request.app.state.settings, MISSION_FLAG):
        raise HTTPException(status_code=404, detail="Not found.")


def _missions(request: Request) -> dict[str, Any]:
    """Mission service bundle (cached on ``app.state.v5_research_state``).

    Shares ``v4_research``'s research state — the mission runner's executor
    is the same ``ResearchPipeline`` the ``/api/v4/research/*`` surface
    uses, and the claim ledger (when ``v5.claim_evidence`` is on) is the
    shared ``app.state.v5_claim_ledger`` instance.
    """
    rstate = v4_research._research_state(request)
    return v4_research._mission_state(request, rstate)


def _principal(request: Request, p: Principal) -> Any:
    """HTTP principal → ``v4.missions._common.Principal`` (tenant-scoped)."""
    return v4http.scope_principal(p, v4http.v4_tenant(request))


def _map_errors(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except MissionNotFoundError:
        raise HTTPException(404, "Research mission not found.") from None
    except InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from None
    except ApprovalRequiredError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------
class MissionCreate(BaseModel):
    """``{question, title?, scope?, evidence_requirements?, project_id?,
    workspace_id?, mission_id?}`` — mission shape per Phase-3 spec §2.1."""
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=8000)
    title: str | None = Field(default=None, max_length=300)
    scope: dict[str, Any] | None = None
    evidence_requirements: dict[str, Any] | None = None
    project_id: str | None = Field(default=None, max_length=200)
    workspace_id: str | None = Field(default=None, max_length=200)
    mission_id: str | None = Field(default=None, max_length=200)


class MissionProjectLink(BaseModel):
    project_id: str | None = Field(default=None, max_length=200)


class MissionCancel(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class MissionReviewRequest(BaseModel):
    action: Literal["publish", "export"] = "publish"
    purpose: str = Field(min_length=1, max_length=2000)
    consequence: str = Field(min_length=1, max_length=2000)
    approver_id: str | None = Field(default=None, max_length=200)
    expires_at: str | None = Field(default=None, max_length=80)


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------
@router.post("/missions", status_code=201)
def mission_create(body: MissionCreate, request: Request,
                   p: Principal = Depends(write_dep)) -> dict:
    require_research_missions(request)
    workspace_id = v4http.require_workspace_scope(p, body.workspace_id)
    # Resolve collection scope at creation time, while the authenticated
    # principal is available. The durable worker must never trust raw
    # collection IDs stored in a mission payload.
    scope = dict(body.scope or {})
    requested_collections = scope.get("collection_ids", [])
    if not isinstance(requested_collections, list):
        raise HTTPException(422, "scope.collection_ids must be a list.")
    from .chat import visible_collection_ids
    scope["collection_ids"] = visible_collection_ids(
        request, p, [str(cid) for cid in requested_collections])
    if body.project_id:
        rt = getattr(request.app.state, "sydney", None)
        ws = getattr(rt, "workspace", None) if rt is not None else None
        if ws is None or not getattr(rt, "flags", {}).get("sydney_projects_v1"):
            raise HTTPException(status_code=404, detail="Projects are unavailable.")
        try:
            ws.projects.get_project(body.project_id, p.user_id)
        except KeyError:
            access = ws.projects.project_access(body.project_id, p.user_id)
            if access is None or access["role"] not in ("owner", "admin"):
                raise HTTPException(status_code=404,
                                    detail="Project not found.") from None
    mstate = _missions(request)
    mission = _map_errors(
        mstate["service"].create,
        _principal(request, p),
        question=body.question,
        title=body.title or "",
        scope=scope,
        evidence_requirements=body.evidence_requirements,
        project_id=body.project_id,
        workspace_id=workspace_id,
        mission_id=body.mission_id,
    )
    return {"mission": mission, "schema_version": "v5.contracts/1"}


@router.get("/missions")
def mission_list(request: Request,
                 status: str | None = Query(default=None, max_length=40),
                 workspace_id: str | None = Query(default=None, max_length=200),
                 limit: int = Query(default=50, ge=1, le=500),
                 p: Principal = Depends(read_dep)) -> dict:
    require_research_missions(request)
    workspace_id = v4http.require_workspace_scope(p, workspace_id)
    mstate = _missions(request)
    missions = _map_errors(
        mstate["service"].list,
        _principal(request, p),
        status=status, workspace_id=workspace_id, limit=limit)
    return {"missions": missions, "count": len(missions),
            "schema_version": "v5.contracts/1"}


@router.get("/missions/{mission_id}")
def mission_get(mission_id: str, request: Request,
                p: Principal = Depends(read_dep)) -> dict:
    require_research_missions(request)
    mstate = _missions(request)
    mission = _map_errors(mstate["service"].get,
                          _principal(request, p), mission_id)
    return {"mission": mission, "schema_version": "v5.contracts/1"}


@router.patch("/missions/{mission_id}/project")
def mission_set_project(mission_id: str, body: MissionProjectLink,
                       request: Request,
                       p: Principal = Depends(write_dep)) -> dict:
    require_research_missions(request)
    if body.project_id:
        rt = getattr(request.app.state, "sydney", None)
        ws = getattr(rt, "workspace", None) if rt is not None else None
        if ws is None or not getattr(rt, "flags", {}).get("sydney_projects_v1"):
            raise HTTPException(status_code=404, detail="Projects are unavailable.")
        try:
            ws.projects.get_project(body.project_id, p.user_id)
        except KeyError:
            access = ws.projects.project_access(body.project_id, p.user_id)
            if access is None or access["role"] not in ("owner", "admin"):
                raise HTTPException(status_code=404,
                                    detail="Project not found.") from None
    mstate = _missions(request)
    try:
        mission = mstate["service"].set_project(
            _principal(request, p), mission_id, body.project_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Mission not found.") from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    return {"mission": mission, "schema_version": "v5.contracts/1"}


@router.get("/missions/{mission_id}/job-link")
def mission_job_link(mission_id: str, request: Request,
                     p: Principal = Depends(read_dep)) -> dict:
    """Queryable mission→durable-job linkage (no extra mission column)."""
    require_research_missions(request)
    mstate = _missions(request)
    link = _map_errors(mstate["service"].job_link,
                       _principal(request, p), mission_id)
    return {"job_link": link, "schema_version": "v5.contracts/1"}


@router.post("/missions/{mission_id}/run")
async def mission_run(mission_id: str, request: Request,
                      p: Principal = Depends(write_dep)) -> dict:
    """Enqueue ``v5.research_mission_run`` for a draft/planned mission.

    Delegates to ``v4_research.dispatch_mission_run`` so dispatch shares
    the lazy handler registration, the Sydney job runtime probe and the
    mission↔job idempotency key — 404 flag-off, 503 runtime-down.
    """
    require_research_missions(request)
    mstate = _missions(request)
    vp = _principal(request, p)
    # Early scope/state check: 404 for invisible missions, 409 for
    # missions the runner would reject anyway (terminal/awaiting states).
    mission = _map_errors(mstate["service"].get, vp, mission_id)
    if str(mission.get("status") or "") not in _RUNNABLE_STATUSES:
        raise HTTPException(
            409, f"Mission is {mission.get('status')}; only "
                 f"{sorted(_RUNNABLE_STATUSES)} missions can run.")
    job = await v4_research.dispatch_mission_run(request, p, mission_id)
    return {"mission_id": mission_id, "job": job,
            "schema_version": "v5.contracts/1"}


@router.post("/missions/{mission_id}/cancel")
def mission_cancel(mission_id: str, body: MissionCancel,
                   request: Request,
                   p: Principal = Depends(write_dep)) -> dict:
    require_research_missions(request)
    mission = _map_errors(_missions(request)["service"].cancel,
                          _principal(request, p), mission_id,
                          note=body.note)
    return {"mission": mission, "schema_version": "v5.contracts/1"}


@router.get("/missions/{mission_id}/approvals")
def mission_approvals(mission_id: str, request: Request,
                      status: str | None = Query(default=None, max_length=40),
                      p: Principal = Depends(read_dep)) -> dict:
    require_research_missions(request)
    approvals = _map_errors(_missions(request)["service"].list_approvals,
                            _principal(request, p), mission_id, status=status)
    return {"approvals": approvals, "schema_version": "v5.contracts/1"}


@router.post("/missions/{mission_id}/approvals", status_code=201)
def mission_request_review(mission_id: str, body: MissionReviewRequest,
                           request: Request,
                           p: Principal = Depends(write_dep)) -> dict:
    require_research_missions(request)
    approval = _map_errors(
        _missions(request)["service"].request_action,
        _principal(request, p), mission_id, body.action,
        purpose=body.purpose, consequence=body.consequence,
        approver_id=body.approver_id, expires_at=body.expires_at)
    return {"approval": approval, "schema_version": "v5.contracts/1"}
