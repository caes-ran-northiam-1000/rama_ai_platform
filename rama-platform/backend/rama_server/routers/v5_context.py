"""V5 personal-context HTTP surface — ``/api/v5/context*`` (WP-20, Phase 8).

Flag-gated by ``v5.context_memory`` (404 while off — flags gate
availability, never authz; every route still requires a principal).

Actor model mirrors ``v4.http.memory_actor``: ``user_id`` from the
principal, ``role`` admin/editor, and ``project_id``/``session_id``/
``conversation_id`` taken from explicit request parameters so scope
binding is always caller-declared and server-verified inside the service.

Endpoints:
- ``GET/POST /api/v5/context/items`` — list / create
- ``GET/PATCH/DELETE /api/v5/context/items/{id}`` — inspect / correct / delete
- ``POST /api/v5/context/items/{id}/confirm|reject|dispute|supersede``
- ``GET /api/v5/context/items/{id}/revisions`` — version history
- ``GET /api/v5/context/retrieve`` — scoped retrieval for a request
  (returns ranked items + ready-to-inject labelled ``labels`` lines)
"""
from __future__ import annotations

from ..data_paths import store_path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal, require_scope
from ..v5.flags import v5_flag_enabled
from ..v5.context.service import (ContextAccessError, ContextNotFoundError,
                                  ContextService)

router = APIRouter(tags=["v5-context"])

V5_CONTEXT_FLAG = "v5.context_memory"

# API-key scopes: personal context is knowledge-adjacent — reads need
# knowledge:read, mutations need knowledge:write. Session users pass both.
read_dep = require_scope("knowledge:read")
write_dep = require_scope("knowledge:write")


def _flag_on(request: Request) -> bool:
    return v5_flag_enabled(request.app.state.settings, V5_CONTEXT_FLAG)


def require_context(request: Request) -> None:
    """404 while the flag is off (same posture as v4 ``require_v4``)."""
    if not _flag_on(request):
        raise HTTPException(404, "Not found.")


def context_service(request: Request) -> ContextService:
    """Cached ``ContextService`` over ``{data_root}/v5_context.sqlite3``."""
    svc = getattr(request.app.state, "v5_context_service", None)
    if svc is None:
        svc = ContextService(
            store_path(request.app.state.settings.data_root, "v5", "v5_context.sqlite3"))
        request.app.state.v5_context_service = svc
    return svc


def _projects_service(request: Request):
    """Cached ``ProjectService`` over ``{data_root}/sydney_projects.sqlite3``
    — the canonical project registry (same file ``routers/admin.py`` and
    the workspace runtime use)."""
    from ..sydney.workspace.services.projects_service import ProjectService
    svc = getattr(request.app.state, "v5_context_projects", None)
    if svc is None:
        svc = ProjectService(store_path(
            request.app.state.settings.data_root, "sydney", "sydney_projects.sqlite3"))
        request.app.state.v5_context_projects = svc
    return svc


def _project_member(request: Request, user_id: str,
                    project_id: str | None) -> bool:
    """True when ``user_id`` owns ``project_id`` or is an org-share member.

    Fails CLOSED: any lookup error (missing registry, db error) denies
    project scope rather than falling back to caller-declared trust.
    """
    if not project_id or not user_id:
        return False
    try:
        svc = _projects_service(request)
        try:
            svc.get_project(project_id, user_id)
            return True
        except KeyError:
            return svc.project_access(project_id, user_id) is not None
    except Exception:  # noqa: BLE001 - unverifiable project → deny scope
        return False


def _verify_project(request: Request, user_id: str,
                    project_id: str | None) -> None:
    """G3: ``project_id`` is caller-declared — verify membership before it
    can scope context items. Unknown/unshared projects 404 (same posture
    as ``ProjectService.get_project``: existence never leaks)."""
    if project_id and not _project_member(request, user_id, project_id):
        raise HTTPException(404, "Project not found.")


