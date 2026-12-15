from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field

from ..rag.ingest import embed_texts, ingest_path
from ..rag.file_store import FileVectorStore, VectorStoreError, generate_vector_store
from ..rag.parsers import SUPPORTED_EXTENSIONS, ParseError, kind_for
from ..security import Principal, require_admin, require_scope

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])
read_dep = require_scope("knowledge:read")
write_dep = require_scope("knowledge:write")
log = logging.getLogger(__name__)


def _sydney_jobs(request: Request):
    """Durable-job runtime when the sydney_jobs_v1 flag is enabled."""
    rt = getattr(request.app.state, "sydney", None)
    if rt is None or not rt.flags.get("sydney_jobs_v1"):
        return None
    try:
        return rt.jobs
    except Exception:  # noqa: BLE001 - never break uploads on job runtime
        log.warning("sydney job runtime unavailable; ingesting inline",
                    exc_info=True)
        return None


class CollectionBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    scope: str = Field(default="personal", pattern=r"^(personal|global)$")


class SearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    collection_ids: list[str] | None = None
    document_id: str | None = Field(default=None, max_length=128)
    page: int | None = Field(default=None, ge=1)
    quote: str | None = Field(default=None, min_length=1, max_length=1000)
    limit: int = Field(default=8, ge=1, le=50)
    kind: str | None = Field(default=None, max_length=40)
    tags: list[str] = Field(default_factory=list, max_length=32)
    language: str | None = Field(default=None, max_length=35)
    source_system: str | None = Field(default=None, max_length=120)
    source_uri: str | None = Field(default=None, max_length=2000)
    created_after: str | None = Field(default=None, max_length=40)
    created_before: str | None = Field(default=None, max_length=40)


class VectorStoreGenerateBody(BaseModel):
    knowledge_folder: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=120)
    dimensions: int = Field(default=640, ge=1, le=8192)


class VectorStoreActivateBody(BaseModel):
    model: str = Field(min_length=1, max_length=120)


class DocumentStatusBody(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=200)


def _collection_for(request: Request, p: Principal, collection_id: str, write: bool) -> dict:
    col = request.app.state.index.get_collection(collection_id)
    if not col:
        raise HTTPException(404, "Collection not found.")
    if col["owner_id"] is None:
        if write and not p.is_admin:
            raise HTTPException(403, "Only administrators can modify global collections.")
    elif col["owner_id"] != p.user_id:
        role = request.app.state.index.member_role(collection_id, p.user_id)
        if role is None:
            raise HTTPException(404, "Collection not found.")  # don't reveal other users' collections
        if write and role != "editor":
            raise HTTPException(403, "Viewer membership is read-only.")
    return col


def _embedding_model(request: Request) -> str:
    return request.app.state.pipeline._embedding_model_name


@router.get("/formats")
def formats() -> dict:
    return {"extensions": SUPPORTED_EXTENSIONS}


@router.get("/collections")
def collections(request: Request, p: Principal = Depends(read_dep)) -> list[dict]:
    return request.app.state.index.visible_collections(p.user_id)


@router.post("/collections")
def create_collection(body: CollectionBody, request: Request, p: Principal = Depends(write_dep)) -> dict:
    if body.scope == "global" and not p.is_admin:
        raise HTTPException(403, "Only administrators can create global collections.")
    owned = request.app.state.index.visible_collections(p.user_id, include_global=False)
    if body.scope == "personal" and len(owned) >= 50:
        raise HTTPException(400, "Collection limit reached (50).")
    return request.app.state.index.create_collection(body.name.strip(), None if body.scope == "global" else p.user_id,
                                                     body.description.strip())


@router.delete("/collections/{collection_id}")
def delete_collection(collection_id: str, request: Request, p: Principal = Depends(write_dep)) -> dict:
    _collection_for(request, p, collection_id, write=True)
    request.app.state.index.delete_collection(collection_id)
    return {"deleted": collection_id}


