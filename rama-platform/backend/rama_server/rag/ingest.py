"""Document ingestion: parse -> chunk -> index; vectors are generated externally."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from ..llm.base import BackendError
from ..aib.telemetry import BUS, traced_stage
from .index import KnowledgeIndex, build_embedding_text, chunk_sections, enforce_embedding_cap, sha256_file
from .parsers import SUPPORTED_EXTENSIONS, ParseError, is_boilerplate_filename, parse_file

log = logging.getLogger("rama.ingest")
EMBED_BATCH = 32


class IngestCancelled(Exception):
    """Cooperative cancellation raised mid-ingest via ``should_cancel``."""


def _check_cancel(should_cancel) -> None:
    if should_cancel is not None and should_cancel():
        raise IngestCancelled("ingestion cancelled")


async def embed_texts(models, texts: list[str], *, progress=None,
                      should_cancel=None) -> list[list[float]] | None:
    """Embed ``texts`` in batches.

    ``progress`` (optional) is called as ``progress(done, total)`` after each
    batch; ``should_cancel`` (optional) is polled between batches and raises
    :class:`IngestCancelled` when it returns true.
    """
    if models.embedder is None or not texts:
        return None
    out: list[list[float]] = []
    total = len(texts)
    try:
        for i in range(0, total, EMBED_BATCH):
            _check_cancel(should_cancel)
            batch_started = asyncio.get_running_loop().time()
            batch = await models.embed(texts[i:i + EMBED_BATCH])
            if not batch or len(batch) != len(texts[i:i + EMBED_BATCH]):
                return None
            out.extend(batch)
            BUS.publish("embedding.batch_done", {"status": "ok", "batch_size": len(batch),
                        "dimensions": len(batch[0]) if batch else 0,
                        "duration_ms": round((asyncio.get_running_loop().time()-batch_started)*1000, 2),
                        "done": len(out), "total": total})
            if progress is not None:
                progress(min(i + EMBED_BATCH, total), total)
    except BackendError as exc:
        log.warning("embedding failed, indexing lexically only: %s", exc)
        return None
    return out


async def ingest_path(index: KnowledgeIndex, models, embedding_model: str, document_id: str,
                      collection_id: str, path: Path, filename: str, delete_after: bool = True,
                      progress=None, should_cancel=None,
                      defer_embeddings: bool = True) -> dict:
    """Parse -> chunk -> index one file, deferring vector generation by default.

    ``progress`` (optional) is called as ``progress(stage, fraction)`` at
    milestones (``parsed``/``chunked``/``indexing``/``indexed``);
    ``should_cancel`` (optional) is polled between stages/batches and aborts
    with a ``cancelled`` result instead of ``failed``.
    """
    try:
        file_bytes = path.stat().st_size if path.exists() else 0
        with traced_stage("ingestion.document_loaded", filename=filename,
                          file_type=path.suffix.lower(), size_bytes=file_bytes):
            pass
        with traced_stage("ingestion.parse", filename=filename, file_type=path.suffix.lower()):
            _kind, sections = await asyncio.to_thread(parse_file, path, filename)
        _check_cancel(should_cancel)
        if progress is not None:
            progress("parsed", 0.2)
        with traced_stage("chunking.completed", filename=filename, section_count=len(sections)) as chunk_stage:
            chunks = enforce_embedding_cap(chunk_sections(sections))
            token_counts = [int(c.get("token_count") or 0) for c in chunks]
            bins = {"0_128": 0, "129_256": 0, "257_400": 0, "401_512": 0, "513_plus": 0}
            for count in token_counts:
                key = "0_128" if count <= 128 else "129_256" if count <= 256 else "257_400" if count <= 400 else "401_512" if count <= 512 else "513_plus"
                bins[key] += 1
            chunk_stage.update({"chunk_count": len(chunks),
                                "token_min": min(token_counts, default=0),
                                "token_avg": round(sum(token_counts)/len(token_counts), 1) if token_counts else 0,
                                "token_max": max(token_counts, default=0), "size_histogram": bins})
        if not chunks:
            raise ParseError("No extractable text was found in this file.")
        if progress is not None:
            progress("chunked", 0.3)
        n_chunks = len(chunks)

        def _embed_progress(done: int, total: int) -> None:
            if progress is not None and total:
                # embedding spans roughly 30% -> 80% of the job
                progress("embedding", round(0.3 + 0.5 * done / total, 3))

        vecs = None
        if not defer_embeddings:
            vecs = await embed_texts(models, [build_embedding_text(c) for c in chunks],
                                     progress=_embed_progress, should_cancel=should_cancel)
        _check_cancel(should_cancel)
        if progress is not None:
            progress("indexing", 0.9)
        n = await asyncio.to_thread(index.add_chunks, document_id, collection_id, chunks, len(sections),
                                    vecs, embedding_model if vecs else None)
        BUS.publish("ingestion.document_done", {"status": "ok", "document_id": document_id,
                    "filename": filename, "file_type": path.suffix.lower(), "size_bytes": file_bytes,
                    "chunk_count": n, "embedded": bool(vecs)})
        if progress is not None:
            progress("indexed", 1.0)
        return {"document_id": document_id, "status": "ready", "chunks": n,
                "chunk_count": n_chunks,
                "embedding_status": "external" if defer_embeddings else ("ready" if vecs else "unavailable")}
    except IngestCancelled:
        # cooperative cancel: not a failure — leave a clear marker and unwind
        index.fail_document(document_id, "ingestion cancelled")
        BUS.publish("ingestion.document_done", {"status": "error", "document_id": document_id,
                    "filename": filename, "error_type": "cancelled"})
        return {"document_id": document_id, "status": "cancelled",
                "error": "cancelled"}
    except (ParseError, ValueError) as exc:
        index.fail_document(document_id, str(exc))
        BUS.publish("ingestion.document_done", {"status": "error", "document_id": document_id,
                    "filename": filename, "error_type": type(exc).__name__})
        return {"document_id": document_id, "status": "failed", "error": str(exc)}
    except Exception as exc:  # never leave a document stuck in "processing"
        log.exception("ingestion crashed for %s", filename)
        index.fail_document(document_id, f"Internal error: {type(exc).__name__}")
        BUS.publish("ingestion.document_done", {"status": "error", "document_id": document_id,
                    "filename": filename, "error_type": type(exc).__name__})
        return {"document_id": document_id, "status": "failed", "error": type(exc).__name__}
    finally:
        if delete_after:
            path.unlink(missing_ok=True)


async def import_legacy_corpus(index: KnowledgeIndex, models, embedding_model: str, paths: list[Path]) -> dict:
    """Import config.json knowledge_paths into a global 'Rama corpus' collection (idempotent by sha256)."""
    files = [p for p in paths if p.is_file()]
    for p in paths:
        if p.is_dir():
            files.extend(sorted(x for x in p.rglob("*") if x.is_file() and not x.name.startswith(".")))
    supported = {e.lower() for e in SUPPORTED_EXTENSIONS}
    files = [p for p in files
             if p.suffix.lower() in supported and not is_boilerplate_filename(p.name)]
    if not files:
        return {"imported": 0}
    col = next((c for c in index.visible_collections(None) if c["name"] == "Rama corpus" and c["scope"] == "global"),
               None) or index.create_collection("Rama corpus", None, "Imported from config.json knowledge_paths")
    imported = 0
    roots = [p for p in paths if p.is_dir()]

    def _doc_name(f: Path) -> str:
        for r in roots:
            try:
                return f.relative_to(r).as_posix()
            except ValueError:
                continue
        return f.name

    for f in files:
        name = _doc_name(f)
        try:
            digest = sha256_file(f)
            doc = index.create_document(col["collection_id"], name, f.suffix.lstrip(".") or "text", digest,
                                        f.stat().st_size, None)
        except ValueError:
            continue  # already imported
        except OSError as exc:
            log.warning("skipping %s: %s", f, exc)
            continue
        res = await ingest_path(index, models, embedding_model, doc["document_id"], col["collection_id"], f, name,
                                delete_after=False)
        imported += res["status"] == "ready"
    return {"imported": imported, "collection_id": col["collection_id"]}


def sync_trusted_feedback(index: KnowledgeIndex, feedback_rows: list[dict]) -> dict:
    """Rebuild the global 'Trusted feedback' collection from master_rating=1 corrections."""
    col = next((c for c in index.visible_collections(None) if c["name"] == "Trusted feedback" and c["scope"] == "global"),
               None) or index.create_collection("Trusted feedback", None, "Admin-verified corrections")
    for d in index.list_documents(col["collection_id"]):
        index.delete_document(d["document_id"])
    if not feedback_rows:
        return {"collection_id": col["collection_id"], "records": 0}
    chunks = []
    for row in feedback_rows:
        raw_alternatives = row.get("alternate_answers")
        try:
            alternatives = json.loads(raw_alternatives) if isinstance(raw_alternatives, str) else raw_alternatives
        except json.JSONDecodeError:
            alternatives = []
        if not isinstance(alternatives, list) or not alternatives:
            alternatives = [{
                "answer": row.get("correct_answer", ""),
                "rating": row.get("corrected_rating") or row.get("rating") or "5",
            }]
        for alternative_index, alternative in enumerate(alternatives):
            if not isinstance(alternative, dict) or not str(alternative.get("answer") or "").strip():
                continue
            answer_rating = alternative.get("rating")
            if answer_rating in (None, ""):
                answer_rating = row.get("rating") or "5"
            chunks.append({
                "question": row.get("question", ""),
                "record_id": row.get("feedback_id") if alternative_index == 0
                else f"{row.get('feedback_id')}:{alternative_index}",
                "source": "trusted_feedback",
                "rating": str(answer_rating),
                "text": f"Q: {row.get('question', '')}\nA: {alternative['answer']}",
            })
    if not chunks:
        return {"collection_id": col["collection_id"], "records": 0}
    doc = index.create_document(col["collection_id"], "trusted_feedback.tsv", "feedback",
                                f"fb-{len(chunks)}-{abs(hash(tuple(c['record_id'] for c in chunks)))}", 0, None)
    index.add_chunks(doc["document_id"], col["collection_id"], chunks, len(chunks))
    return {"collection_id": col["collection_id"], "records": len(chunks)}