def _actor(request: Request, p: Principal, *, project_id: str | None = None,
           session_id: str | None = None,
           conversation_id: str | None = None) -> dict[str, Any]:
    _verify_project(request, p.user_id, project_id)
    return {
        "user_id": p.user_id,
        "role": "admin" if p.is_admin else "editor",
        "project_id": project_id,
        "session_id": session_id,
        "conversation_id": conversation_id,
        "org_id": None,
    }


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ContextNotFoundError:
        raise HTTPException(404, "Context item not found.") from None
    except ContextAccessError as exc:
        raise HTTPException(403, str(exc) or "Forbidden.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


# ---------------------------------------------------------------- bodies

class ContextCreate(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    kind: str
    scope: str = "user"
    confidence: float | None = None
    source: str = "user_statement"
    source_ref: str | None = Field(default=None, max_length=500)
    evidence: list[Any] | None = None
    epistemic: str | None = None
    session_id: str | None = None
    conversation_id: str | None = None
    project_id: str | None = None
    expires_at: str | None = None
    ttl_seconds: int | None = None


class ContextPatch(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=100_000)
    confidence: float | None = None
    evidence: list[Any] | None = None
    expires_at: str | None = None
    reason: str = Field(default="", max_length=500)


class ContextSupersede(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    kind: str | None = None
    confidence: float | None = None
    source: str = "user_statement"
    evidence: list[Any] | None = None
    expires_at: str | None = None
    reason: str = Field(default="", max_length=500)


# ------------------------------------------------------------------ routes

@router.get("/api/v5/context/items")
def v5_context_list(
    request: Request,
    scope: str | None = None, kind: str | None = None, status: str | None = None,
    include_proposed: bool = False, include_all_status: bool = False,
    q: str | None = None, limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    project_id: str | None = None,
    session_id: str | None = None,
    conversation_id: str | None = None,
    p: Principal = Depends(read_dep),
) -> dict:
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id, session_id=session_id,
                   conversation_id=conversation_id)
    items = _call(svc.list, actor, scope=scope, kind=kind, status=status,
                  include_proposed=include_proposed,
                  include_all_status=include_all_status, query=q,
                  limit=limit, offset=offset)
    return {"items": items, "count": len(items),
            "schema_version": "v5.context/1"}


@router.post("/api/v5/context/items", status_code=201)
def v5_context_create(body: ContextCreate, request: Request,
                      p: Principal = Depends(write_dep)) -> dict:
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=body.project_id,
                   session_id=body.session_id,
                   conversation_id=body.conversation_id)
    item = _call(
        svc.create, actor, body.content, kind=body.kind, scope=body.scope,
        confidence=body.confidence, source=body.source,
        source_ref=body.source_ref, evidence=body.evidence,
        epistemic=body.epistemic, session_id=body.session_id,
        conversation_id=body.conversation_id, project_id=body.project_id,
        expires_at=body.expires_at, ttl_seconds=body.ttl_seconds)
    return {"item": item, "schema_version": "v5.context/1"}


@router.post("/api/v5/context/consolidate")
def v5_context_consolidate(
    request: Request,
    limit: int = Query(200, ge=1, le=1000),
    project_id: str | None = None,
    p: Principal = Depends(write_dep),
) -> dict:
    """Conservatively supersede exact duplicate active memories for the caller."""
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id)
    return _call(svc.consolidate_duplicates, actor, limit=limit)


@router.get("/api/v5/context/retrieve")
def v5_context_retrieve(
    request: Request,
    session_id: str | None = None, conversation_id: str | None = None,
    project_id: str | None = None, include_proposed: bool = False,
    include_disputed: bool = False, q: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    p: Principal = Depends(read_dep),
) -> dict:
    """Scoped context for a request — ranked items + labelled prompt lines.

    Inferred/proposed material is excluded by default and ALWAYS carries an
    epistemic label when included; nothing inferred silently becomes an
    instruction.
    """
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id, session_id=session_id,
                   conversation_id=conversation_id)
    return _call(svc.retrieve, actor, session_id=session_id,
                 conversation_id=conversation_id, project_id=project_id,
                 include_proposed=include_proposed,
                 include_disputed=include_disputed, query=q, limit=limit)