@router.get("/collections/{collection_id}/documents")
def documents(collection_id: str, request: Request,
               limit: int | None = Query(default=None, ge=1, le=1000),
               offset: int = Query(default=0, ge=0),
               p: Principal = Depends(read_dep)) -> list[dict]:
    index = request.app.state.index
    visible = index.visible_collections(p.user_id)
    if not any(row["collection_id"] == collection_id for row in visible):
        raise HTTPException(404, "Collection not found.")
    output = index.list_documents(collection_id)
    output.extend(index.file_vector_store.list_documents([collection_id]))
    output.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    start = max(0, offset)
    return output[start:start + limit] if limit is not None else output[start:]


@router.get("/documents")
def all_documents(request: Request, p: Principal = Depends(read_dep)) -> list[dict]:
    """Flat document list across every collection visible to the caller.

    Same visibility rule as ``/collections`` (own + global, deleted and
    archived hidden); each row already carries ``collection_id`` so clients
    can group without N+1 per-collection requests.
    """
    index = request.app.state.index
    cols = index.visible_collections(p.user_id)
    collection_ids = [c["collection_id"] for c in cols]
    output = index.list_documents_for_collections(collection_ids)
    output.extend(index.file_vector_store.list_documents(collection_ids))
    output.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    return output


@router.post("/collections/{collection_id}/documents", status_code=202)
async def upload(collection_id: str, request: Request, file: UploadFile = File(...),
                 p: Principal = Depends(write_dep)) -> dict:
    _collection_for(request, p, collection_id, write=True)
    s = request.app.state.settings
    name = Path(file.filename or "upload").name[:255]
    try:
        kind = kind_for(name)
    except ParseError as exc:
        raise HTTPException(415, str(exc)) from None
    updir = s.data_root / "uploads"
    updir.mkdir(parents=True, exist_ok=True)
    tmp = updir / f"{secrets.token_hex(12)}{Path(name).suffix.lower()}"
    limit = s.max_upload_mb * 1024 * 1024
    digest, size = hashlib.sha256(), 0
    try:
        with tmp.open("wb") as fh:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"File exceeds the {s.max_upload_mb} MB upload limit.")
                digest.update(chunk)
                fh.write(chunk)
        if size == 0:
            raise HTTPException(400, "The uploaded file is empty.")
        index = request.app.state.index
        try:
            doc = index.create_document(
                collection_id, name, kind, digest.hexdigest(), size, p.user_id,
                meta={
                    "provenance_version": 1,
                    "source": {
                        "type": "user_upload",
                        "system": "rama_knowledge",
                        "filename": name,
                        "mime_type": (file.content_type or "")[:120],
                        "uploaded_by": p.user_id,
                        "sha256": digest.hexdigest(),
                    },
                },
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    # durable path: hand parsing+embedding+indexing to the sydney job workers
    # so the API process never blocks on ingestion. Falls back to the legacy
    # in-process asyncio task when the job runtime is unavailable.
    jobs = _sydney_jobs(request)
    if jobs is not None:
        try:
            job = jobs.enqueue(
                "sydney.parse_document",
                {"target": "knowledge",
                 "collection_id": collection_id,
                 "document_id": doc["document_id"],
                 "file_path": str(tmp),
                 "filename": name,
                 "user_id": p.user_id,
                 "embedding_model": _embedding_model(request),
                 "delete_after": True},
                idempotency_key=f"sydney.parse_document:{doc['document_id']}")
        except Exception:  # noqa: BLE001 - fall back to inline ingestion
            log.warning("failed to enqueue parse job; ingesting inline",
                        exc_info=True)
        else:
            return {**doc, "job_id": job["job_id"],
                    "ingest_status": "queued", "ingestion": "queued"}
    task = asyncio.create_task(ingest_path(index, request.app.state.models, _embedding_model(request),
                                           doc["document_id"], collection_id, tmp, name))
    request.app.state.tasks.add(task)
    task.add_done_callback(request.app.state.tasks.discard)
    return doc


@router.get("/documents/{document_id}")
def document(document_id: str, request: Request, p: Principal = Depends(read_dep)) -> dict:
    doc = request.app.state.index.get_document(document_id)
    if doc:
        _collection_for(request, p, doc["collection_id"], write=False)
        return _document_with_ingestion(request, doc)
    index = request.app.state.index
    visible_ids = [col["collection_id"] for col in index.visible_collections(p.user_id)]
    canonical = index.file_vector_store.get_document(document_id, visible_ids)
    if not canonical:
        raise HTTPException(404, "Document not found.")
    return canonical


def _document_with_ingestion(request: Request, doc: dict) -> dict:
    out = dict(doc)
    # surface the durable ingest job (queued/running/succeeded/failed/cancelled)
    # alongside the document's own processing/ready/failed status
    jobs = _sydney_jobs(request)
    if jobs is not None:
        try:
            document_id = doc["document_id"]
            job = (jobs.store.get_by_idempotency(
                       f"sydney.parse_document:{document_id}")
                   or jobs.store.get_by_idempotency(
                       f"sydney.ingest_document:{document_id}"))
        except Exception:  # noqa: BLE001
            job = None
        if job is not None:
            out["job"] = jobs.store.detail(job.job_id) or job.as_dict()
            out["ingestion"] = job.status
    return out


@router.post("/documents/status")
def document_status(body: DocumentStatusBody, request: Request,
                    p: Principal = Depends(read_dep)) -> list[dict]:
    """Return authorized ingestion state for a bounded batch of documents."""
    output = []
    for document_id in dict.fromkeys(body.document_ids):
        doc = request.app.state.index.get_document(document_id)
        if not doc:
            continue
        _collection_for(request, p, doc["collection_id"], write=False)
        output.append(_document_with_ingestion(request, doc))
    return output


PREVIEW_CHARS = 20_000
MAX_PREVIEW_CHARS = 200_000


def _preview_elements(sections: list[dict], *, max_chars: int = MAX_PREVIEW_CHARS) -> list[dict]:
    elements: list[dict] = []
    remaining = max_chars
    for index, section in enumerate(sections):
        if remaining <= 0:
            break
        if not isinstance(section, dict):
            continue
        text = str(section.get("text") or "").strip()
        if not text:
            continue
        bounded = text[:remaining]
        elements.append({"id": str(section.get("id") or f"section-{index + 1}"),
                         "type": "text",
                         "page": section.get("page"), "text": bounded})
        remaining -= len(bounded)
    return elements


def _preview_from_parsed(request: Request, document_id: str, user_id: str) -> dict | None:
    """Full parsed text for sydney workspace documents (``parsed.json`` store).

    Sydney docs keep their parsed text under ``data/sydney_documents/`` keyed
    by the sydney document id; ``projects.document_by_knowledge_id`` maps the
    knowledge document id back to it. Returns ``None`` when the workspace
    runtime/flags are off or the doc isn't a sydney document.
    """
    rt = getattr(request.app.state, "sydney", None)
    ws = getattr(rt, "workspace", None) if rt is not None else None
    if ws is None or ws.projects is None:
        return None
    try:
        sdoc = ws.projects.document_by_knowledge_id(document_id)
    except Exception:  # noqa: BLE001 - preview must never break on the sydney store
        return None
    if not sdoc:
        return None
    try:
        return ws.read_document(str(sdoc["document_id"]), user_id)
    except Exception:  # noqa: BLE001 - e.g. owner mismatch; fall back to chunks
        return None


def _preview_from_pending_upload(request: Request, document_id: str,
                                 collection_id: str) -> dict | None:
    """Read the temporary source for a knowledge document still being indexed.

    Upload jobs retain their staged file until parsing/indexing completes. Keep
    preview available during that interval, while restricting reads to the
    platform's upload staging directory and the exact document/collection job.
    """
    jobs = _sydney_jobs(request)
    if jobs is None:
        return None
    try:
        job = (jobs.store.get_by_idempotency(f"sydney.parse_document:{document_id}")
               or jobs.store.get_by_idempotency(f"sydney.ingest_document:{document_id}"))
    except Exception:  # noqa: BLE001 - a preview should still fall back to chunks
        return None
    if job is None or job.status not in {"queued", "running"}:
        return None
    payload = job.payload or {}
    if (payload.get("document_id") != document_id
            or payload.get("collection_id") != collection_id
            or payload.get("target", "knowledge") != "knowledge"):
        return None
    try:
        upload_root = (request.app.state.settings.data_root / "uploads").resolve()
        source_path = Path(str(payload.get("file_path") or "")).resolve()
        if not source_path.is_relative_to(upload_root) or not source_path.is_file():
            return None
        from ..rag.parsers import parse_file
        _, sections = parse_file(source_path, str(payload.get("filename") or source_path.name))
        text = "\n\n".join(str(section.get("text") or "") for section in sections).strip()
        if not text:
            return None
        return {"text": text, "chars": len(text),
                "truncated": len(text) > PREVIEW_CHARS,
                "pages": len({s.get("page") for s in sections if s.get("page") is not None}) or None,
                "chunks": 0, "source": "upload",
                "elements": _preview_elements(sections)}
    except Exception:  # noqa: BLE001 - queued source may disappear as indexing finishes
        return None
@router.get("/documents/{document_id}/preview")
def document_preview(document_id: str, request: Request,
                     max_chars: int = Query(default=PREVIEW_CHARS, ge=1,
                                            le=MAX_PREVIEW_CHARS),
                     offset_chars: int = Query(default=0, ge=0),
                     p: Principal = Depends(read_dep)) -> dict:
    """Text excerpt for the document preview pane.

    Prefers the retained ``parsed.json`` text (sydney docs); otherwise joins
    knowledge-index chunks up to ``max_chars``. Uploaded source
    files are deleted after ingest (``delete_after``), so chunks are the
    canonical fallback. Always user-scoped: foreign docs 404.
    """
    index = request.app.state.index
    doc = index.get_document(document_id)
    if not doc:
        visible_ids = [col["collection_id"] for col in index.visible_collections(p.user_id)]
        preview = index.file_vector_store.document_preview(
            document_id, visible_ids, max_chars, offset_chars)
        if not preview:
            raise HTTPException(404, "Document not found.")
        return preview
    _collection_for(request, p, doc["collection_id"], write=False)

    parsed = _preview_from_parsed(request, document_id, p.user_id)
    full_text = str((parsed or {}).get("text") or "")
    if not full_text.strip():
        parsed = _preview_from_pending_upload(request, document_id, doc["collection_id"])
        full_text = str((parsed or {}).get("text") or "")
    if full_text.strip():
        end = min(offset_chars + max_chars, len(full_text))
        page = full_text[offset_chars:end]
        return {
            "document_id": document_id,
            "name": doc["name"],
            "kind": doc.get("kind"),
            "status": doc.get("status"),
            "source": (parsed or {}).get("source") or "parsed",
            "text": page,
            "chars": len(full_text),
            "total_output_chars": len(full_text),
            "offset_chars": offset_chars,
            "next_offset_chars": offset_chars + len(page),
            "truncated": end < len(full_text),
            "pages": (parsed or {}).get("pages"),
            "chunks": doc.get("chunks") or 0,
            "elements": (parsed or {}).get("elements") or [],
        }

    parts: list[str] = []
    position = 0
    page_end = offset_chars + max_chars
    with index.connect() as c:
        stats = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(text)),0), "
            "COUNT(DISTINCT CASE WHEN page IS NOT NULL THEN page END) "
            "FROM chunks WHERE document_id=?", (document_id,)).fetchone()
        rows = c.execute(
            "SELECT text, page, ord FROM chunks WHERE document_id=? ORDER BY ord",
            (document_id,))
        element_rows = c.execute(
            "SELECT text, page, ord FROM chunks WHERE document_id=? ORDER BY ord LIMIT 500",
            (document_id,)).fetchall()
        total_chunks, total_chars, pages = (int(stats[0]), int(stats[1]),
                                            int(stats[2]) or None)
        total_output_chars = total_chars + max(total_chunks - 1, 0) * 2
        for row_index, r in enumerate(rows):
            chunk_text = str(r["text"])
            segment = ("\n\n" if row_index else "") + chunk_text
            segment_end = position + len(segment)
            if segment_end > offset_chars and position < page_end:
                start = max(offset_chars - position, 0)
                end = min(page_end - position, len(segment))
                if start < end:
                    parts.append(segment[start:end])
            position = segment_end
            if position >= page_end:
                break
    text = "".join(parts)
    next_offset_chars = offset_chars + len(text)
    return {
        "document_id": document_id,
        "name": doc["name"],
        "kind": doc.get("kind"),
        "status": doc.get("status"),
        "source": "chunks",
        "text": text,
        "chars": total_chars,
        "total_output_chars": total_output_chars,
        "offset_chars": offset_chars,
        "next_offset_chars": next_offset_chars,
        "truncated": next_offset_chars < total_output_chars,
        "pages": pages,
        "chunks": total_chunks,
        "elements": _preview_elements([
            {"id": f"chunk-{int(r['ord'])}", "page": r["page"],
             "text": str(r["text"])}
            for r in element_rows
        ]),
    }


