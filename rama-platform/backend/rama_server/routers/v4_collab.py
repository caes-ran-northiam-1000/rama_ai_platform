"""Collaboration HTTP surface — ``/api/v4/collab/*``.

Thin adapter over ``rama_server.v4.collab`` services (``WorkspaceService``,
``ShareService``, ``CommentService``, ``ActivityService``) backed by the
additive store ``<data_root>/v4_collab.sqlite3``.

Gated by ``v4_core_v1`` via ``v4.http`` helpers — 404 while disabled.
HTTP ``security.Principal`` is mapped onto ``v4.missions._common.Principal``
via ``v4http.scope_principal`` (tenant from the ``"v4"`` config section);
workspace role checks (``owner|admin|editor|viewer``) are enforced inside
the services. Object-level read gating for comments/shares resolves through
``ShareService.resolve_access`` — org membership is checked against the
Sydney org registry via ``v4http.org_role`` (fails closed).

Collab domain errors (``NotFoundError``/``ForbiddenError``/
``ConflictError``/``InvalidStateError``) are translated into the v4 error
envelope ``{code, message, request_id}`` by the local ``_collab_api``
decorator — they are a separate hierarchy from ``v4.missions._common`` and
are not covered by ``v4http.domain_error``.

Mount (parent-owned)::

    from .routers import v4_collab
    app.include_router(v4_collab.collab_router)
"""
from __future__ import annotations

from ..data_paths import store_path
import functools
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal
from ..v4 import http as v4http
from ..v4.collab import (
    ActivityService,
    CollabError,
    CommentService,
    ConflictError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    ShareService,
    WorkspaceService,
)
from ..v4.collab import _common as collab_common

log = logging.getLogger(__name__)

collab_router = APIRouter(tags=["v4-collab"])
# Convention alias so ``include_router(routers.v4_collab.router)`` also works.
router = collab_router

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# error envelope — collab hierarchy is separate from missions', so map it here
# ---------------------------------------------------------------------------

_COLLAB_ERRORS: tuple[tuple[type[BaseException], int, str], ...] = (
    (NotFoundError, 404, "not_found"),
    (ForbiddenError, 403, "forbidden"),
    (InvalidStateError, 409, "invalid_state"),
    (ConflictError, 409, "conflict"),
    (CollabError, 400, "bad_request"),
)


def _find_request(args: tuple, kwargs: dict) -> Request | None:
    for value in list(kwargs.values()) + list(args):
        if isinstance(value, Request):
            return value
    return None


