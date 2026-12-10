"""Sydney Workspace research-intelligence API — /api/sydney/workspace/*

Phase-3 endpoints: document comparison, timeline extraction, cross-document
contradiction candidates, and the aggregated findings view. All routes are
user-scoped (404 on foreign/missing projects and documents), gated by the
``sydney_intel_v1`` master flag; ``compare`` additionally requires
``sydney_summaries_v1`` because it makes LLM calls.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .....security import Principal, require_user
from ....integration import RamaSydneyRuntime
from ...routers.workspace import _project_access
from ..service import IntelService

router = APIRouter()

_INTEL_FLAG = "sydney_intel_v1"
_LLM_FLAG = "sydney_summaries_v1"  # reused for LLM-backed endpoints


def _runtime(request: Request) -> tuple[RamaSydneyRuntime, Any]:
    rt = getattr(request.app.state, "sydney", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="Sydney overlay is not enabled.")
    ws = rt.workspace
    if ws is None:
        raise HTTPException(status_code=404, detail="Sydney workspace is disabled.")
    return rt, ws


def _flag(rt: RamaSydneyRuntime, name: str) -> None:
    if not rt.flags.get(name):
        raise HTTPException(status_code=404, detail="Sydney feature is disabled.")


def _intel(request: Request) -> tuple[RamaSydneyRuntime, Any, IntelService]:
    rt, ws = _runtime(request)
    _flag(rt, _INTEL_FLAG)
    return rt, ws, IntelService(ws)


def _project_access_or_404(request: Request, ws: Any, rt: RamaSydneyRuntime,
                           project_id: str, user_id: str,
                           write: bool = False) -> tuple[Any, str]:
    """Org-aware project access (same matrix as the workspace router).

    Intel endpoints are read-only analyses, so callers pass ``write=False``:
    org members get read access, non-members get 404. Returns
    ``(project, scope_user_id)`` where ``scope_user_id`` is the owner's id
    for org-shared access so service calls stay in one consistent scope.
    """
    try:
        return _project_access(request, ws, rt, project_id, user_id,
                               write=write)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


class CompareRequest(BaseModel):
    document_ids: list[str] = Field(default_factory=list, max_length=20)
    aspect: str | None = Field(default=None, max_length=300)


class TimelineRequest(BaseModel):
    document_ids: list[str] = Field(default_factory=list, max_length=20)
    query: str | None = Field(default=None, max_length=500)


class ContradictionsRequest(BaseModel):
    document_ids: list[str] = Field(default_factory=list, max_length=20)


def _ids(body_ids: list[str]) -> list[str] | None:
    """Empty list means 'all project documents' for the heuristics."""
    return body_ids or None


@router.post("/projects/{project_id}/compare")
def compare_documents(project_id: str, body: CompareRequest,
                      request: Request,
                      p: Principal = Depends(require_user)) -> dict:
    rt, ws, svc = _intel(request)
    _flag(rt, _LLM_FLAG)
    _project, scope_uid = _project_access_or_404(
        request, ws, rt, project_id, p.user_id)
    try:
        return svc.compare(project_id, scope_uid, _ids(body.document_ids),
                           body.aspect)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/projects/{project_id}/timeline")
def project_timeline(project_id: str, body: TimelineRequest,
                     request: Request,
                     p: Principal = Depends(require_user)) -> dict:
    rt, ws, svc = _intel(request)
    _project, scope_uid = _project_access_or_404(
        request, ws, rt, project_id, p.user_id)
    return svc.timeline(project_id, scope_uid, _ids(body.document_ids),
                        body.query)


@router.post("/projects/{project_id}/contradictions")
def project_contradictions(project_id: str, body: ContradictionsRequest,
                           request: Request,
                           p: Principal = Depends(require_user)) -> dict:
    rt, ws, svc = _intel(request)
    _project, scope_uid = _project_access_or_404(
        request, ws, rt, project_id, p.user_id)
    return svc.contradictions(project_id, scope_uid,
                              _ids(body.document_ids))


@router.get("/projects/{project_id}/findings")
def project_findings(project_id: str, request: Request,
                     p: Principal = Depends(require_user)) -> dict:
    rt, ws, svc = _intel(request)
    _project, scope_uid = _project_access_or_404(
        request, ws, rt, project_id, p.user_id)
    return svc.findings(project_id, scope_uid)
