"""V5 source-intake HTTP surface — additive, flag-gated, auth-required.

Five DISTINCT actions (never collapsed):
  browse   POST /api/v5/intake/sources/{id}/browse    (transient probe)
  inspect  POST /api/v5/intake/sources/{id}/inspect   (transient extract)
  capture  POST /api/v5/intake/sources/{id}/capture   (flag: v5.intake_capture)
  import   POST /api/v5/intake/sources/{id}/import    (flag: v5.intake_import)
  index    POST /api/v5/intake/sources/{id}/index     (flag: v5.intake_index)

Durable jobs (Part-3 adoption): when the Sydney job runtime is available
(``app.state.sydney.jobs`` — present only while ``sydney_jobs_v1`` is on)
the ``index`` action enqueues a ``v5.intake_index`` job instead of awaiting
the ingest pipeline in-request; the worker thread runs the same
``SourceIntakeService.index_source`` path (parse → chunk → embed →
add_chunks + provenance). With the runtime absent the endpoint keeps the
synchronous ``await`` — flag-off behavior is unchanged.

Flag-off behavior: the whole surface 404s when ``v5.source_intake`` is off;
each gated action additionally 404s when its own flag is off (flags gate
availability only — owner-scoped authz is enforced in the service).
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from ..security import Principal, require_scope
from ..v5.flags import v5_flag_enabled
from ..v5.intake.service import IntakeError, SourceIntakeService

router = APIRouter(prefix="/api/v5/intake", tags=["v5-intake"])

log = logging.getLogger(__name__)

read_dep = require_scope("knowledge:read")
write_dep = require_scope("knowledge:write")

_MASTER_FLAG = "v5.source_intake"
_ACTION_FLAGS = {
    "capture": "v5.intake_capture",
    "import": "v5.intake_import",
    "index": "v5.intake_index",
}


def _service(request: Request) -> SourceIntakeService:
    return SourceIntakeService.shared(request.app.state.settings)


def _require_flag(request: Request, key: str) -> None:
    """Flag-gated availability → 404 when off (same contract as v4)."""
    if not v5_flag_enabled(request.app.state.settings, key):
        raise HTTPException(404, "Not Found")


def _require_master(request: Request) -> None:
    _require_flag(request, _MASTER_FLAG)


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except IntakeError as exc:
        raise HTTPException(exc.status_code, exc.detail) from None


class RegisterBody(BaseModel):
    kind: str = Field(pattern=r"^(url|local_doc|api)$")
    uri: str = Field(min_length=1, max_length=2048)
    name: str | None = Field(default=None, max_length=255)
    visibility: str = Field(default="private", pattern=r"^private$")
    origin_meta: dict[str, Any] | None = None


class ImportBody(BaseModel):
    collection_id: str = Field(min_length=1, max_length=64)


class RenameBody(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class ArchiveBody(BaseModel):
    archived: bool = True


@router.get("/sources")
def list_sources(request: Request, q: str | None = None,
                 include_archived: bool = False,
                 p: Principal = Depends(read_dep)) -> dict:
    _require_master(request)
    svc = _service(request)
    return {"sources": _call(svc.list, p, q=q,
                             include_archived=include_archived),
            "schema_version": "v5.contracts/1"}


@router.post("/sources", status_code=201)
def register_source(body: RegisterBody, request: Request,
                    p: Principal = Depends(write_dep)) -> dict:
    _require_master(request)
    svc = _service(request)
    return _call(svc.register, kind=body.kind, uri=body.uri, name=body.name,
                 visibility=body.visibility, principal=p,
                 origin_meta=body.origin_meta)


@router.get("/sources/{source_id}")
def get_source(source_id: str, request: Request,
               p: Principal = Depends(read_dep)) -> dict:
    _require_master(request)
    svc = _service(request)
    return _call(svc.get, source_id, p)


@router.patch("/sources/{source_id}")
def rename_source(source_id: str, body: RenameBody, request: Request,
                  p: Principal = Depends(write_dep)) -> dict:
    """Owner-scoped display-name update; kind/URI stay immutable."""
    _require_master(request)
    svc = _service(request)
    return _call(svc.rename, source_id, p, body.name)


@router.post("/sources/{source_id}/archive")
def archive_source(source_id: str, body: ArchiveBody, request: Request,
                   p: Principal = Depends(write_dep)) -> dict:
    """Soft-hide (archived=true) or restore (archived=false) a source.
    Snapshots and the imported document are untouched — only delete
    removes data."""
    _require_master(request)
    svc = _service(request)
    return _call(svc.set_archived, source_id, p, body.archived)


@router.get("/sources/{source_id}/content")
def source_content(source_id: str, request: Request,
                   snapshot_id: str | None = None,
                   max_chars: int | None = None,
                   p: Principal = Depends(read_dep)) -> dict:
    """Extracted text of a CAPTURED snapshot (default: latest) — stable
    evidence tied to snapshot provenance, never a refetch."""
    _require_master(request)
    svc = _service(request)
    return _call(svc.content, source_id, p, max_chars=max_chars,
                 snapshot_id=snapshot_id)


@router.get("/sources/{source_id}/snapshots")
def list_snapshots(source_id: str, request: Request,
                   p: Principal = Depends(read_dep)) -> dict:
    _require_master(request)
    svc = _service(request)
    return {"snapshots": _call(svc.snapshots, source_id, p)}


@router.delete("/sources/{source_id}")
def delete_source(source_id: str, request: Request,
                  p: Principal = Depends(write_dep)) -> dict:
    """Delete the caller-owned source, its snapshots and its linked index doc."""
    _require_master(request)
    return _call(_service(request).delete_source, source_id, p,
                 request.app.state.index)


@router.post("/sources/upload", status_code=201)
async def upload_source(request: Request, file: UploadFile = File(...),
                        name: str | None = None,
                        visibility: str = "private",
                        p: Principal = Depends(write_dep)):
    """Multipart upload -> durable V5 intake source (kind=local_doc).

    File lands under data_root/uploads (inside the connector allowed
    roots), then registers through the normal service path so capture/
    import/index lifecycle applies unchanged. Size/extension validated
    by the shared parser contract; temp file is the durable source
    input (not deleted — the source record references it)."""
    _require_master(request)
    if visibility != "private":
        raise HTTPException(422, "Only private visibility is supported "
                            "for source uploads in this release.")
    import hashlib
    import secrets as _secrets
    from pathlib import Path
    from ..rag.parsers import kind_for, ParseError, SUPPORTED_EXTENSIONS
    svc = _service(request)
    fname = Path(file.filename or "upload").name[:255]
    try:
        kind_for(fname)
    except ParseError as exc:
        raise HTTPException(415, str(exc)) from None
    s = request.app.state.settings
    updir = s.data_root / "uploads"
    updir.mkdir(parents=True, exist_ok=True)
    suffix = Path(fname).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(415, f"Unsupported file type: {suffix or '(none)'}")
    tmp = updir / f"{_secrets.token_hex(12)}{suffix}"
    limit = s.max_upload_mb * 1024 * 1024
    size = 0
    try:
        with tmp.open("wb") as fh:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"File exceeds the {s.max_upload_mb} MB upload limit.")
                fh.write(chunk)
        if size == 0:
            raise HTTPException(400, "The uploaded file is empty.")
        rec = _call(svc.register, kind="local_doc", uri=str(tmp),
                    name=name or fname, visibility=visibility, principal=p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return {"source": rec, "schema_version": "v5.contracts/1"}


@router.post("/sources/{source_id}/browse")
def browse_source(source_id: str, request: Request,
                  p: Principal = Depends(read_dep)) -> dict:
    """Transient reachability/metadata probe — persists nothing."""
    _require_master(request)
    svc = _service(request)
    return _call(svc.browse, source_id, p)


@router.post("/sources/{source_id}/inspect")
def inspect_source(source_id: str, request: Request,
                   p: Principal = Depends(read_dep)) -> dict:
    """Transient extraction for the current interaction — persists nothing."""
    _require_master(request)
    svc = _service(request)
    return _call(svc.inspect, source_id, p)


@router.post("/sources/{source_id}/capture")
def capture_source(source_id: str, request: Request,
                   p: Principal = Depends(write_dep)) -> dict:
    """Versioned snapshot with provenance — gated by v5.intake_capture."""
    _require_flag(request, _ACTION_FLAGS["capture"])
    svc = _service(request)
    return _call(svc.capture, source_id, p)


@router.post("/sources/{source_id}/import")
def import_source(source_id: str, body: ImportBody, request: Request,
                  p: Principal = Depends(write_dep)) -> dict:
    """Retain captured payload as a knowledge document — gated separately."""
    _require_flag(request, _ACTION_FLAGS["import"])
    svc = _service(request)
    return _call(svc.import_source, source_id, p, body.collection_id,
                 request.app.state.index)


@router.post("/sources/{source_id}/index")
async def index_source(source_id: str, request: Request,
                       p: Principal = Depends(write_dep)) -> dict:
    """Trigger parse/chunk/embed indexing — gated by v5.intake_index.

    Durable path (``sydney_jobs_v1`` on): enqueue ``v5.intake_index`` and
    return the queued job row; the worker runs the identical service call.
    Sync path (runtime absent): await the ingest pipeline in-request —
    unchanged legacy behavior.
    """
    _require_flag(request, _ACTION_FLAGS["index"])
    svc = _service(request)
    st = request.app.state
    # Cheap pre-validation shared by both paths: unknown/unauthorized
    # source and missing import must 4xx before anything is queued.
    try:
        rec = svc._record_or_404(source_id)  # noqa: SLF001 - router gate
        svc._authorize(rec, p, write=True)   # noqa: SLF001 - same contract
        if not rec.get("document_id"):
            raise IntakeError("import required before index.", 409)
    except IntakeError as exc:
        raise HTTPException(exc.status_code, exc.detail) from None
    enqueued = _enqueue_index(request, source_id, p)
    if enqueued is not None:
        return {"action": "index", "source_id": source_id,
                "status": "queued", "queued": True,
                "sydney_job": enqueued,
                "schema_version": "v5.contracts/1"}
    return await _call_async(svc.index_source, source_id, p, st.index,
                             st.models,
                             st.pipeline._embedding_model_name)


async def _call_async(coro_fn, *args, **kwargs):
    try:
        return await coro_fn(*args, **kwargs)
    except IntakeError as exc:
        raise HTTPException(exc.status_code, exc.detail) from None


# ------------------------------------------------- durable index (jobs) ----

def _jobs_runtime(request: Request) -> Any | None:
    """Sydney job runtime when available (``sydney_jobs_v1`` flag-gated).

    ``app.state.sydney.jobs`` is ``None`` while the flag is off, so a
    ``None`` return here IS the sync-fallback signal. Mirrors
    ``routers/v4_research.py::_jobs_runtime``.
    """
    sydney = getattr(request.app.state, "sydney", None)
    if sydney is None:
        return None
    try:
        return getattr(sydney, "jobs", None)
    except Exception:  # noqa: BLE001 - runtime build must not break POST
        log.warning("v5.intake: sydney job runtime unavailable",
                    exc_info=True)
        return None


def _enqueue_index(request: Request, source_id: str,
                   principal: Principal) -> dict[str, Any] | None:
    """Lazily register ``v5.intake_index`` and enqueue the index run.

    Returns the enqueued job row, or ``None`` when the Sydney job runtime
    is unavailable (caller keeps the synchronous ``await`` path). Validates
    the same preconditions the sync path hits first (source exists,
    owner-scoped authz, import-before-index) so a bad request still 4xxs
    instead of queueing a doomed job.
    """
    jobs = _jobs_runtime(request)
    if jobs is None:
        return None
    from ..v5.intake import jobs as intake_jobs
    st = request.app.state
    settings = st.settings
    # Resolve everything request-scoped NOW — the handler runs later on a
    # worker thread where the Request object is gone.
    embedding_model = st.pipeline._embedding_model_name

    def _service_factory() -> SourceIntakeService:
        # Fresh instance per job: sqlite stores (intake + v5_parse
        # provenance) then live on the worker thread that uses them.
        return SourceIntakeService(settings)

    handler = jobs.handlers.get(intake_jobs.INTAKE_INDEX_JOB_KIND)
    if handler is None:
        handler = intake_jobs.make_handler(
            _service_factory, st.index, st.models, embedding_model)
    intake_jobs.register_handler(jobs, handler)
    return intake_jobs.enqueue_index(jobs, source_id, principal)
