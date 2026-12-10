"""Sydney Workspace canvas API — /api/sydney/workspace/projects/{id}/canvas*

Per-project canvas document: typed items (question|claim|evidence|note|task|
deliverable) persisted as JSON in ``sydney_project_canvas``. All routes are
user-scoped (404 on foreign projects/items) and gated by the
``sydney_canvas_v1`` feature flag.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .....security import Principal, require_user
from ....integration import RamaSydneyRuntime
from ....notifications.service import notify_canvas_comment
from ...routers.workspace import _project_access
from ..service import (CanvasPermissionError, CanvasService,
                       CanvasValidationError)

router = APIRouter()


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


def _canvas(ws: Any) -> CanvasService:
    """Lazily attach one CanvasService per WorkspaceRuntime."""
    svc = getattr(ws, "_canvas_service", None)
    if svc is None:
        svc = CanvasService(ws.projects.path, ws.projects)
        ws._canvas_service = svc  # noqa: SLF001 - same-package cache
    return svc


def _project_access_or_404(request: Request, ws: Any, rt: RamaSydneyRuntime,
                           project_id: str, user_id: str,
                           write: bool = False) -> tuple[Any, str]:
    """Org-aware project access (same matrix as the workspace router).

    Returns ``(project, scope_user_id)`` — ``scope_user_id`` is the owner's id
    for org-shared access so canvas rows stay in one consistent scope.
    ``write=True`` requires owner or org-admin; plain members get 403.
    """
    try:
        return _project_access(request, ws, rt, project_id, user_id,
                               write=write)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


class CanvasPutRequest(BaseModel):
    items: list[Any] = Field(default_factory=list)


class ClaimEvidenceRequest(BaseModel):
    document_id: str | None = Field(default=None, max_length=100)
    chunk_id: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=2000)


class CanvasCommentRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def _author_name(p: Principal) -> str:
    """Best display name for comment attribution (accounts -> user_id)."""
    user = p.user or {}
    full = " ".join(part for part in
                    (user.get("first_name"), user.get("last_name")) if part)
    return (full or user.get("username") or user.get("display_name")
            or p.user_id)[:200]


@router.get("/projects/{project_id}/canvas")
def get_canvas(project_id: str, request: Request,
               p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_canvas_v1")
    _project, scope_uid = _project_access_or_404(
        request, ws, rt, project_id, p.user_id)
    return _canvas(ws).get_canvas(project_id, scope_uid)


@router.put("/projects/{project_id}/canvas")
def put_canvas(project_id: str, body: CanvasPutRequest, request: Request,
               p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_canvas_v1")
    _project, scope_uid = _project_access_or_404(
        request, ws, rt, project_id, p.user_id, write=True)
    try:
        return _canvas(ws).put_canvas(project_id, scope_uid, body.items)
    except CanvasValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/projects/{project_id}/canvas/claims/{claim_id}/evidence")
def add_claim_evidence(project_id: str, claim_id: str,
                       body: ClaimEvidenceRequest, request: Request,
                       p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_canvas_v1")
    _project, scope_uid = _project_access_or_404(
        request, ws, rt, project_id, p.user_id, write=True)
    try:
        return _canvas(ws).add_claim_evidence(
            project_id, scope_uid, claim_id,
            body.document_id, body.chunk_id, body.note)
    except CanvasValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except KeyError:
        raise HTTPException(status_code=404, detail="Canvas item not found.") from None


@router.post("/projects/{project_id}/canvas/items/{item_id}/comments")
def add_item_comment(project_id: str, item_id: str, body: CanvasCommentRequest,
                     request: Request,
                     p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_canvas_v1")
    project, scope_uid = _project_access_or_404(
        request, ws, rt, project_id, p.user_id, write=True)
    try:
        result = _canvas(ws).add_item_comment(
            project_id, scope_uid, item_id, body.text,
            author_name=_author_name(p), actor_id=p.user_id)
    except CanvasValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except KeyError:
        raise HTTPException(status_code=404, detail="Canvas item not found.") from None
    # best-effort: notify the project owner when someone else comments
    # (no-op for owner comments, private canvases, and flag-off)
    notify_canvas_comment(request.app.state, project, p.user_id,
                          project_id, item_id, body.text)
    return result


@router.delete("/projects/{project_id}/canvas/items/{item_id}/comments/{comment_id}")
def delete_item_comment(project_id: str, item_id: str, comment_id: str,
                        request: Request,
                        p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_canvas_v1")
    _project, scope_uid = _project_access_or_404(
        request, ws, rt, project_id, p.user_id, write=True)
    try:
        return _canvas(ws).delete_item_comment(
            project_id, scope_uid, item_id, comment_id)
    except CanvasValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except CanvasPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except KeyError:
        raise HTTPException(status_code=404, detail="Comment not found.") from None
