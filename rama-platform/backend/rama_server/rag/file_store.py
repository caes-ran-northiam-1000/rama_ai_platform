"""File-backed knowledge vectors and their explicit manual generation path."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from collections.abc import Awaitable, Callable

import numpy as np

from ..aib.telemetry import BUS

log = logging.getLogger(__name__)


class VectorStoreError(ValueError):
    """The selected file-backed vector store is not safe to search."""


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise VectorStoreError(f"Could not read {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise VectorStoreError(f"{path.name} must contain a JSON object.")
    return value


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_jsonl(path: Path, *, keep_text: bool) -> tuple[dict[str, dict], dict[str, int]]:
    rows: dict[str, dict] = {}
    offsets: dict[str, int] = {}
    try:
        with path.open("rb") as stream:
            while True:
                offset = stream.tell()
                line = stream.readline()
                if not line:
                    break
                if not line.strip():
                    continue
                row = json.loads(line)
                key = str(row.get("chunk_id") or row.get("record_id") or "")
                if not key or key in rows:
                    raise VectorStoreError(f"Missing or duplicate identifier in {path.name}.")
                if not keep_text:
                    row.pop("text", None)
                rows[key] = row
                offsets[key] = offset
    except (OSError, json.JSONDecodeError) as exc:
        raise VectorStoreError(f"Could not read {path.name}: {exc}") from exc
    return rows, offsets


class FileVectorStore:
    """Reads active vectors from NPY and chunk text from JSONL, never SQLite."""

    def __init__(self, data_root: str | Path):
        self.data_root = Path(data_root)
        self.vector_root = self.data_root / "vector_store"
        self.knowledge_root = self.data_root / "knowledge_store"
        self.active_path = self.vector_root / "active.json"
        self._loaded_key: tuple | None = None
        self._loaded: tuple | None = None
        self._load_lock = threading.Lock()
        self._catalog_lock = threading.Lock()
        self._collection_ids_key: tuple | None = None
        self._collection_ids_cache: list[str] = []
        self._catalog_key: tuple | None = None
        self._catalog_cache: list[dict] = []
        self._documents_key: tuple | None = None
        self._documents_cache: dict[str, dict] = {}
        self._document_records_cache: dict[str, list[tuple[int, int]]] = {}

    def is_active(self) -> bool:
        return self.active_path.exists()

    def collection_ids(self) -> list[str]:
        """Return collections represented by the canonical JSONL store."""
        path = self.knowledge_root / "records.jsonl"
        if not path.is_file():
            return []
        stat = path.stat()
        key = (stat.st_mtime_ns, stat.st_size)
        if key == self._collection_ids_key:
            return list(self._collection_ids_cache)
        with self._catalog_lock:
            stat = path.stat()
            key = (stat.st_mtime_ns, stat.st_size)
            if key == self._collection_ids_key:
                return list(self._collection_ids_cache)
            return self._read_collection_ids(path, key)

    def _read_collection_ids(self, path: Path, key: tuple) -> list[str]:
        ids: set[str] = set()
        try:
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        value = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    collection = str(value.get("collection") or "").strip()
                    if collection:
                        ids.add(collection)
        except OSError:
            return []
        result = sorted(ids)
        self._collection_ids_key, self._collection_ids_cache = key, result
        return list(result)

    def collection_catalog(self) -> list[dict]:
        """Canonical collection catalog derived from records.jsonl."""
        with self._catalog_lock:
            paths = [self.knowledge_root / name
                     for name in ("records.jsonl", "lineage.jsonl", "chunks.jsonl")]
            key = tuple((p.stat().st_mtime_ns, p.stat().st_size) if p.is_file() else None
                        for p in paths)
            if key == self._catalog_key:
                return [dict(row) for row in self._catalog_cache]
            result = self._build_collection_catalog(paths[0])
            self._catalog_key, self._catalog_cache = key, result
            return [dict(row) for row in result]

    def list_documents(self, collection_ids: list[str]) -> list[dict]:
        """List file-backed source documents represented by canonical records.

        The JSONL knowledge store is authoritative for the shared collections,
        while ``documents`` in KnowledgeIndex is the lifecycle table for
        uploaded personal documents. Keep the two views separate and combine
        them at the API boundary instead of fabricating SQLite rows.
        """
        allowed = {str(value) for value in collection_ids if value}
        if not allowed:
            return []
        docs, _ = self._load_document_index()
        return [dict(row) for row in docs.values()
                if row["collection_id"] in allowed]

    def get_document(self, document_id: str, collection_ids: list[str]) -> dict | None:
        docs, _ = self._load_document_index()
        row = docs.get(str(document_id))
        if not row or row["collection_id"] not in {str(value) for value in collection_ids}:
            return None
        return dict(row)

    def document_preview(self, document_id: str, collection_ids: list[str],
                         max_chars: int, offset_chars: int = 0) -> dict | None:
        """Read a bounded excerpt from the canonical records for one document."""
        docs, record_offsets = self._load_document_index()
        doc = docs.get(str(document_id))
        if not doc or doc["collection_id"] not in {str(value) for value in collection_ids}:
            return None

        record_rows = sorted(record_offsets.get(document_id, ()))
        start, end = max(0, offset_chars), max(0, offset_chars) + max(1, max_chars)
        position = 0
        parts: list[str] = []
        path = self.knowledge_root / "records.jsonl"
        with path.open("rb") as stream:
            for byte_offset, _ in record_rows:
                stream.seek(byte_offset)
                row = json.loads(stream.readline())
                value = str(row.get("text") or "")
                if not value:
                    continue
                segment = ("\n\n" if position else "") + value
                segment_end = position + len(segment)
                if segment_end > start and position < end:
                    part_start = max(start - position, 0)
                    part_end = min(end - position, len(segment))
                    if part_start < part_end:
                        parts.append(segment[part_start:part_end])
                position = segment_end
                if position >= end:
                    break
        text = "".join(parts)
        next_offset = start + len(text)
        total_chars = int(doc.get("chars") or 0)
        return {
            "document_id": document_id, "name": doc["name"], "kind": doc["kind"],
            "status": "ready", "source": "canonical_records", "text": text,
            "chars": total_chars, "total_output_chars": total_chars,
            "offset_chars": start, "next_offset_chars": next_offset,
            "truncated": next_offset < total_chars, "pages": None,
            "chunks": doc["chunks"], "elements": [],
        }

    def _load_document_index(self) -> tuple[dict[str, dict], dict[str, list[tuple[int, int]]]]:
        paths = [self.knowledge_root / name
                 for name in ("records.jsonl", "lineage.jsonl", "chunks.jsonl")]
        key = tuple((p.stat().st_mtime_ns, p.stat().st_size) if p.is_file() else None
                    for p in paths)
        if key == self._documents_key:
            return self._documents_cache, self._document_records_cache

        if not all(path.is_file() for path in paths):
            return {}, {}

        lineage_by_record: dict[str, dict] = {}
        with paths[1].open("rb") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                record_id = str(row.get("record_id") or "")
                document_id = str(row.get("document_id") or "")
                if record_id and document_id and row.get("status") == "ready":
                    lineage_by_record[record_id] = row

        docs: dict[str, dict] = {}
        record_offsets: dict[str, list[tuple[int, int]]] = {}
        record_documents: dict[str, str] = {}
        with paths[0].open("rb") as stream:
            while True:
                offset = stream.tell()
                line = stream.readline()
                if not line:
                    break
                if not line.strip():
                    continue
                row = json.loads(line)
                record_id = str(row.get("record_id") or "")
                lineage = lineage_by_record.get(record_id)
                collection_id = str(row.get("collection") or "")
                if not lineage or not collection_id:
                    continue
                document_id = str(lineage["document_id"])
                name = str(lineage.get("source_uri") or row.get("title") or "Document")
                doc = docs.get(document_id)
                if doc is None:
                    doc = {
                        "document_id": document_id, "collection_id": collection_id,
                        "name": name[:255], "kind": str(row.get("kind") or "document"),
                        "status": "ready", "created_at": row.get("created_at"),
                        "bytes": 0, "chars": 0, "chunks": 0,
                        "source": "canonical",
                    }
                    docs[document_id] = doc
                # A canonical document ID belongs to one collection. Ignore
                # malformed cross-collection lineage rather than expose it.
                if doc["collection_id"] != collection_id:
                    continue
                text = str(row.get("text") or "")
                doc["bytes"] += len(text.encode("utf-8"))
                doc["chars"] += len(text) + (2 if doc["chars"] else 0)
                record_offsets.setdefault(document_id, []).append((offset, len(line)))
                record_documents[record_id] = document_id

        with paths[2].open("rb") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                document_id = record_documents.get(str(row.get("record_id") or ""))
                if document_id:
                    docs[document_id]["chunks"] += 1

        self._documents_key = key
        self._documents_cache = docs
        self._document_records_cache = record_offsets
        return docs, record_offsets

    def _build_collection_catalog(self, path: Path) -> list[dict]:
        path = self.knowledge_root / "records.jsonl"
        counts: dict[str, int] = {}
        names: dict[str, dict[str, int]] = {}
        record_collections: dict[str, str] = {}
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                cid = str(row.get("collection") or "").strip()
                if cid:
                    counts[cid] = counts.get(cid, 0) + 1
                    record_collections[str(row.get("record_id") or "")] = cid
        lineage_path = self.knowledge_root / "lineage.jsonl"
        if lineage_path.is_file():
            with lineage_path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    cid = record_collections.get(str(row.get("record_id") or ""))
                    source = str(row.get("source_uri") or "").strip()
                    if cid and source:
                        names.setdefault(cid, {})[source] = names.setdefault(cid, {}).get(source, 0) + 1

        aliases = {
            "3b1087852f554db385860767ef464120": ("Rama Knowledge Library",
                "Indexed Rama Q&A and reference knowledge."),
            "14f18770c3d64b1f8fc97f8eda8e0a66": ("Feedback Corpus",
                "Feedback records used to inform Rama responses and quality review."),
            "e2b8ec8619f740959c298506dfab82aa": ("Trusted Feedback",
                "Curated feedback records approved for trusted retrieval."),
        }
        chunk_counts: dict[str, int] = {}
        chunk_path = self.knowledge_root / "chunks.jsonl"
        if chunk_path.is_file():
            with chunk_path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    cid = record_collections.get(str(row.get("record_id") or ""))
                    if cid:
                        chunk_counts[cid] = chunk_counts.get(cid, 0) + 1
        result = []
        for cid, count in sorted(counts.items()):
            alias, description = aliases.get(
                cid, (cid[:8] + "…", "Knowledge records in the local library."))
            top_sources = sorted(names.get(cid, {}).items(), key=lambda item: (-item[1], item[0]))[:5]
            if top_sources and cid not in aliases:
                description = "Includes " + ", ".join(Path(name).name for name, _ in top_sources)
            result.append({"collection_id": cid, "owner_id": None, "name": alias,
                           "description": description, "documents": len(names.get(cid, {})) or count,
                           "chunks": chunk_counts.get(cid, 0), "scope": "global"})
        return result

    def active_model(self) -> str | None:
        if not self.active_path.exists():
            return None
        return str(_read_json(self.active_path).get("model") or "") or None

    def _load(self, selected_model: str | None = None) -> tuple[str, int, np.ndarray, list[str], dict, dict, dict, dict]:
        # Concurrent first searches/readiness probes must not each parse and
        # checksum the entire canonical corpus.
        with self._load_lock:
            return self._load_locked(selected_model)

    def _load_locked(self, selected_model: str | None = None) -> tuple[str, int, np.ndarray, list[str], dict, dict, dict, dict]:
        model = selected_model
        if model is None:
            active = _read_json(self.active_path)
            model = str(active.get("model") or "")
        if not model or Path(model).name != model or model in {".", ".."}:
            raise VectorStoreError("Active vector-store model is invalid.")
        folder = self.vector_root / model
        manifest_path = folder / "manifest.json"
        manifest = _read_json(manifest_path)
        if manifest.get("status") != "complete":
            raise VectorStoreError(f"Vector store {model!r} is not complete.")
        if str(manifest.get("model") or model) != model:
            raise VectorStoreError("Active model does not match the vector-store manifest.")
        dimensions = int(manifest.get("dimensions") or 0)
        count = int(manifest.get("count") or 0)
        if dimensions < 1 or count < 1:
            raise VectorStoreError("Vector-store manifest has invalid dimensions or count.")
        vectors_path, ids_path = folder / "vectors.npy", folder / "ids.json"
        for path in (vectors_path, ids_path):
            if not path.is_file():
                raise VectorStoreError(f"Vector store is missing {path.name}.")
        chunks_path = self.knowledge_root / "chunks.jsonl"
        records_path = self.knowledge_root / "records.jsonl"
        lineage_path = self.knowledge_root / "lineage.jsonl"
        for path in (chunks_path, records_path, lineage_path):
            if not path.is_file():
                raise VectorStoreError(f"Knowledge store is missing {path.name}.")
        watched = (manifest_path, vectors_path, ids_path, chunks_path, records_path, lineage_path)
        key = (model, dimensions, count,
               *((path.stat().st_mtime_ns, path.stat().st_size) for path in watched))
        if key == self._loaded_key and self._loaded is not None:
            return self._loaded
        for filename, path in (("vectors.npy", vectors_path), ("ids.json", ids_path)):
            expected = (manifest.get("sha256") or {}).get(filename)
            if expected and _hash_file(path) != expected:
                raise VectorStoreError(f"Vector-store checksum mismatch for {filename}.")
        ids = json.loads(ids_path.read_text(encoding="utf-8"))
        if not isinstance(ids, list) or len(ids) != count or len(set(ids)) != count:
            raise VectorStoreError("Vector-store IDs do not match the manifest count.")
        try:
            vectors = np.load(vectors_path, mmap_mode="r", allow_pickle=False)
        except (OSError, ValueError) as exc:
            raise VectorStoreError(f"Could not load vectors.npy: {exc}") from exc
        if vectors.dtype != np.float32 or vectors.shape != (count, dimensions):
            raise VectorStoreError("Vector array shape or dtype does not match the manifest.")
        chunks, offsets = _read_jsonl(chunks_path, keep_text=False)
        records, _ = _read_jsonl(records_path, keep_text=False)
        lineages, _ = _read_jsonl(lineage_path, keep_text=False)
        if set(records) != set(lineages):
            raise VectorStoreError("Record and lineage IDs do not match.")
        if any(str(row.get("record_id") or "") not in records for row in chunks.values()):
            raise VectorStoreError("Knowledge chunk references a missing record.")
        if any(row.get("status") != "ready" for row in lineages.values()):
            raise VectorStoreError("Knowledge lineage contains records that are not ready.")
        if any(chunk_id not in chunks for chunk_id in ids):
            raise VectorStoreError("Vector store references chunks absent from knowledge_store.")
        if set(ids) != set(chunks):
            raise VectorStoreError("Vector IDs and knowledge chunk IDs do not match.")
        loaded = (model, dimensions, vectors, ids, chunks, offsets, records, lineages)
        self._loaded_key, self._loaded = key, loaded
        return loaded

    def _text_for(self, chunk_id: str, offset: int) -> dict:
        path = self.knowledge_root / "chunks.jsonl"
        try:
            with path.open("rb") as stream:
                stream.seek(offset)
                row = json.loads(stream.readline())
        except (OSError, json.JSONDecodeError) as exc:
            raise VectorStoreError(f"Could not load chunk {chunk_id}: {exc}") from exc
        if row.get("chunk_id") != chunk_id:
            raise VectorStoreError(f"Chunk offset index is stale for {chunk_id}.")
        return row

    @staticmethod
    def _matches_filters(chunk: dict, record: dict, lineage: dict, filters: dict | None) -> bool:
        filters = filters or {}
        if filters.get("document_id") and lineage.get("document_id") != filters["document_id"]:
            return False
        if filters.get("page") is not None:
            match = re.search(r"(?:^|/)page:(\d+)(?:/|$)", str(chunk.get("locator") or ""))
            page = int(match.group(1)) if match else chunk.get("page")
            try:
                if int(page) != int(filters["page"]):
                    return False
            except (TypeError, ValueError):
                return False
        if filters.get("quote") and str(filters["quote"]) not in str(chunk.get("text") or ""):
            return False
        if filters.get("kind") and record.get("kind") != filters["kind"]:
            return False
        if filters.get("language") and lineage.get("language") != filters["language"]:
            return False
        if filters.get("source_system") and lineage.get("source_system") != filters["source_system"]:
            return False
        if filters.get("source_uri") and filters["source_uri"] not in str(lineage.get("source_uri") or ""):
            return False
        if filters.get("created_after") and str(record.get("created_at") or "") < str(filters["created_after"]):
            return False
        if filters.get("created_before") and str(record.get("created_at") or "") > str(filters["created_before"]):
            return False
        tags = record.get("tags") or ""
        try:
            tag_values = set(json.loads(tags)) if isinstance(tags, str) else set(tags)
        except (TypeError, json.JSONDecodeError):
            tag_values = set()
        return not filters.get("tags") or bool(tag_values.intersection(filters["tags"]))

    def search(self, queries: list[str], query_vecs: list[list[float]] | None,
               model: str | None, collection_ids: list[str], limit: int,
               filters: dict | None = None) -> tuple[list[dict], dict]:
        started = time.perf_counter()
        active_model, dimensions, matrix, ids, chunks, offsets, records, lineages = self._load()
        if not query_vecs:
            BUS.publish("vectorstore.embedding_mismatch", {
                "status": "warning", "reason": "query_embedding_unavailable",
                "expected_model": active_model, "expected_dimensions": dimensions})
            return [], {"backend": "vector_store", "model": active_model,
                        "embedding_mismatch_count": 1}
        if model and model != active_model:
            BUS.publish("vectorstore.embedding_mismatch", {
                "status": "warning", "reason": "active_model_mismatch",
                "expected_model": active_model, "query_model": model,
                "expected_dimensions": dimensions})
            return [], {"backend": "vector_store", "model": active_model,
                        "embedding_mismatch_count": 1}
        if not collection_ids:
            return [], {"backend": "vector_store", "model": active_model,
                        "embedding_mismatch_count": 0}
        allowed = set(collection_ids)
        eligible = []
        for position, chunk_id in enumerate(ids):
            chunk = chunks[chunk_id]
            record = records.get(str(chunk.get("record_id") or ""), {})
            lineage = lineages.get(str(chunk.get("record_id") or ""), {})
            if (record.get("collection") not in allowed or lineage.get("status") != "ready"
                    or not self._matches_filters(chunk, record, lineage, filters)):
                continue
            eligible.append(position)
        if not eligible:
            return [], {"backend": "vector_store", "model": active_model,
                        "embedding_mismatch_count": 0}
        scores = np.zeros(len(eligible), dtype=np.float32)
        valid_queries = 0
        for vector in query_vecs:
            query = np.asarray(vector, dtype=np.float32)
            if query.shape != (dimensions,):
                BUS.publish("vectorstore.embedding_mismatch", {
                    "status": "warning", "reason": "query_dimension_mismatch",
                    "expected_model": active_model, "expected_dimensions": dimensions,
                    "actual_dimensions": int(query.size)})
                return [], {"backend": "vector_store", "model": active_model,
                            "embedding_mismatch_count": 1}
            query /= np.linalg.norm(query) + 1e-9
            scores += np.asarray(matrix[eligible] @ query, dtype=np.float32)
            valid_queries += 1
        if valid_queries:
            scores /= valid_queries
        top_positions = np.argsort(-scores)[:limit]
        results = []
        for ranked_position in top_positions:
            position = eligible[int(ranked_position)]
            chunk_id = ids[position]
            chunk = self._text_for(chunk_id, offsets[chunk_id])
            record = records[str(chunk.get("record_id") or "")]
            lineage = lineages[str(chunk.get("record_id") or "")]
            extensions = record.get("extensions") or "{}"
            try:
                metadata = json.loads(extensions) if isinstance(extensions, str) else extensions
            except json.JSONDecodeError:
                metadata = {}
            parser = metadata.get("rms_ingest", {}).get("parser", {})
            document_id = lineage.get("document_id")
            page_match = re.search(r"(?:^|/)page:(\d+)(?:/|$)", str(chunk.get("locator") or ""))
            page = int(page_match.group(1)) if page_match else parser.get("page")
            results.append({
                "record_id": record["record_id"], "chunk_id": chunk_id,
                "ragplus_chunk_id": chunk_id, "cite_id": f"{document_id}:{chunk.get('ordinal', 0)}",
                "locator": chunk.get("locator"), "document_id": document_id,
                "collection_id": record.get("collection"),
                "document_name": lineage.get("source_uri") or record.get("title"),
                "title": record.get("title"), "kind": record.get("kind"),
                "page": page, "heading": parser.get("heading"),
                "text": chunk.get("text", ""),
                "display_text": chunk.get("text", ""),
                "question": chunk.get("question") or parser.get("question") or "",
                "record_index": parser.get("record_index"),
                "record_fields": parser.get("record_fields"),
                "record_kind": parser.get("record_kind"),
                "document_meta": metadata.get("document"),
                "source_type": "knowledge",
                "vector_score": float(scores[int(ranked_position)]),
            })
        BUS.publish("vectorstore.query_done", {
            "status": "ok", "row_count": len(results), "model": active_model,
            "distance_metric": "cosine",
            "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
        return results, {"backend": "vector_store", "model": active_model,
                         "embedding_mismatch_count": 0}

    def activate(self, model: str) -> dict:
        if not model or Path(model).name != model or model in {".", ".."}:
            raise VectorStoreError("Model name must be a single folder name.")
        target = self.vector_root / model
        manifest = _read_json(target / "manifest.json")
        if manifest.get("status") != "complete":
            raise VectorStoreError(f"Vector store {model!r} is not complete.")
        self._loaded_key = self._loaded = None
        self._load(model)
        self.vector_root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"model": model, "activated_at": time.time()},
                             separators=(",", ":")) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".active.", dir=self.vector_root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_name, self.active_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return {"active_model": model, "status": "complete"}


async def generate_vector_store(
    knowledge_dir: str | Path,
    vector_root: str | Path,
    model: str,
    dimensions: int,
    embed_batch: Callable[[list[str]], Awaitable[list[list[float]] | None]],
    *,
    dry_run: bool = False,
    batch_size: int = 32,
    rebuild_changed_only: bool = False,
) -> dict:
    """Generate vectors only when called explicitly by the CLI or owner UI."""
    if not model or Path(model).name != model or model in {".", ".."}:
        raise VectorStoreError("Model name must be a single folder name.")
    if dimensions < 1:
        raise VectorStoreError("Dimensions must be positive.")
    if batch_size < 1:
        raise VectorStoreError("Batch size must be positive.")
    source = Path(knowledge_dir)
    chunks_path = source / "chunks.jsonl"
    if not chunks_path.is_file():
        raise VectorStoreError("Knowledge store is missing chunks.jsonl.")
    chunk_hashes: dict[str, str] = {}
    with chunks_path.open("rb") as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            chunk_id = str(row.get("chunk_id") or "")
            if not chunk_id or chunk_id in chunk_hashes:
                raise VectorStoreError(
                    f"Missing or duplicate chunk identifier: {chunk_id or '<empty>'}.")
            chunk_hashes[chunk_id] = hashlib.sha256(line.strip()).hexdigest()
    total = len(chunk_hashes)
    if not total:
        raise VectorStoreError("Knowledge store has no chunks.")
    target_root = Path(vector_root)
    target = target_root / model
    if target.exists() and not rebuild_changed_only and not dry_run:
        raise VectorStoreError(f"Refusing to overwrite existing vector-store path: {target}")
    retained: dict[str, np.ndarray] = {}
    if target.exists() and rebuild_changed_only:
        old_manifest = _read_json(target / "manifest.json")
        if old_manifest.get("status") != "complete":
            raise VectorStoreError("Changed-only rebuild requires a complete existing store.")
        if int(old_manifest.get("dimensions") or 0) != dimensions:
            raise VectorStoreError("Changed-only rebuild requires matching vector dimensions.")
        old_ids = json.loads((target / "ids.json").read_text(encoding="utf-8"))
        old_vectors = np.load(target / "vectors.npy", mmap_mode="r", allow_pickle=False)
        if (not isinstance(old_ids, list)
                or not all(isinstance(chunk_id, str) for chunk_id in old_ids)
                or int(old_manifest.get("count") or 0) != len(old_ids)
                or old_vectors.dtype != np.float32
                or old_vectors.shape != (len(old_ids), dimensions)
                or len(set(old_ids)) != len(old_ids)):
            raise VectorStoreError("Existing vector-store files are invalid for incremental rebuild.")
        old_hashes = old_manifest.get("chunk_hashes")
        if not isinstance(old_hashes, dict):
            old_hashes = {}
        for position, chunk_id in enumerate(old_ids):
            if (chunk_id in chunk_hashes
                    and old_hashes.get(chunk_id) == chunk_hashes[chunk_id]):
                retained[chunk_id] = np.asarray(old_vectors[position], dtype=np.float32).copy()
    changed_ids = set(chunk_hashes) - set(retained)
    if dry_run:
        print(f"DRY RUN: would generate {len(changed_ids)} changed vectors "
              f"and reuse {len(retained)} for {model} ({dimensions} dimensions)")
        return {"model": model, "count": total, "changed": len(changed_ids),
                "reused": len(retained), "status": "dry-run"}
    target_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{model}.building-", dir=target_root))
    manifest_path = staging / "manifest.json"
    manifest_path.write_text(json.dumps({
        "model": model, "dimensions": dimensions, "count": len(retained),
        "status": "generating"
    }, indent=2) + "\n", encoding="utf-8")
    vectors_by_id = dict(retained)
    pending_ids: set[str] = set()
    print(json.dumps({"event": "progress", "done": len(retained), "total": total}),
          flush=True)

    async def process(batch: list[dict]) -> None:
        texts = [((str(row.get("question") or "") + "\n") if row.get("question") else "")
                 + str(row.get("text") or "") for row in batch]
        embedded = await embed_batch(texts)
        if embedded is None or len(embedded) != len(batch):
            raise VectorStoreError(
                f"Embedding failed for chunk batch starting at {len(vectors_by_id)}.")
        for row, vector in zip(batch, embedded, strict=True):
            values = np.asarray(vector, dtype=np.float32)
            chunk_id = str(row.get("chunk_id") or "")
            if not chunk_id or chunk_id not in pending_ids:
                raise VectorStoreError(
                    f"Unexpected chunk identifier: {chunk_id or '<empty>'}.")
            if values.shape != (dimensions,) or not np.isfinite(values).all():
                raise VectorStoreError(f"Invalid vector for chunk {chunk_id}.")
            pending_ids.remove(chunk_id)
            vectors_by_id[chunk_id] = values
            print(f"generated vector {chunk_id}", flush=True)

    try:
        batch = []
        with chunks_path.open("r", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                chunk_id = str(row.get("chunk_id") or "")
                if chunk_id not in changed_ids:
                    continue
                batch.append(row)
                pending_ids.add(chunk_id)
                if len(batch) == batch_size:
                    await process(batch)
                    batch = []
        if batch:
            await process(batch)
    except BaseException:
        manifest_path.write_text(json.dumps({
            "model": model, "dimensions": dimensions, "count": len(vectors_by_id),
            "status": "incomplete"
        }, indent=2) + "\n", encoding="utf-8")
        log.exception("manual vector generation failed for model %s", model)
        raise
    ids = list(chunk_hashes)
    if pending_ids or set(vectors_by_id) != set(ids):
        raise VectorStoreError(f"Generated {len(vectors_by_id)} vectors for {total} chunks.")
    matrix = np.vstack([vectors_by_id[chunk_id] for chunk_id in ids]).astype(
        np.float32, copy=False)
    vectors_path, ids_path = staging / "vectors.npy", staging / "ids.json"
    np.save(vectors_path, matrix, allow_pickle=False)
    ids_path.write_text(json.dumps(ids, separators=(",", ":")) + "\n", encoding="utf-8")
    saved = np.load(vectors_path, mmap_mode="r", allow_pickle=False)
    if (saved.dtype != np.float32 or saved.shape != (total, dimensions)
            or saved.nbytes != matrix.nbytes
            or vectors_path.stat().st_size <= saved.nbytes):
        raise VectorStoreError("Written vectors.npy does not match the generated matrix.")
    if len(json.loads(ids_path.read_text(encoding="utf-8"))) != total:
        raise VectorStoreError("Written IDs do not match the generated vector count.")
    manifest = {
        "model": model, "dimensions": dimensions, "count": len(ids),
        "status": "complete", "vectors_bytes": vectors_path.stat().st_size,
        "vector_data_bytes": int(matrix.nbytes), "chunk_hashes": chunk_hashes,
        "sha256": {
            "vectors.npy": _hash_file(vectors_path), "ids.json": _hash_file(ids_path)},
    }
    manifest_path = staging / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    backup = target_root / f".{model}.backup-{time.time_ns()}"
    if target.exists():
        target.replace(backup)
    try:
        os.replace(staging, target)
    except BaseException:
        if backup.exists() and not target.exists():
            backup.replace(target)
        raise
    if backup.exists():
        shutil.rmtree(backup)
    return {**manifest, "changed": len(changed_ids), "reused": len(retained)}
