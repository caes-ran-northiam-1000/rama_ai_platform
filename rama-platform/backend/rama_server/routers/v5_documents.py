"""V5 content document HTTP surface — /api/v5/documents*.

Plan 11 (RG-00): canonical ``ContentBlock`` documents — create, read,
save new revisions, list (authorized), export to markdown/html/text.
Thin authenticated layer over ``ContentDocumentService``; the router
owns authorization, the service owns durable state.

Authz mirrors the mission contract: personal documents are owner-only
(admin bypass); project documents require project read (GET) or write
(POST/PUT/DELETE) via the Sydney ProjectService. Feature flag
``v5.content_documents`` gates the whole surface (404 when off).
"""
from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..security import Principal, require_user, require_verified
from ..v5.flags import flag_enabled
from ..v5.content.documents import (
    ContentValidationError, export_document, shared_document_service,
    validate_blocks)
from ..v5.content.extract import (
    extraction_warning_block, normalized_document_meta,
    normalized_to_blocks)
from ..v5.content.transform import (
    TransformRequest, apply_transform,
    blocks_from_dicts, supported_operations)

router = APIRouter(tags=["v5-documents"])

DOC_FLAG = "v5.content_documents"


def _principal(request: Request) -> Principal:
    p = require_user(request)
    if not flag_enabled(request.app.state.settings, DOC_FLAG):
        raise HTTPException(404, "Not Found.")
    return require_verified(p)


def _service(request: Request) -> Any:
    try:
        return shared_document_service(request.app.state)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"document service unavailable: {exc}")


# project access — same semantics as v5_missions._project_access
def _projects(request: Request) -> Any | None:
    rt = getattr(request.app.state, "sydney", None)
    if rt is None or not getattr(rt, "flags", {}).get("sydney_projects_v1"):
        return None
    ws = getattr(rt, "workspace", None)
    return getattr(ws, "projects", None) if ws is not None else None


def _project_access(request: Request, p: Principal,
                    project_id: str, *, write: bool = False) -> str:
    projects = _projects(request)
    if projects is None:
        raise HTTPException(404, "Project not found.")
    try:
        projects.get_project(project_id, p.user_id)
        return p.user_id
    except KeyError:
        pass
    rt = getattr(request.app.state, "sydney", None)
    orgs_on = bool(getattr(rt, "flags", {}).get("sydney_orgs_v1"))
    access = projects.project_access(project_id, p.user_id) if orgs_on else None
    if access is None:
        raise HTTPException(404, "Project not found.")
    if write and access["role"] not in ("owner", "admin"):
        raise HTTPException(
            status_code=403,
            detail="Organization members have read-only access to this project.")
    return str(access["owner_id"])


def _visible_project_ids(request: Request, p: Principal) -> list[str]:
    projects = _projects(request)
    if projects is None:
        return []
    rt = getattr(request.app.state, "sydney", None)
    scope = "all" if getattr(rt, "flags", {}).get("sydney_orgs_v1") else "mine"
    try:
        return [pr.project_id for pr in
                projects.list_projects(p.user_id, scope=scope)]
    except Exception:  # noqa: BLE001
        return []


def _doc_authz(request: Request, doc: dict[str, Any], p: Principal, *,
               write: bool = False) -> None:
    """Authorize one persisted document for read or mutation."""
    if doc.get("scope_type") == "project" or doc.get("project_id"):
        pid = doc.get("project_id")
        if not pid:
            raise HTTPException(404, "document not found")
        _project_access(request, p, str(pid), write=write)
        return
    if p.is_admin:
        return
    if str(doc.get("owner_user_id") or "") != p.user_id:
        raise HTTPException(404, "document not found")


def _load(request: Request, svc: Any, document_id: str) -> dict[str, Any]:
    try:
        return svc.get(document_id, include_blocks=True)
    except KeyError:
        raise HTTPException(404, "document not found")


# ---------------------------------------------------------------- models

class BlockIn(BaseModel):
    block_id: str | None = None
    type: str = "markdown"
    state: str | None = None
    text: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)


class DocumentCreate(BaseModel):
    title: str = ""
    blocks: list[BlockIn] = Field(default_factory=list)
    project_id: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class DocumentSave(BaseModel):
    title: str | None = None
    blocks: list[BlockIn] | None = None
    meta: dict[str, Any] | None = None


class DocumentFromSource(BaseModel):
    source_id: str
    title: str | None = None
    project_id: str | None = None


