"""V5 Shelf Notes — flag-gated HTTP API (WP-19 + write surface).

Surface: ``/api/v5/shelf/notes*`` — list / get / revisions (read) plus
create / capture / update / transition / restore / promote / revoke /
delete (write). All mutations delegate to
``rama_server.v5.shelf_notes.ShelfNoteService`` — owner scoping,
lifecycle legality and the promotion boundary live in the service, this
router is a thin, honest adapter.

Gating: every route 404s while ``v5.shelf_notes`` is off
(``v5.flags.v5_flag_enabled`` — flags gate availability, never authz).
Auth: ``require_user`` (session or API key). Reads need
``knowledge:read``; mutations need ``knowledge:write`` (API keys;
session users satisfy every scope — ``Principal.has_scope`` semantics,
mirroring ``require_scope`` without the verified-email gate this
surface never had). Owner scoping is enforced inside the service —
cross-owner reads resolve as 404, never leak; cross-owner writes on a
visible note resolve as 403.

Concurrency: ``PATCH`` and ``POST .../restore`` accept an optional
``expected_revision``; a mismatch against the note's ``current_revision``
returns 409 (``RevisionConflictError`` in the service).
"""
from __future__ import annotations

from ..data_paths import store_path
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal, require_user
from ..v5.flags import v5_flag_enabled
from ..v5.shelf_notes import (NoteAccessError, NoteNotFoundError,
                              ShelfNoteError, ShelfNoteService)

router = APIRouter(tags=["v5-shelf-notes"])

FLAG = "v5.shelf_notes"
SCHEMA_VERSION = "v5.shelf_notes/1"


def _require_shelf(request: Request, scope: str) -> Principal:
    """Flag gate (404 while off) + authenticated principal + API-key scope.

    ``scope`` is ``knowledge:read`` for safe methods, ``knowledge:write``
    for mutations. Session users satisfy every scope."""
    if not v5_flag_enabled(request.app.state.settings, FLAG):
        raise HTTPException(status_code=404, detail="Not found.")
    p = require_user(request)
    if p.via == "api_key" and scope not in p.scopes:
        raise HTTPException(403, f"API key lacks the '{scope}' scope.")
    return p


def require_shelf_read(request: Request) -> Principal:
    return _require_shelf(request, "knowledge:read")


def require_shelf_write(request: Request) -> Principal:
    return _require_shelf(request, "knowledge:write")


ReadAuth = Depends(require_shelf_read)
WriteAuth = Depends(require_shelf_write)


def _service(request: Request) -> ShelfNoteService:
    """Cached service over ``data_root/v5_shelf_notes.sqlite3``."""
    svc = getattr(request.app.state, "v5_shelf_note_service", None)
    if svc is None:
        svc = ShelfNoteService(store_path(
            request.app.state.settings.data_root, "v5", "v5_shelf_notes.sqlite3"))
        request.app.state.v5_shelf_note_service = svc
    return svc


