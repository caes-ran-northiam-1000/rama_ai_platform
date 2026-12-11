"""Durable workspace artifacts API for Athena.

Owner-scoped CRUD + version append over ``v5.artifact_store.ArtifactStore``.
The webapp treats this as the canonical server-side copy; local AppStore
state remains the offline-first cache.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal, require_verified
from ..v5.artifact_store import ArtifactConflict, ArtifactNotFound, ArtifactStore, ArtifactStoreError

router = APIRouter(tags=["v5-artifact-store"])


def _store(request: Request) -> ArtifactStore:
    svc = getattr(request.app.state, "v5_artifact_store", None)
    if svc is None:
        svc = ArtifactStore(Path(request.app.state.settings.data_root))
        request.app.state.v5_artifact_store = svc
    return svc


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ArtifactNotFound:
        raise HTTPException(404, "Artifact not found.") from None
    except ArtifactConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ArtifactStoreError as exc:
        raise HTTPException(400, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


class ArtifactIn(BaseModel):
    id: str | None = Field(default=None, max_length=200)
    threadId: str | None = None
    messageId: str | None = None
    projectId: str | None = None
    title: str = Field(min_length=1, max_length=500)
    kind: str = "document"
    content: str = ""
    spec: dict[str, Any] = Field(default_factory=dict)
    versions: list[dict[str, Any]] = Field(default_factory=list)
    updatedAt: str | None = None
    archived: bool = False


class ArtifactPatch(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    kind: str | None = None
    content: str | None = None
    spec: dict[str, Any] | None = None
    threadId: str | None = None
    messageId: str | None = None
    projectId: str | None = None
    archived: bool | None = None


class VersionIn(BaseModel):
    content: str = ""
    label: str | None = Field(default=None, max_length=80)


@router.get("/api/v5/artifact-store")
def list_artifacts(request: Request, thread_id: str | None = Query(default=None),
                   app_id: str | None = Query(default=None, max_length=80),
                   limit: int = Query(default=200, ge=1, le=500),
                   offset: int = Query(default=0, ge=0),
                   p: Principal = Depends(require_verified)) -> dict:
    items = _call(_store(request).list, p.user_id, thread_id, limit, app_id, offset)
    return {"artifacts": items, "count": len(items)}


@router.post("/api/v5/artifact-store")
def upsert_artifact(body: ArtifactIn, request: Request,
                    p: Principal = Depends(require_verified)) -> dict:
    return {"artifact": _call(_store(request).upsert, body.model_dump(), p.user_id)}


@router.get("/api/v5/artifact-store/{artifact_id}")
def get_artifact(artifact_id: str, request: Request,
                 p: Principal = Depends(require_verified)) -> dict:
    return {"artifact": _call(_store(request).get, artifact_id, p.user_id)}


@router.patch("/api/v5/artifact-store/{artifact_id}")
def patch_artifact(artifact_id: str, body: ArtifactPatch, request: Request,
                   p: Principal = Depends(require_verified)) -> dict:
    return {"artifact": _call(_store(request).update, artifact_id, p.user_id, body.model_dump(exclude_none=True))}


@router.post("/api/v5/artifact-store/{artifact_id}/versions")
def save_artifact_version(artifact_id: str, body: VersionIn, request: Request,
                          p: Principal = Depends(require_verified)) -> dict:
    return {"artifact": _call(_store(request).save_version, artifact_id, p.user_id, body.content, body.label)}


@router.delete("/api/v5/artifact-store/{artifact_id}")
def delete_artifact(artifact_id: str, request: Request,
                    p: Principal = Depends(require_verified)) -> dict:
    ok = _call(_store(request).delete, artifact_id, p.user_id)
    if not ok:
        raise HTTPException(404, "Artifact not found.")
    return {"ok": True}


class ShareIn(BaseModel):
    expires_at: str | None = Field(default=None, max_length=64)


@router.post("/api/v5/artifact-store/{artifact_id}/share", status_code=201)
def share_artifact(artifact_id: str, request: Request,
                   body: ShareIn | None = None,
                   p: Principal = Depends(require_verified)) -> dict:
    share = _call(_store(request).create_share, artifact_id, p.user_id,
                  body.expires_at if body else None)
    return {"share": share}


@router.get("/api/v5/artifact-store/{artifact_id}/shares")
def list_artifact_shares(artifact_id: str, request: Request,
                         p: Principal = Depends(require_verified)) -> dict:
    return {"shares": _call(_store(request).list_shares, artifact_id, p.user_id)}


@router.post("/api/v5/artifact-store/{artifact_id}/shares/{token}/revoke")
def revoke_artifact_share(artifact_id: str, token: str, request: Request,
                          p: Principal = Depends(require_verified)) -> dict:
    ok = _call(_store(request).revoke_share, token, p.user_id)
    if not ok:
        raise HTTPException(404, "Share not found.")
    return {"ok": True}


@router.get("/api/v5/share/{token}")
def get_shared_artifact(token: str, request: Request) -> dict:
    """Public read-only resolve — no auth; the token IS the capability."""
    art = _store(request).get_shared(token)
    if art is None:
        raise HTTPException(404, "This share link is invalid or has been revoked.")
    return {"artifact": art}