class DocumentTransform(BaseModel):
    operation: str
    params: dict[str, Any] = Field(default_factory=dict)
    save_as_revision: bool = True


# ---------------------------------------------------------------- routes

@router.get("/api/v5/documents")
def documents_list(request: Request,
                   project_id: str | None = Query(default=None),
                   limit: int = Query(default=50, ge=1, le=200),
                   offset: int = Query(default=0, ge=0),
                   p: Principal = Depends(_principal)) -> dict:
    svc = _service(request)
    if p.is_admin:
        return svc.list_documents(include_all=True, project_id=project_id,
                                  limit=limit, offset=offset)
    return svc.list_documents(
        owner_user_id=p.user_id,
        project_ids=_visible_project_ids(request, p),
        project_id=project_id, limit=limit, offset=offset)


@router.post("/api/v5/documents")
def document_create(body: DocumentCreate, request: Request,
                    p: Principal = Depends(_principal)) -> dict:
    svc = _service(request)
    try:
        blocks = validate_blocks([b.model_dump(exclude_none=True)
                                  for b in body.blocks])
    except ContentValidationError as exc:
        raise HTTPException(422, str(exc))
    scope_user_id = None
    owner = None
    if body.project_id:
        scope_user_id = _project_access(request, p, body.project_id,
                                        write=True)
    else:
        owner = p.user_id
    meta = dict(body.meta or {})
    meta.setdefault("created_by", p.user_id)
    try:
        return svc.create(title=body.title, blocks=blocks,
                          owner_user_id=owner, project_id=body.project_id,
                          scope_user_id=scope_user_id, meta=meta)
    except (ValueError, ContentValidationError) as exc:
        raise HTTPException(422, str(exc))


@router.post("/api/v5/documents/from-source")
def document_from_source(body: DocumentFromSource, request: Request,
                         p: Principal = Depends(_principal)) -> dict:
    """RG-G: canonical document from an existing intake source.

    Reuses the V5 intake service's authorized NormalizedDocument
    (persisted provenance payload, or on-demand normalization of the
    captured snapshot). Source read authz is enforced inside the intake
    service; document scope authz mirrors document_create.
    """
    if not flag_enabled(request.app.state.settings, "v5.source_intake"):
        raise HTTPException(404, "Not Found.")
    from ..v5.intake.service import IntakeError, SourceIntakeService
    svc = _service(request)
    try:
        intake = SourceIntakeService.shared(request.app.state.settings)
        nd = intake.normalized_document(body.source_id, p)
    except IntakeError as exc:
        raise HTTPException(exc.status_code, exc.detail) from None
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"extraction unavailable: {exc}")

    blocks = normalized_to_blocks(nd)
    warn = extraction_warning_block(nd)
    if warn is not None:
        blocks.insert(0, warn)
    title = (body.title or "").strip() or \
        str(nd.meta.title or nd.meta.filename or body.source_id)
    scope_user_id = None
    owner = None
    if body.project_id:
        scope_user_id = _project_access(request, p, body.project_id,
                                        write=True)
    else:
        owner = p.user_id
    meta = normalized_document_meta(nd)
    meta["created_by"] = p.user_id
    try:
        return svc.create(title=title[:300], blocks=blocks,
                          owner_user_id=owner, project_id=body.project_id,
                          scope_user_id=scope_user_id, meta=meta)
    except (ValueError, ContentValidationError) as exc:
        raise HTTPException(422, str(exc))


@router.get("/api/v5/documents/transforms")
def document_transforms(request: Request,
                        p: Principal = Depends(_principal)) -> dict:
    """RG-F: advertised transform operations (capability discovery)."""
    return {"operations": supported_operations(),
            "schema_version": "v5.content-transform/1"}


@router.get("/api/v5/documents/{document_id}")
def document_get(document_id: str, request: Request,
                 p: Principal = Depends(_principal)) -> dict:
    svc = _service(request)
    doc = _load(request, svc, document_id)
    _doc_authz(request, doc, p)
    return doc


@router.put("/api/v5/documents/{document_id}")
def document_save(document_id: str, body: DocumentSave,
                  request: Request,
                  p: Principal = Depends(_principal)) -> dict:
    svc = _service(request)
    doc = _load(request, svc, document_id)
    _doc_authz(request, doc, p, write=True)
    blocks = None
    if body.blocks is not None:
        try:
            blocks = validate_blocks([b.model_dump(exclude_none=True)
                                      for b in body.blocks])
        except ContentValidationError as exc:
            raise HTTPException(422, str(exc))
    meta = dict(body.meta or {}) if body.meta is not None else None
    if meta is not None:
        meta["updated_by"] = p.user_id
    try:
        return svc.save(document_id, title=body.title, blocks=blocks,
                        meta=meta)
    except KeyError:
        raise HTTPException(404, "document not found")