def _actor(p: Principal) -> dict[str, Any]:
    return {"user_id": p.user_id, "is_admin": p.is_admin,
            "via": p.via}


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except NoteNotFoundError:
        raise HTTPException(404, "Note not found.") from None
    except NoteAccessError as exc:
        raise HTTPException(403, str(exc)) from None
    except ShelfNoteError as exc:
        raise HTTPException(exc.status_code, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class NoteCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    body: str = ""
    tags: list[str] | None = None
    scope: str = Field(default="personal", pattern="^(personal|global)$")
    change_summary: str = Field(default="", max_length=500)
    folder_id: str | None = Field(default=None, max_length=100)
    icon: str | None = Field(default=None, max_length=32)


class NoteCaptureIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    body: str = ""
    tags: list[str] | None = None
    source: dict[str, Any] | str | None = None
    captured_by: str = Field(default="user", max_length=100)


class NotePromoteEvidenceIn(BaseModel):
    """Explicit evidence → personal-knowledge promotion. ``evidence`` is a
    ``rama://`` URN, ``type/id`` string, or ``{type, id, version}`` map —
    the service preserves ref+revision in provenance."""
    evidence: Any = None
    title: str = Field(min_length=1, max_length=500)
    body: str = ""
    tags: list[str] | None = None
    collection_id: str | None = Field(default=None, max_length=200)
    rationale: str = Field(default="", max_length=2000)


class NoteUpdateIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    body: str | None = None
    tags: list[str] | None = None
    icon: str | None = Field(default=None, max_length=32)
    change_summary: str = Field(default="", max_length=500)
    expected_revision: int | None = Field(default=None, ge=1)


class NoteTransitionIn(BaseModel):
    status: str = Field(min_length=1, max_length=20)


class NoteRestoreIn(BaseModel):
    revision: int = Field(ge=1)
    change_summary: str = Field(default="", max_length=500)
    expected_revision: int | None = Field(default=None, ge=1)


class NotePromoteIn(BaseModel):
    collection_id: str | None = Field(default=None, max_length=200)
    rationale: str = Field(default="", max_length=2000)


class FolderCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    parent_id: str | None = Field(default=None, max_length=100)


class FolderUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    parent_id: str | None = Field(default=None, max_length=100)


class NoteMoveIn(BaseModel):
    folder_id: str | None = Field(default=None, max_length=100)
    sort_order: int = Field(default=0, ge=0)


class CollectionCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    note_ids: list[str] = Field(min_length=1, max_length=1000)


class CollectionUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    note_ids: list[str] | None = Field(default=None, max_length=1000)


# ---------------------------------------------------------------------------
# reads
# ---------------------------------------------------------------------------

@router.get("/api/v5/shelf/notes")
def shelf_notes_list(request: Request,
                     status: str | None = Query(default=None, max_length=20),
                     tag: str | None = Query(default=None, max_length=100),
                     tags: str | None = Query(default=None, max_length=500),
                     tags_mode: str = Query(default="or", pattern="^(and|or)$"),
                     include_archived: bool = Query(default=False),
                     search: str | None = Query(default=None, max_length=200),
                     created_after: float | None = Query(default=None),
                     created_before: float | None = Query(default=None),
                     sort: str = Query(default="updated",
                                       pattern="^(updated|created|title|manual)$"),
                     limit: int = Query(default=200, ge=1, le=1000),
                     offset: int = Query(default=0, ge=0),
                     p: Principal = ReadAuth) -> dict:
    """List the caller's personal notes + global notes (archived hidden
    by default). ``status`` accepts draft|published|archived.

    Advanced filters:
        search: Full-text search across title
        tags: Comma-separated tags (or tags_mode for AND/OR logic)
        created_after/before: Unix timestamp filters
    """
    tags_list = [t.strip() for t in (tags or "").split(",") if t.strip()] if tags else None
    items = _call(_service(request).list, _actor(p), status=status,
                  tag=tag, tags=tags_list, tags_mode=tags_mode,
                  include_archived=include_archived, search=search,
                  created_after=created_after, created_before=created_before,
                  sort=sort, limit=limit, offset=offset)
    return {"items": items, "count": len(items),
            "schema_version": SCHEMA_VERSION}


# NOTE: literal-path GETs (/folders, /graph) MUST be declared before
# /{note_id} — FastAPI matches in order and would otherwise treat
# "folders"/"graph" as a note_id.
@router.get("/api/v5/shelf/notes/folders")
def shelf_folders_list(request: Request,
                       parent_id: str | None = Query(default=None, max_length=100),
                       flat: bool = Query(default=False),
                       p: Principal = ReadAuth) -> dict:
    """List folders for the current user. ``flat=true`` returns the whole
    folder tree (for client-side nesting)."""
    folders = _call(_service(request).list_folders, _actor(p),
                    parent_id=parent_id, flat=flat)
    return {"folders": folders, "count": len(folders),
            "schema_version": SCHEMA_VERSION}


@router.get("/api/v5/shelf/notes/collections")
def shelf_collections_list(request: Request, p: Principal = ReadAuth) -> dict:
    collections = _call(_service(request).list_collections, _actor(p))
    return {"collections": collections, "count": len(collections),
            "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/collections", status_code=201)
def shelf_collection_create(body: CollectionCreateIn, request: Request,
                            p: Principal = WriteAuth) -> dict:
    collection = _call(_service(request).create_collection, _actor(p),
                       name=body.name, note_ids=body.note_ids)
    return {"collection": collection, "schema_version": SCHEMA_VERSION}


@router.patch("/api/v5/shelf/notes/collections/{collection_id}")
def shelf_collection_update(collection_id: str, body: CollectionUpdateIn, request: Request,
                            p: Principal = WriteAuth) -> dict:
    collection = _call(_service(request).update_collection, _actor(p), collection_id,
                       name=body.name, note_ids=body.note_ids)
    return {"collection": collection, "schema_version": SCHEMA_VERSION}


@router.get("/api/v5/shelf/notes/stats")
def shelf_notes_stats(request: Request,
                      p: Principal = ReadAuth) -> dict:
    """Dashboard aggregates: counts by status, top tags, 30-day activity,
    revision and promotion totals."""
    stats = _call(_service(request).stats, _actor(p))
    return {**stats, "schema_version": SCHEMA_VERSION}


@router.get("/api/v5/shelf/notes/graph")
def shelf_notes_graph(request: Request,
                      p: Principal = ReadAuth) -> dict:
    """Get the full note graph for visualization."""
    graph = _call(_service(request).get_graph, _actor(p))
    return {**graph, "schema_version": SCHEMA_VERSION}


@router.get("/api/v5/shelf/notes/{note_id}")
def shelf_note_get(note_id: str, request: Request,
                   p: Principal = ReadAuth) -> dict:
    """Full note: current body, tags, provenance links, promotion record
    (with ``stale`` flag when the promoted revision != current)."""
    note = _call(_service(request).get, _actor(p), note_id)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.get("/api/v5/shelf/notes/{note_id}/revisions")
def shelf_note_revisions(note_id: str, request: Request,
                         with_body: bool = Query(default=False),
                         p: Principal = ReadAuth) -> dict:
    """Revision chain metadata (``with_body=true`` includes snapshots)."""
    revs = _call(_service(request).revisions, _actor(p), note_id,
                 with_body=with_body)
    return {"note_id": note_id, "revisions": revs,
            "schema_version": SCHEMA_VERSION}


@router.get("/api/v5/shelf/notes/{note_id}/revisions/{revision}")
def shelf_note_revision(note_id: str, revision: int, request: Request,
                        p: Principal = ReadAuth) -> dict:
    rev = _call(_service(request).revision, _actor(p), note_id, revision)
    return {"note_id": note_id, "revision": rev,
            "schema_version": SCHEMA_VERSION}


# ---------------------------------------------------------------------------
# writes — knowledge:write, owner-scoped via the service
# ---------------------------------------------------------------------------

@router.post("/api/v5/shelf/notes", status_code=201)
def shelf_note_create(body: NoteCreateIn, request: Request,
                      p: Principal = WriteAuth) -> dict:
    """Create a manual note. Always lands ``draft`` — saving never
    promotes. ``scope='global'`` requires an admin (service-enforced)."""
    note = _call(_service(request).create, _actor(p), title=body.title,
                 body=body.body, tags=body.tags or (),
                 scope=body.scope, change_summary=body.change_summary,
                 folder_id=body.folder_id, icon=body.icon)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/capture", status_code=201)
def shelf_note_capture(body: NoteCaptureIn, request: Request,
                       p: Principal = WriteAuth) -> dict:
    """Inbox/automated capture. HARD BOUNDARY (service-enforced): always
    ``draft``, ``origin='capture'``, no promotion record — capture can
    never promote content into personal knowledge."""
    note = _call(_service(request).capture, _actor(p), title=body.title,
                 body=body.body, tags=body.tags or (), source=body.source,
                 captured_by=body.captured_by)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/promote-evidence", status_code=201)
def shelf_note_promote_evidence(body: NotePromoteEvidenceIn,
                                request: Request,
                                p: Principal = WriteAuth) -> dict:
    """EXPLICIT promotion: research evidence → personal knowledge note.
    Requires a real user principal — the service rejects system actors;
    automated paths must use ``/capture`` instead."""
    note = _call(_service(request).promote_evidence, _actor(p),
                 evidence=body.evidence, title=body.title, body=body.body,
                 tags=body.tags or (), collection_id=body.collection_id,
                 rationale=body.rationale)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.patch("/api/v5/shelf/notes/{note_id}")
def shelf_note_update(note_id: str, body: NoteUpdateIn, request: Request,
                      p: Principal = WriteAuth) -> dict:
    """Edit title/body/tags. Appends a new revision (history preserved).
    ``expected_revision`` enables optimistic concurrency → 409 on
    conflict."""
    note = _call(_service(request).update, _actor(p), note_id,
                 title=body.title, body=body.body, tags=body.tags,
                 icon=body.icon,
                 change_summary=body.change_summary,
                 expected_revision=body.expected_revision)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/transition")
def shelf_note_transition(note_id: str, body: NoteTransitionIn,
                          request: Request,
                          p: Principal = WriteAuth) -> dict:
    """Lifecycle move: draft ⇄ published, any → archived, archived →
    published/draft. Illegal edges → 400."""
    note = _call(_service(request).transition, _actor(p), note_id,
                 body.status)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/restore")
def shelf_note_restore(note_id: str, body: NoteRestoreIn,
                       request: Request,
                       p: Principal = WriteAuth) -> dict:
    """Restore an old revision NON-DESTRUCTIVELY as a new current
    revision. ``expected_revision`` → 409 on conflict."""
    note = _call(_service(request).restore, _actor(p), note_id,
                 body.revision, change_summary=body.change_summary,
                 expected_revision=body.expected_revision)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/promote")
def shelf_note_promote(note_id: str, request: Request,
                       body: NotePromoteIn | None = None,
                       p: Principal = WriteAuth) -> dict:
    """Promote an existing note into the curated layer. Pins the CURRENT
    revision; later edits mark the record ``stale``. Body optional."""
    body = body or NotePromoteIn()
    note = _call(_service(request).promote, _actor(p), note_id,
                 collection_id=body.collection_id, rationale=body.rationale)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/revoke")
def shelf_note_revoke(note_id: str, request: Request,
                      p: Principal = WriteAuth) -> dict:
    """Revoke promotion WITHOUT deleting the note or its history."""
    note = _call(_service(request).revoke_promotion, _actor(p), note_id)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.delete("/api/v5/shelf/notes/{note_id}")
def shelf_note_delete(note_id: str, request: Request,
                      p: Principal = WriteAuth) -> dict:
    """Owner/admin hard delete (removes revisions too). Archive is the
    recoverable path; delete is explicit and final for this store."""
    _call(_service(request).delete, _actor(p), note_id)
    return {"deleted": True, "note_id": note_id,
            "schema_version": SCHEMA_VERSION}


# ---------------------------------------------------------------------------
# folder management
# ---------------------------------------------------------------------------

@router.post("/api/v5/shelf/notes/folders", status_code=201)
def shelf_folder_create(body: FolderCreateIn, request: Request,
                        p: Principal = WriteAuth) -> dict:
    """Create a folder for organizing notes."""
    folder = _call(_service(request).create_folder, _actor(p),
                   name=body.name, parent_id=body.parent_id)
    return {"folder": folder, "schema_version": SCHEMA_VERSION}


@router.patch("/api/v5/shelf/notes/folders/{folder_id}")
def shelf_folder_update(folder_id: str, body: FolderUpdateIn,
                        request: Request,
                        p: Principal = WriteAuth) -> dict:
    """Update folder name or parent."""
    folder = _call(_service(request).update_folder, _actor(p), folder_id,
                   name=body.name, parent_id=body.parent_id)
    return {"folder": folder, "schema_version": SCHEMA_VERSION}


@router.delete("/api/v5/shelf/notes/folders/{folder_id}")
def shelf_folder_delete(folder_id: str, request: Request,
                        p: Principal = WriteAuth) -> dict:
    """Delete a folder (notes are moved to root)."""
    _call(_service(request).delete_folder, _actor(p), folder_id)
    return {"deleted": True, "folder_id": folder_id,
            "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/move")
def shelf_note_move(note_id: str, body: NoteMoveIn,
                    request: Request,
                    p: Principal = WriteAuth) -> dict:
    """Move a note to a folder (or to root with folder_id=null)."""
    note = _call(_service(request).move_note_to_folder, _actor(p), note_id,
                 folder_id=body.folder_id, sort_order=body.sort_order)
    return {"note": note, "schema_version": SCHEMA_VERSION}


# ---------------------------------------------------------------------------
# references & graph
# ---------------------------------------------------------------------------

@router.get("/api/v5/shelf/notes/{note_id}/references")
def shelf_note_references(note_id: str, request: Request,
                          p: Principal = ReadAuth) -> dict:
    """Get outgoing wiki-link references from a note."""
    refs = _call(_service(request).get_references, _actor(p), note_id)
    return {**refs, "schema_version": SCHEMA_VERSION}


@router.get("/api/v5/shelf/notes/{note_id}/backlinks")
def shelf_note_backlinks(note_id: str, request: Request,
                         p: Principal = ReadAuth) -> dict:
    """Get incoming references (backlinks) to a note."""
    backlinks = _call(_service(request).get_backlinks, _actor(p), note_id)
    return {**backlinks, "schema_version": SCHEMA_VERSION}


# ---------------------------------------------------------------------------
# collaboration: comments, activity, sharing
# ---------------------------------------------------------------------------

class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


class ShareIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=200)