@router.delete("/documents/{document_id}")
def delete_document(document_id: str, request: Request, p: Principal = Depends(write_dep)) -> dict:
    doc = request.app.state.index.get_document(document_id)
    if not doc:
        index = request.app.state.index
        visible_ids = [col["collection_id"] for col in index.visible_collections(p.user_id)]
        if index.file_vector_store.get_document(document_id, visible_ids):
            raise HTTPException(409, "Canonical knowledge documents are read-only in the library.")
        raise HTTPException(404, "Document not found.")
    _collection_for(request, p, doc["collection_id"], write=True)
    request.app.state.index.delete_document(document_id)
    return {"deleted": document_id}


@router.post("/search")
async def search(body: SearchBody, request: Request, p: Principal = Depends(read_dep)) -> dict:
    from .chat import visible_collection_ids
    ids = visible_collection_ids(request, p, body.collection_ids)
    if body.page is not None and not body.document_id:
        raise HTTPException(422, "A document_id is required when filtering by page.")
    if body.document_id:
        index = request.app.state.index
        doc = index.get_document(body.document_id)
        if not doc:
            doc = index.file_vector_store.get_document(body.document_id, ids)
        document_collection_id = str((doc or {}).get("collection_id") or "")
        try:
            accessible = visible_collection_ids(
                request, p, [document_collection_id] if document_collection_id else [])
        except HTTPException as exc:
            raise HTTPException(404, "Document not found.") from exc
        if not doc or document_collection_id not in accessible:
            raise HTTPException(404, "Document not found.")
        if body.collection_ids is not None and document_collection_id not in ids:
            raise HTTPException(404, "Document not found.")
        ids = [document_collection_id]
    if not ids:
        return {"results": [], "retrieval": {"backend": "none"}}
    filters = {key: getattr(body, key) for key in ("kind", "tags", "language", "source_system",
                                                    "source_uri", "created_after", "created_before",
                                                    "document_id", "page", "quote")
               if getattr(body, key) not in (None, [], "")}
    try:
        records, info = await request.app.state.pipeline.retrieve(
            body.query, ids, "standard", filters=filters)
    except VectorStoreError as exc:
        raise HTTPException(409, str(exc)) from exc
    from ..rag.pipeline import _public_record
    return {"results": [_public_record(r) for r in records[: body.limit]], "retrieval": info}