@router.get("/api/v5/context/items/{context_id}")
def v5_context_get(context_id: str, request: Request,
                   include_proposed: bool = False,
                   include_all_status: bool = False,
                   project_id: str | None = None,
                   session_id: str | None = None,
                   conversation_id: str | None = None,
                   p: Principal = Depends(read_dep)) -> dict:
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id, session_id=session_id,
                   conversation_id=conversation_id)
    item = _call(svc.get, actor, context_id,
                 include_proposed=include_proposed,
                 include_all_status=include_all_status)
    return {"item": item, "schema_version": "v5.context/1"}


@router.get("/api/v5/context/items/{context_id}/revisions")
def v5_context_revisions(context_id: str, request: Request,
                         project_id: str | None = None,
                         session_id: str | None = None,
                         conversation_id: str | None = None,
                         p: Principal = Depends(read_dep)) -> dict:
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id, session_id=session_id,
                   conversation_id=conversation_id)
    revs = _call(svc.revisions, actor, context_id)
    return {"revisions": revs, "schema_version": "v5.context/1"}


@router.patch("/api/v5/context/items/{context_id}")
def v5_context_update(context_id: str, body: ContextPatch, request: Request,
                      project_id: str | None = None,
                      p: Principal = Depends(write_dep)) -> dict:
    """Correct an item in place (version bump + revision + user_corrected)."""
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id)
    kwargs: dict[str, Any] = {"reason": body.reason}
    if body.content is not None:
        kwargs["content"] = body.content
    if body.confidence is not None:
        kwargs["confidence"] = body.confidence
    if body.evidence is not None:
        kwargs["evidence"] = body.evidence
    if body.expires_at is not None:
        kwargs["expires_at"] = body.expires_at
    item = _call(svc.update, actor, context_id, **kwargs)
    return {"item": item, "schema_version": "v5.context/1"}


@router.post("/api/v5/context/items/{context_id}/supersede", status_code=201)
def v5_context_supersede(context_id: str, body: ContextSupersede,
                         request: Request, project_id: str | None = None,
                         p: Principal = Depends(write_dep)) -> dict:
    """Replace an item; the old row is kept as ``superseded`` for audit."""
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id)
    kwargs: dict[str, Any] = {"reason": body.reason}
    if body.kind is not None:
        kwargs["kind"] = body.kind
    if body.confidence is not None:
        kwargs["confidence"] = body.confidence
    if body.evidence is not None:
        kwargs["evidence"] = body.evidence
    if body.expires_at is not None:
        kwargs["expires_at"] = body.expires_at
    item = _call(svc.supersede, actor, context_id, body.content,
                 source=body.source, **kwargs)
    return {"item": item, "schema_version": "v5.context/1"}


@router.post("/api/v5/context/items/{context_id}/confirm")
def v5_context_confirm(context_id: str, request: Request,
                       project_id: str | None = None,
                       p: Principal = Depends(write_dep)) -> dict:
    """User confirms a proposed (inferred/imported) item → retrievable."""
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id)
    item = _call(svc.confirm, actor, context_id)
    return {"item": item, "schema_version": "v5.context/1"}


@router.post("/api/v5/context/items/{context_id}/reject")
def v5_context_reject(context_id: str, request: Request,
                      project_id: str | None = None,
                      p: Principal = Depends(write_dep)) -> dict:
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id)
    item = _call(svc.reject, actor, context_id)
    return {"item": item, "schema_version": "v5.context/1"}


@router.post("/api/v5/context/items/{context_id}/dispute")
def v5_context_dispute(context_id: str, request: Request,
                       project_id: str | None = None,
                       p: Principal = Depends(write_dep)) -> dict:
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id)
    item = _call(svc.dispute, actor, context_id)
    return {"item": item, "schema_version": "v5.context/1"}


@router.delete("/api/v5/context/items/{context_id}")
def v5_context_delete(context_id: str, request: Request, reason: str = "",
                      project_id: str | None = None,
                      p: Principal = Depends(write_dep)) -> dict:
    _call(require_context, request)
    svc = context_service(request)
    actor = _actor(request, p, project_id=project_id)
    _call(svc.delete, actor, context_id, reason=reason)
    return {"deleted": context_id, "schema_version": "v5.context/1"}