@router.get("/api/v5/shelf/notes/{note_id}/comments")
def shelf_note_comments(note_id: str, request: Request,
                        p: Principal = ReadAuth) -> dict:
    comments = _call(_service(request).list_comments, _actor(p), note_id)
    return {"note_id": note_id, "comments": comments,
            "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/comments", status_code=201)
def shelf_note_comment_add(note_id: str, body: CommentIn, request: Request,
                           p: Principal = WriteAuth) -> dict:
    comment = _call(_service(request).add_comment, _actor(p), note_id,
                    body=body.body)
    return {"comment": comment, "schema_version": SCHEMA_VERSION}


@router.delete("/api/v5/shelf/notes/{note_id}/comments/{comment_id}")
def shelf_note_comment_delete(note_id: str, comment_id: str,
                              request: Request,
                              p: Principal = WriteAuth) -> dict:
    _call(_service(request).delete_comment, _actor(p), note_id, comment_id)
    return {"deleted": True, "schema_version": SCHEMA_VERSION}


@router.get("/api/v5/shelf/notes/{note_id}/activity")
def shelf_note_activity(note_id: str, request: Request,
                        p: Principal = ReadAuth) -> dict:
    events = _call(_service(request).activity, _actor(p), note_id)
    return {"note_id": note_id, "activity": events,
            "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/share")