@router.get("/stats")
def stats(request: Request, p: Principal = Depends(require_admin)) -> dict:
    return request.app.state.index.stats()


def _vector_store(request: Request) -> FileVectorStore:
    return request.app.state.index.file_vector_store


def _knowledge_folder(data_root: Path, folder: str) -> Path:
    candidate = (data_root / folder).resolve()
    knowledge_root = (data_root / "knowledge_store").resolve()
    try:
        candidate.relative_to(knowledge_root)
    except ValueError:
        raise HTTPException(400, "Knowledge folder must be inside data_root/knowledge_store.") from None
    if candidate != knowledge_root:
        raise HTTPException(400, "Vector stores can only use the active knowledge_store root.")
    if not (candidate / "chunks.jsonl").is_file():
        raise HTTPException(404, "Knowledge folder does not contain chunks.jsonl.")
    return candidate


@router.get("/vector-store/status")
def vector_store_status(request: Request, p: Principal = Depends(require_admin)) -> dict:
    root = request.app.state.settings.data_root
    base = root / "knowledge_store"
    folders = []
    if base.is_dir() and (base / "chunks.jsonl").is_file():
        folders.append(str(base.relative_to(root)))
    models = []
    vector_root = root / "vector_store"
    if vector_root.is_dir():
        for folder in sorted(path for path in vector_root.iterdir() if path.is_dir()):
            manifest = folder / "manifest.json"
            if manifest.is_file():
                try:
                    import json
                    value = json.loads(manifest.read_text(encoding="utf-8"))
                    models.append({"model": folder.name, "status": value.get("status"),
                                   "count": value.get("count"),
                                   "dimensions": value.get("dimensions")})
                except (OSError, ValueError):
                    models.append({"model": folder.name, "status": "invalid"})
    active_model = _vector_store(request).active_model()
    configured_model = request.app.state.pipeline._embedding_model_name
    if configured_model and configured_model not in [item["model"] for item in models]:
        models.append({"model": configured_model, "status": "not_generated"})
    return {"knowledge_folders": folders, "models": models,
            "active_model": active_model, "configured_model": configured_model,
            "generation": getattr(request.app.state, "vector_generation", {
                "running": False, "status": "idle"})}