def context_orchestrator(request: Request):
    """Cached ``ContextOrchestrator`` over the same context store."""
    orch = getattr(request.app.state, "v5_context_orchestrator", None)
    if orch is None:
        from ..v5.context.orchestration import ContextOrchestrator
        orch = ContextOrchestrator(context_service(request))
        request.app.state.v5_context_orchestrator = orch
    return orch


def _memory_consent(request: Request, user_id: str) -> bool:
    """Fail-closed ``memory_enabled`` consent check for the pipeline seam.

    Callers (chat/v3) already gate on the preference; the seam re-checks
    so orchestration can never run for a user who revoked memory consent.
    Any lookup failure denies rather than leaking context.
    """
    try:
        store = getattr(request.app.state, "accounts", None)
        if store is None:
            return False
        prefs = store.get_preferences(user_id) or {}
        return bool(prefs.get("memory_enabled"))
    except Exception:  # noqa: BLE001 - unverifiable consent → deny
        return False


# ---------------------------------------------------------------- pipeline seam

def context_memory_lines(request: Request, user_id: str, *,
                         conversation_id: str | None = None,
                         project_id: str | None = None,
                         session_id: str | None = None,
                         limit: int = 10,
                         max_tokens: int = 1200) -> list[str]:
    """Minimal pipeline seam (WP-20 deliverable 3; orchestration Part-5).

    Returns labelled context lines for ``AnswerRequest.memories`` when
    ``v5.context_memory`` is enabled AND the user's ``memory_enabled``
    consent preference is on; ``[]`` otherwise or on any failure —
    personalization must degrade gracefully (§5.1). Selection, ranking,
    scope binding and the item/token budget are owned by
    ``ContextOrchestrator``; every returned line carries its epistemic
    label so inferred material can never silently become an instruction.
    """
    try:
        if not user_id or not _flag_on(request):
            return []
        if not _memory_consent(request, user_id):
            return []
        # G3: the pipeline seam gets a caller-supplied project_id — only
        # honour it when the user actually belongs to that project;
        # otherwise degrade to unscoped retrieval (user/session items
        # still apply) rather than trusting the declared id.
        scoped_pid = (project_id
                      if _project_member(request, user_id, project_id)
                      else None)
        actor = {"user_id": user_id, "role": "editor", "org_id": None,
                 "project_id": scoped_pid, "session_id": session_id,
                 "conversation_id": conversation_id}
        # memories entries are rendered as "- {m}" downstream; strip our
        # bullet so labels read "[explicit user preference, scope=user] ..."
        lines = context_orchestrator(request).memory_lines(
            actor, memory_enabled=True, session_id=session_id,
            conversation_id=conversation_id, project_id=scoped_pid,
            max_items=max(1, int(limit)), max_tokens=max_tokens)
        return [ln[2:] if ln.startswith("- ") else ln for ln in lines]
    except Exception:  # noqa: BLE001 - context must never break chat
        return []
async def context_memory_lines_async(
    request: Request, user_id: str, *,
    conversation_id: str | None = None,
    project_id: str | None = None,
    session_id: str | None = None,
    query: str | None = None,
    limit: int = 10,
    max_tokens: int = 1200,
) -> list[str]:
    """Consent-gated async semantic memory seam for the chat pipeline."""
    try:
        if not user_id or not _flag_on(request) or not _memory_consent(request, user_id):
            return []
        scoped_pid = (project_id
                      if _project_member(request, user_id, project_id)
                      else None)
        actor = {"user_id": user_id, "role": "editor", "org_id": None,
                 "project_id": scoped_pid, "session_id": session_id,
                 "conversation_id": conversation_id}
        models = getattr(request.app.state, "models", None)
        embedder = getattr(models, "embed", None)
        result = await context_orchestrator(request).orchestrate_async(
            actor, memory_enabled=True, session_id=session_id,
            conversation_id=conversation_id, project_id=scoped_pid,
            query=query, max_items=max(1, int(limit)),
            max_tokens=max_tokens, embedder=embedder if callable(embedder) else None,
        )
        return [line[2:] if line.startswith("- ") else line
                for line in result.get("lines", [])]
    except Exception:  # noqa: BLE001 - context must never break chat
        return []