def shelf_note_share(note_id: str, body: ShareIn, request: Request,
                     p: Principal = WriteAuth) -> dict:
    """Share a personal note with another user (read + comment only)."""
    note = _call(_service(request).share, _actor(p), note_id,
                 user_id=body.user_id)
    return {"note": note, "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/unshare")
def shelf_note_unshare(note_id: str, body: ShareIn, request: Request,
                       p: Principal = WriteAuth) -> dict:
    note = _call(_service(request).unshare, _actor(p), note_id,
                 user_id=body.user_id)
    return {"note": note, "schema_version": SCHEMA_VERSION}


# ---------------------------------------------------------------------------
# attachments
# ---------------------------------------------------------------------------

from fastapi import File, UploadFile  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402


class LinkAttachmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    url: str = Field(min_length=1, max_length=2000)


@router.get("/api/v5/shelf/attachments/{att_id}/file")
def shelf_attachment_file(att_id: str, request: Request,
                          p: Principal = ReadAuth):
    """Download an uploaded attachment (visibility follows parent note)."""
    svc = _service(request)
    meta, fpath = _call(svc.get_attachment, _actor(p), att_id)
    if meta["kind"] == "link":
        raise HTTPException(400, "Link attachments have no file.")
    if not fpath.exists():
        raise HTTPException(404, "Attachment file missing.")
    return FileResponse(str(fpath),
                        media_type=meta.get("content_type") or "application/octet-stream",
                        filename=meta["name"])