@router.post("/vector-store/generate", status_code=202)
async def generate_vector_store_manual(body: VectorStoreGenerateBody, request: Request,
                                       p: Principal = Depends(require_admin)) -> dict:
    """Manual-only vector generation; ingestion never calls this endpoint."""
    pipeline = request.app.state.pipeline
    models = request.app.state.models
    if models.embedder is None:
        raise HTTPException(409, "No embedding-capable backend is active.")
    if body.model != pipeline._embedding_model_name:
        raise HTTPException(409, "Select the embedding model configured for this Rama server.")
    state = getattr(request.app.state, "vector_generation", None)
    if state and state.get("running"):
        raise HTTPException(409, "A manual vector generation is already running.")
    source = _knowledge_folder(request.app.state.settings.data_root, body.knowledge_folder)
    state = {"running": True, "status": "running", "model": body.model,
             "knowledge_folder": str(source.relative_to(request.app.state.settings.data_root)),
             "count": 0, "error": None}
    request.app.state.vector_generation = state

    async def run() -> None:
        try:
            async def embed_batch(texts: list[str]) -> list[list[float]] | None:
                return await models.embed(texts)

            manifest = await generate_vector_store(
                source, request.app.state.settings.data_root / "vector_store",
                body.model, body.dimensions, embed_batch)
            state.update({"running": False, "status": "complete",
                          "count": manifest["count"], "dimensions": manifest["dimensions"]})
        except Exception as exc:  # surfaced in the owner-visible status endpoint
            log.exception("manual vector generation failed")
            state.update({"running": False, "status": "failed", "error": str(exc)[:500]})

    task = asyncio.create_task(run())
    request.app.state.tasks.add(task)
    task.add_done_callback(request.app.state.tasks.discard)
    return {"started": True, **state}