def _collab_api(fn):
    """Route decorator: collab domain errors -> v4 error envelope.

    ``HTTPException`` passes through untouched; anything else falls back to
    ``v4http.domain_error`` (covers ``sqlite3.IntegrityError`` -> 409,
    ``ValueError`` -> 400, ``KeyError`` -> 404) and unmapped exceptions are
    re-raised so genuine bugs stay 500s.
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - mapped below
            status_code: int | None = None
            code = "bad_request"
            for cls, status, err_code in _COLLAB_ERRORS:
                if isinstance(exc, cls):
                    status_code, code = status, err_code
                    break
            if status_code is None:
                mapped = v4http.domain_error(exc)
                if mapped is None:
                    raise
                status_code, code = mapped
            request = _find_request(args, kwargs)
            return v4http.error_response(request, status_code, code,
                                         str(exc) or code)
    return wrapper


# ---------------------------------------------------------------------------
# service factories — one shared connection per request
# ---------------------------------------------------------------------------

def _collab_db_path(request: Request) -> Path:
    return store_path(request.app.state.settings.data_root, "v4", "v4_collab.sqlite3")


def _scope(request: Request, p: Principal):
    return v4http.scope_principal(p, v4http.v4_tenant(request))


def _org_member_lookup(request: Request):
    """``(org_id, user_id) -> bool`` backed by the Sydney org registry."""
    def lookup(org_id: str, user_id: str) -> bool:
        return v4http.org_role(request, user_id, org_id) is not None
    return lookup


@contextmanager
def _collab(request: Request) -> Iterator[dict[str, Any]]:
    """All four collab services over one connection (schema ensured)."""
    conn = collab_common.connect(_collab_db_path(request))
    workspaces = WorkspaceService(conn)
    shares = ShareService(
        conn,
        workspace_service=workspaces,
        org_member_lookup=_org_member_lookup(request),
    )

    def access_check(principal, object_type, object_id, workspace_id) -> bool:
        # Read-gate: viewers may read (and comment on) shared objects;
        # write-level checks stay with the owning services.
        try:
            return bool(shares.resolve_access(
                principal, object_type, object_id,
                workspace_id=workspace_id)["read"])
        except Exception:  # noqa: BLE001 - fail closed
            log.debug("collab access check failed", exc_info=True)
            return False

    comments = CommentService(conn, app_state=request.app.state,
                              access_check=access_check)
    activity = ActivityService(conn)
    try:
        yield {"workspaces": workspaces, "shares": shares,
               "comments": comments, "activity": activity}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)


class WorkspacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    status: str | None = Field(default=None, max_length=40)


class MemberAdd(BaseModel):
    user_id: str = Field(min_length=1, max_length=200)
    role: str = Field(default="viewer", max_length=40)


class MemberRole(BaseModel):
    role: str = Field(min_length=1, max_length=40)


class ShareCreate(BaseModel):
    object_type: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=300)
    grantee_kind: str = Field(min_length=1, max_length=40)
    grantee_id: str = Field(min_length=1, max_length=300)
    permission: str = Field(default="read", max_length=40)
    expires_at: str | None = Field(default=None, max_length=64)
    workspace_id: str | None = Field(default=None, max_length=200)
    owner_id: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=2000)


class ShareRevoke(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


class CommentCreate(BaseModel):
    object_type: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=8000)
    parent_comment_id: str | None = Field(default=None, max_length=200)
    workspace_id: str | None = Field(default=None, max_length=200)


class CommentPatch(BaseModel):
    body: str = Field(min_length=1, max_length=8000)


class CommentResolve(BaseModel):
    resolved: bool = True


# ---------------------------------------------------------------------------
# workspaces
# ---------------------------------------------------------------------------

@collab_router.post("/api/v4/collab/workspaces", status_code=201)
@_collab_api
def collab_workspace_create(body: WorkspaceCreate, request: Request,
                            p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["workspaces"].create(
            principal, name=body.name, description=body.description)


@collab_router.get("/api/v4/collab/workspaces")
@_collab_api
def collab_workspace_list(request: Request,
                          status: str | None = Query(default=None,
                                                      max_length=40),
                          cursor: str | None = Query(default=None,
                                                      max_length=400),
                          limit: int = Query(default=25, ge=1, le=100),
                          p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["workspaces"].list(principal, status=status,
                                      cursor=cursor, limit=limit)


@collab_router.get("/api/v4/collab/workspaces/{workspace_id}")
@_collab_api
def collab_workspace_get(workspace_id: str, request: Request,
                         p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["workspaces"].get(principal, workspace_id)


@collab_router.patch("/api/v4/collab/workspaces/{workspace_id}")
@_collab_api
def collab_workspace_patch(workspace_id: str, body: WorkspacePatch,
                           request: Request, p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["workspaces"].update(
            principal, workspace_id,
            name=body.name, description=body.description, status=body.status)


@collab_router.post("/api/v4/collab/workspaces/{workspace_id}/join")
@_collab_api
def collab_workspace_join(workspace_id: str, request: Request,
                          p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["workspaces"].join(principal, workspace_id)


@collab_router.post("/api/v4/collab/workspaces/{workspace_id}/leave")
@_collab_api
def collab_workspace_leave(workspace_id: str, request: Request,
                           p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        svc["workspaces"].leave(principal, workspace_id)
    return {"left": True, "workspace_id": workspace_id}


@collab_router.get("/api/v4/collab/workspaces/{workspace_id}/members")
@_collab_api
def collab_workspace_members(workspace_id: str, request: Request,
                             p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["workspaces"].members(principal, workspace_id)


@collab_router.post("/api/v4/collab/workspaces/{workspace_id}/members",
                    status_code=201)
@_collab_api
def collab_workspace_member_add(workspace_id: str, body: MemberAdd,
                                request: Request,
                                p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["workspaces"].add_member(
            principal, workspace_id, body.user_id, role=body.role)


@collab_router.patch("/api/v4/collab/workspaces/{workspace_id}/members/{user_id}")
@_collab_api
def collab_workspace_member_role(workspace_id: str, user_id: str,
                                 body: MemberRole, request: Request,
                                 p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["workspaces"].update_member_role(
            principal, workspace_id, user_id, role=body.role)


@collab_router.delete("/api/v4/collab/workspaces/{workspace_id}/members/{user_id}")
@_collab_api
def collab_workspace_member_remove(workspace_id: str, user_id: str,
                                   request: Request,
                                   p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        svc["workspaces"].remove_member(principal, workspace_id, user_id)
    return {"removed": True, "workspace_id": workspace_id, "user_id": user_id}


# ---------------------------------------------------------------------------
# shares
# ---------------------------------------------------------------------------

@collab_router.post("/api/v4/collab/shares", status_code=201)
@_collab_api
def collab_share_create(body: ShareCreate, request: Request,
                        p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["shares"].share(
            principal,
            object_type=body.object_type, object_id=body.object_id,
            grantee_kind=body.grantee_kind, grantee_id=body.grantee_id,
            permission=body.permission, expires_at=body.expires_at,
            workspace_id=body.workspace_id, owner_id=body.owner_id,
            note=body.note)


@collab_router.get("/api/v4/collab/shares")
@_collab_api
def collab_share_list(request: Request,
                      object_type: str | None = Query(default=None,
                                                       max_length=80),
                      object_id: str | None = Query(default=None,
                                                    max_length=300),
                      grantee_kind: str | None = Query(default=None,
                                                       max_length=40),
                      grantee_id: str | None = Query(default=None,
                                                     max_length=300),
                      include_revoked: bool = Query(default=False),
                      cursor: str | None = Query(default=None,
                                                  max_length=400),
                      limit: int = Query(default=25, ge=1, le=100),
                      p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["shares"].list_grants(
            principal, object_type=object_type, object_id=object_id,
            grantee_kind=grantee_kind, grantee_id=grantee_id,
            include_revoked=include_revoked, cursor=cursor, limit=limit)


@collab_router.get("/api/v4/collab/shares/{grant_id}")
@_collab_api
def collab_share_get(grant_id: str, request: Request,
                     p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["shares"].get_grant(principal, grant_id)


@collab_router.post("/api/v4/collab/shares/{grant_id}/revoke")
@_collab_api
def collab_share_revoke(grant_id: str, body: ShareRevoke,
                        request: Request, p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["shares"].revoke(principal, grant_id,
                                    reason=body.reason)


# ---------------------------------------------------------------------------
# comments — /thread must be declared before /{comment_id}
# ---------------------------------------------------------------------------

@collab_router.post("/api/v4/collab/comments", status_code=201)
@_collab_api
def collab_comment_add(body: CommentCreate, request: Request,
                       p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["comments"].add(
            principal,
            object_type=body.object_type, object_id=body.object_id,
            body=body.body, parent_comment_id=body.parent_comment_id,
            workspace_id=body.workspace_id)


@collab_router.get("/api/v4/collab/comments")
@_collab_api
def collab_comment_list(request: Request,
                        object_type: str = Query(min_length=1,
                                                 max_length=80),
                        object_id: str = Query(min_length=1,
                                               max_length=300),
                        workspace_id: str | None = Query(default=None,
                                                         max_length=200),
                        include_deleted: bool = Query(default=False),
                        unresolved_only: bool = Query(default=False),
                        p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["comments"].list(
            principal, object_type=object_type, object_id=object_id,
            workspace_id=workspace_id, include_deleted=include_deleted,
            unresolved_only=unresolved_only)


@collab_router.get("/api/v4/collab/comments/thread")
@_collab_api
def collab_comment_thread(request: Request,
                          object_type: str = Query(min_length=1,
                                                   max_length=80),
                          object_id: str = Query(min_length=1,
                                                 max_length=300),
                          workspace_id: str | None = Query(default=None,
                                                           max_length=200),
                          p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["comments"].thread(
            principal, object_type=object_type, object_id=object_id,
            workspace_id=workspace_id)


@collab_router.get("/api/v4/collab/comments/{comment_id}")
@_collab_api
def collab_comment_get(comment_id: str, request: Request,
                       p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["comments"].get(principal, comment_id)


@collab_router.patch("/api/v4/collab/comments/{comment_id}")
@_collab_api
def collab_comment_edit(comment_id: str, body: CommentPatch,
                        request: Request, p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["comments"].edit(principal, comment_id, body=body.body)


@collab_router.delete("/api/v4/collab/comments/{comment_id}")
@_collab_api
def collab_comment_delete(comment_id: str, request: Request,
                          p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["comments"].delete(principal, comment_id)


@collab_router.post("/api/v4/collab/comments/{comment_id}/resolve")
@_collab_api
def collab_comment_resolve(comment_id: str, body: CommentResolve,
                           request: Request, p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["comments"].set_resolved(
            principal, comment_id, resolved=body.resolved)


# ---------------------------------------------------------------------------
# activity feed
# ---------------------------------------------------------------------------

@collab_router.get("/api/v4/collab/activity")
@_collab_api
def collab_activity(request: Request,
                    object_type: str | None = Query(default=None,
                                                     max_length=80),
                    object_id: str | None = Query(default=None,
                                                  max_length=300),
                    workspace_id: str | None = Query(default=None,
                                                     max_length=200),
                    actor_id: str | None = Query(default=None,
                                                  max_length=200),
                    action: str | None = Query(default=None,
                                                max_length=120),
                    cursor: str | None = Query(default=None,
                                                max_length=400),
                    limit: int = Query(default=25, ge=1, le=100),
                    p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with _collab(request) as svc:
        return svc["activity"].feed(
            principal, object_type=object_type, object_id=object_id,
            workspace_id=workspace_id, actor_id=actor_id, action=action,
            cursor=cursor, limit=limit)


__all__ = ["collab_router", "router"]