@router.get("/api/v5/shelf/notes/{note_id}/attachments")
def shelf_note_attachments(note_id: str, request: Request,
                           p: Principal = ReadAuth) -> dict:
    atts = _call(_service(request).list_attachments, _actor(p), note_id)
    return {"note_id": note_id, "attachments": atts,
            "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/attachments", status_code=201)
async def shelf_note_attachment_upload(note_id: str, request: Request,
                                       p: Principal = WriteAuth,
                                       file: UploadFile = File(...)):
    """Upload a file/image attachment (≤10 MB)."""
    import uuid as _uuid
    svc = _service(request)
    data = await file.read(svc.MAX_ATTACHMENT + 1)
    if len(data) > svc.MAX_ATTACHMENT:
        raise HTTPException(413, "Attachment exceeds 10 MB.")
    if not data:
        raise HTTPException(400, "Empty file.")
    name = file.filename or "file"
    safe = "".join(c if c.isalnum() or c in "._- " else "_" for c in name)[:200]
    att_dir = Path(request.app.state.settings.data_root) / "shelf_attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    stored = f"{_uuid.uuid4().hex[:20]}_{safe}"
    (att_dir / stored).write_bytes(data)
    ctype = file.content_type or "application/octet-stream"
    kind = "image" if ctype.startswith("image/") else "file"
    att = _call(svc.add_attachment, _actor(p), note_id, name=name, kind=kind,
                path=stored, content_type=ctype, size=len(data))
    return {"attachment": att, "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/shelf/notes/{note_id}/attachments/link", status_code=201)
def shelf_note_attachment_link(note_id: str, body: LinkAttachmentIn,
                               request: Request,
                               p: Principal = WriteAuth) -> dict:
    """Attach an external link (no file stored)."""
    att = _call(_service(request).add_attachment, _actor(p), note_id,
                name=body.name, kind="link", url=body.url)
    return {"attachment": att, "schema_version": SCHEMA_VERSION}


@router.delete("/api/v5/shelf/notes/{note_id}/attachments/{att_id}")
def shelf_note_attachment_delete(note_id: str, att_id: str,
                                 request: Request,
                                 p: Principal = WriteAuth) -> dict:
    _call(_service(request).delete_attachment, _actor(p), att_id)
    return {"deleted": True, "schema_version": SCHEMA_VERSION}