@router.post("/vector-store/activate")
def activate_vector_store(body: VectorStoreActivateBody, request: Request,
                          p: Principal = Depends(require_admin)) -> dict:
    try:
        return _vector_store(request).activate(body.model)
    except VectorStoreError as exc:
        raise HTTPException(409, str(exc)) from exc


async def _run_reindex(request: Request) -> None:
    models, index = request.app.state.models, request.app.state.index
    model = _embedding_model(request)
    st = request.app.state.reindex_state
    st.update({"running": True, "embedded": 0, "model": model,
               "error": None, "started_at": __import__("time").time()})
    try:
        # admins reindex global + all personal collections
        with index.connect() as c:
            ids = [r[0] for r in c.execute("SELECT collection_id FROM collections")]
        after = 0
        for _ in range(1000):
            batch = index.chunks_missing_embeddings(ids, model, limit=128, after_rowid=after)
            if not batch:
                break
            vecs = await embed_texts(models, [((b.get("question") + "\n" + b["text"]) if b.get("question") else b["text"]) for b in batch])
            if not vecs:
                raise RuntimeError("Embedding backend failed during reindex.")
            index.set_embeddings([(b["rowid"], v) for b, v in zip(batch, vecs, strict=True)], model)
            after = max(int(b["rowid"]) for b in batch)
            st["embedded"] += len(batch)
        st["finished_at"] = __import__("time").time()
    except Exception as exc:  # noqa: BLE001 - surface via status endpoint
        st["error"] = str(exc)[:500]
    finally:
        st["running"] = False