@router.delete("/api/v5/documents/{document_id}")
def document_delete(document_id: str, request: Request,
                    p: Principal = Depends(_principal)) -> dict:
    svc = _service(request)
    doc = _load(request, svc, document_id)
    _doc_authz(request, doc, p, write=True)
    svc.delete(document_id)
    return {"deleted": True, "document_id": document_id}


@router.get("/api/v5/documents/{document_id}/revisions")
def document_revisions(document_id: str, request: Request,
                       p: Principal = Depends(_principal)) -> dict:
    """List saved revisions (newest first). Read authz required."""
    svc = _service(request)
    doc = _load(request, svc, document_id)
    _doc_authz(request, doc, p)
    return {"document_id": document_id,
            "revisions": svc.list_revisions(document_id)}


@router.get("/api/v5/documents/{document_id}/revisions/{revision}")
def document_revision(document_id: str, revision: int, request: Request,
                      p: Principal = Depends(_principal)) -> dict:
    """Fetch one authorized historical revision without changing the document."""
    svc = _service(request)
    doc = _load(request, svc, document_id)
    _doc_authz(request, doc, p)
    historical = svc.get_revision(document_id, revision)
    if historical is None:
        raise HTTPException(404, "revision not found")
    return historical


@router.post("/api/v5/documents/{document_id}/restore/{revision}")
def document_restore(document_id: str, revision: int, request: Request,
                     p: Principal = Depends(_principal)) -> dict:
    """Restore a past revision as a NEW revision — history is preserved,
    the old revision rows are never mutated."""
    svc = _service(request)
    doc = _load(request, svc, document_id)
    _doc_authz(request, doc, p, write=True)
    try:
        return svc.restore(document_id, revision)
    except KeyError:
        raise HTTPException(404, "revision not found")


@router.post("/api/v5/documents/{document_id}/transform")
def document_transform(document_id: str, body: DocumentTransform,
                       request: Request,
                       p: Principal = Depends(_principal)) -> dict:
    """RG-F: apply a typed transform to a document's blocks.

    ``save_as_revision=True`` (default) persists the result as a NEW
    revision — the original revision is never mutated. Failed or
    unsupported transforms return an honest status and leave the
    document untouched.
    """
    svc = _service(request)
    doc = _load(request, svc, document_id)
    _doc_authz(request, doc, p, write=True)
    try:
        in_blocks = blocks_from_dicts(doc.get("blocks") or [])
    except ContentValidationError as exc:
        raise HTTPException(422, str(exc))
    req = TransformRequest(
        operation_id=f"tr-{document_id}-{int(time.time())}",
        operation=body.operation, document_id=document_id,
        blocks=tuple(in_blocks), params=body.params)
    result = apply_transform(req)
    out = {
        "operation_id": result.operation_id,
        "status": result.status,
        "lossy": result.lossy,
        "warnings": list(result.warnings),
        "block_count": len(result.blocks),
    }
    if result.status in ("failed", "unsupported"):
        out["detail"] = result.warnings[0] if result.warnings else ""
        return out
    if not body.save_as_revision:
        out["blocks"] = [b.to_dict() for b in result.blocks]
        return out
    try:
        saved = svc.save(document_id, blocks=list(result.blocks),
                         meta={"last_transform": {
                             "operation": body.operation,
                             "operation_id": result.operation_id,
                             "status": result.status,
                             "lossy": result.lossy,
                             "by": p.user_id}})
    except KeyError:
        raise HTTPException(404, "document not found")
    out["document"] = saved
    out["revision"] = saved["revision"]
    return out


@router.get("/api/v5/documents/{document_id}/export")
def document_export(document_id: str, request: Request,
                    format: str = Query(default="markdown"),
                    p: Principal = Depends(_principal)) -> Response:
    svc = _service(request)
    doc = _load(request, svc, document_id)
    _doc_authz(request, doc, p)
    try:
        data, media = export_document(doc, format)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    fname = f"{doc.get('title') or document_id}.{format}"
    return Response(content=data, media_type=media, headers={
        "Content-Disposition":
            f'attachment; filename="{fname.replace(chr(34), "")}"'})