@router.post("/reindex-embeddings")
async def reindex(request: Request, p: Principal = Depends(require_admin)) -> dict:
    models = request.app.state.models
    if models.embedder is None:
        raise HTTPException(409, "No embedding-capable backend is active.")
    if not hasattr(request.app.state, "reindex_state"):
        request.app.state.reindex_state = {"running": False, "embedded": 0,
                                           "model": None, "error": None,
                                           "started_at": None, "finished_at": None}
    if request.app.state.reindex_state.get("running"):
        return {"started": False, "running": True, **request.app.state.reindex_state}
    task = asyncio.create_task(_run_reindex(request))
    request.app.state.tasks.add(task)
    task.add_done_callback(request.app.state.tasks.discard)
    return {"started": True, "running": True}


@router.get("/reindex-status")
def reindex_status(request: Request, p: Principal = Depends(read_dep)) -> dict:
    st = getattr(request.app.state, "reindex_state", None) or {
        "running": False, "embedded": 0, "model": None, "error": None,
        "started_at": None, "finished_at": None}
    return {"running": st.get("running"), "result": {"embedded": st.get("embedded")},
            "error": st.get("error"), "started_at": st.get("started_at"),
            "finished_at": st.get("finished_at")}


# ---- collection membership (viewer/editor roles) -------------------------

def _member_col(request: Request, p: Principal, collection_id: str, manage: bool) -> dict:
    col = _collection_for(request, p, collection_id, write=manage)
    if manage and col.get("owner_id") != p.user_id and not p.is_admin:
        raise HTTPException(403, "Only the collection owner or an administrator can manage members")
    return col


@router.get("/collections/{collection_id}/members")
def collection_members(collection_id: str, request: Request, p: Principal = Depends(read_dep)) -> dict:
    col = _member_col(request, p, collection_id, manage=False)
    index = request.app.state.index
    # users live in the platform account store, not the index DB
    users = {u.get("user_id"): u for u in request.app.state.accounts.list_users()}
    with index.connect() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT user_id,role,created_at FROM collection_members WHERE collection_id=?", (collection_id,))]
    members = [{**r, "username": (users.get(r["user_id"]) or {}).get("username", r["user_id"])} for r in rows]
    return {"owner_id": col.get("owner_id"), "members": members}


class MemberBody(BaseModel):
    username: str = Field(min_length=1, max_length=160)
    role: str = Field(default="viewer")


@router.post("/collections/{collection_id}/members")
def add_collection_member(collection_id: str, body: MemberBody, request: Request,
                          p: Principal = Depends(write_dep)) -> dict:
    _member_col(request, p, collection_id, manage=True)
    role = body.role.lower()
    if role not in {"viewer", "editor"}:
        raise HTTPException(422, "Role must be viewer or editor")
    users = request.app.state.accounts.list_users()
    target = next((u for u in users if str(u.get("username", "")).lower() == body.username.strip().lower()
                   and u.get("account_status", "active") == "active"), None)
    if not target:
        raise HTTPException(404, "User not found")
    with request.app.state.index.connect() as c:
        c.execute("INSERT INTO collection_members(collection_id,user_id,role,created_at) VALUES(?,?,?,?) "
                  "ON CONFLICT(collection_id,user_id) DO UPDATE SET role=excluded.role",
                  (collection_id, target["user_id"], role, __import__("time").time()))
    return {"ok": True, "username": target["username"], "role": role}


@router.delete("/collections/{collection_id}/members/{member_user_id}")
def remove_collection_member(collection_id: str, member_user_id: str, request: Request,
                             p: Principal = Depends(write_dep)) -> dict:
    _member_col(request, p, collection_id, manage=True)
    with request.app.state.index.connect() as c:
        c.execute("DELETE FROM collection_members WHERE collection_id=? AND user_id=?",
                  (collection_id, member_user_id))
    return {"ok": True}
