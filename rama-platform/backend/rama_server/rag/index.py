"""Knowledge collections, chunk storage, and hybrid (BM25 + vector) search.

Collections are either global (``owner_id IS NULL``; admin-managed, visible to
every verified member) or personal (visible only to their owner). Every query
is filtered to the caller's visible collection IDs inside SQL, so one user's
documents can never leak into another user's retrieval.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from collections.abc import Iterator, Sequence

from .embeddings import EmbeddingStore
from .file_store import FileVectorStore
from .ragplus import RAGPLUS_CHUNKING, ensure_schema as ensure_ragplus_schema, migrate_legacy as migrate_ragplus_legacy, upsert_record as upsert_ragplus_record

import numpy as np

from ..legacy.retrieval import reciprocal_rank_fusion
from ..aib.telemetry import BUS

logger = logging.getLogger(__name__)
_TOKENIZER_FALLBACK_LOCK = threading.Lock()
_TOKENIZER_FALLBACK_WARNED = False

# Legacy character-based constants (deprecated, kept for backward compatibility)
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200
_TOKEN = re.compile(r"\w+", re.UNICODE)

# New token-based chunking parameters
DEFAULT_CHUNK_TOKENS = RAGPLUS_CHUNKING["target_tokens"]
MAX_CHUNK_TOKENS = RAGPLUS_CHUNKING["max_tokens"]
DEFAULT_OVERLAP_TOKENS = RAGPLUS_CHUNKING["overlap_tokens"]
MAX_DOC_WORDS_FOR_LLM = 30000
@lru_cache(maxsize=1)
def _get_tokenizer():
    """Use a local tokenizer when present.

    The active embedding model is a GGUF model with its own 32k context and
    does not ship a Transformers tokenizer. Falling back to BGE here caused
    misleading 512-token warnings and unnecessary network access, so the
    caller uses a conservative word estimate instead.
    """
    try:
        from transformers import AutoTokenizer
        project_model = Path(__file__).resolve().parents[4] / "default_embedding_model"
        if (project_model / "tokenizer.json").is_file():
            return AutoTokenizer.from_pretrained(str(project_model), local_files_only=True)
        return None
    except ImportError:
        # Fallback: simple word-based estimation if transformers not available
        return None


def count_tokens(text: str) -> int:
    """Count tokens using the active local tokenizer when available."""
    tokenizer = _get_tokenizer()
    if tokenizer is None:
        # Fallback: conservative estimate of 1.4 tokens per word
        global _TOKENIZER_FALLBACK_WARNED
        if not _TOKENIZER_FALLBACK_WARNED:
            with _TOKENIZER_FALLBACK_LOCK:
                if not _TOKENIZER_FALLBACK_WARNED:
                    logger.warning("Transformers tokenizer unavailable; using conservative 1.4 tokens/word estimate")
                    _TOKENIZER_FALLBACK_WARNED = True
        return int(len(text.split()) * 1.4)
    return len(tokenizer.encode(text, add_special_tokens=False,
                                truncation=False))


def _split_by_sentences(text: str) -> list[str]:
    """Split text into sentences using common delimiters."""
    # Split on sentence boundaries: . ! ? followed by space or end
    sentences = re.split(r'(?<=[.!?])\s+', text)
    return [s.strip() for s in sentences if s.strip()]


def _hard_split_text(text: str, max_tokens: int, overlap_tokens: int, base_meta: dict,
                     chunk_index: int = 0) -> list[dict]:
    """Word-boundary fallback for a single oversized sentence/paragraph."""
    words = text.split()
    chunks: list[dict] = []
    start = 0
    while start < len(words):
        end = start + 1
        while end <= len(words) and count_tokens(" ".join(words[start:end])) <= max_tokens:
            end += 1
        if end > start + 1:
            end -= 1
        piece = " ".join(words[start:end])
        chunks.append({**base_meta, "text": piece, "token_count": count_tokens(piece),
                       "chunk_index": chunk_index + len(chunks)})
        if end >= len(words):
            break
        overlap_start = end
        while overlap_start > start and count_tokens(" ".join(words[overlap_start - 1:end])) <= overlap_tokens:
            overlap_start -= 1
        start = max(start + 1, overlap_start)
    return chunks


def _recursive_chunk_text(text: str, max_tokens: int, overlap_tokens: int,
                          base_meta: dict, chunk_index: int = 0) -> list[dict]:
    """Recursively chunk text respecting token limits with overlap.

    Priority: headings -> paragraphs -> sentences
    """
    token_count = count_tokens(text)
    if token_count <= max_tokens:
        return [{**base_meta, "text": text, "token_count": token_count,
                 "chunk_index": chunk_index}]

    chunks = []

    # Try splitting by headings first (if present)
    heading_pattern = re.compile(r'^(#{1,6}\s+.+)$', re.MULTILINE)
    heading_splits = list(heading_pattern.finditer(text))

    if len(heading_splits) > 1:
        # Split by headings
        sections = []
        prev_end = 0
        for match in heading_splits[1:]:  # Skip first match (start of doc)
            section_text = text[prev_end:match.start()].strip()
            if section_text:
                sections.append(section_text)
            prev_end = match.start()
        sections.append(text[prev_end:].strip())

        # Recursively chunk each section
        for section in sections:
            if not section.strip():
                continue
            section_chunks = _recursive_chunk_text(
                section, max_tokens, overlap_tokens, base_meta, chunk_index
            )
            chunks.extend(section_chunks)
            chunk_index += len(section_chunks)
        return chunks

    # Try splitting by paragraphs
    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', text) if p.strip()]
    if len(paragraphs) > 1:
        current_chunk = ""
        current_tokens = 0
        chunk_idx = chunk_index

        for para in paragraphs:
            para_tokens = count_tokens(para)
            if current_tokens + para_tokens <= max_tokens:
                current_chunk += ("\n\n" if current_chunk else "") + para
                current_tokens += para_tokens
            else:
                if current_chunk:
                    chunks.append({**base_meta, "text": current_chunk,
                                   "token_count": current_tokens, "chunk_index": chunk_idx})
                    chunk_idx += 1
                # If single paragraph is too large, recurse into it
                if para_tokens > max_tokens:
                    para_chunks = _recursive_chunk_text(
                        para, max_tokens, overlap_tokens, base_meta, chunk_idx
                    )
                    chunks.extend(para_chunks)
                    chunk_idx += len(para_chunks)
                    current_chunk = ""
                    current_tokens = 0
                else:
                    current_chunk = para
                    current_tokens = para_tokens

        if current_chunk:
            chunks.append({**base_meta, "text": current_chunk,
                           "token_count": current_tokens, "chunk_index": chunk_idx})

        # Add overlap (only if not already added by recursive calls)
        if overlap_tokens > 0 and len(chunks) > 1:
            overlapped = []
            for i, chunk in enumerate(chunks):
                if i > 0:
                    # Add overlap from previous chunk (measured in tokens, not words)
                    prev_text = chunks[i-1]["text"]
                    # Get enough text for overlap_tokens worth of tokens
                    overlap_text = prev_text
                    while count_tokens(overlap_text) > overlap_tokens:
                        # Trim from start until we're at or below overlap_tokens
                        words = overlap_text.split()
                        overlap_text = " ".join(words[1:])
                    chunk["text"] = overlap_text + "\n\n" + chunk["text"]
                    chunk["token_count"] = count_tokens(chunk["text"])
                overlapped.append(chunk)
            return overlapped
        return chunks

    # Fallback: split by sentences
    sentences = _split_by_sentences(text)
    if len(sentences) == 1 and count_tokens(sentences[0]) > max_tokens:
        return _hard_split_text(sentences[0], max_tokens, overlap_tokens, base_meta, chunk_index)
    current_chunk = ""
    current_tokens = 0
    chunk_idx = chunk_index

    for sent in sentences:
        sent_tokens = count_tokens(sent)
        if current_tokens + sent_tokens <= max_tokens:
            current_chunk += (" " if current_chunk else "") + sent
            current_tokens += sent_tokens
        else:
            if current_chunk:
                chunks.append({**base_meta, "text": current_chunk,
                               "token_count": current_tokens, "chunk_index": chunk_idx})
                chunk_idx += 1
            current_chunk = sent
            current_tokens = sent_tokens

    if current_chunk:
        chunks.append({**base_meta, "text": current_chunk,
                       "token_count": current_tokens, "chunk_index": chunk_idx})

    # Add overlap for sentence-level chunks
    if overlap_tokens > 0 and len(chunks) > 1:
        overlapped = []
        for i, chunk in enumerate(chunks):
            if i > 0:
                prev_text = chunks[i-1]["text"]
                # Get enough text for overlap_tokens worth of tokens
                overlap_text = prev_text
                while count_tokens(overlap_text) > overlap_tokens:
                    words = overlap_text.split()
                    overlap_text = " ".join(words[1:])
                chunk["text"] = overlap_text + " " + chunk["text"]
                chunk["token_count"] = count_tokens(chunk["text"])
            overlapped.append(chunk)
        return overlapped

    return chunks


def _group_short_records(sections: list[dict], max_tokens: int) -> list[dict]:
    """Group short records together to avoid tiny chunks.

    Records with < 50 tokens are grouped until reaching 300-350 tokens.
    Headers are repeated in each group and labeled as record_group.
    """
    grouped = []
    current_group = []
    current_tokens = 0
    MIN_RECORD_TOKENS = 50
    GROUP_TARGET_MIN = 300
    GROUP_TARGET_MAX = 350

    for section in sections:
        if not section.get("record"):
            # Non-record sections pass through unchanged
            if current_group:
                # Flush current group
                combined_text = "\n\n".join(s["text"] for s in current_group)
                base_meta = current_group[0].copy()
                base_meta.pop("text", None)
                base_meta.pop("record_index", None)
                base_meta["record_ids"] = [s.get("record_id") for s in current_group if s.get("record_id") is not None]
                base_meta["record_indices"] = [s.get("record_index") for s in current_group if s.get("record_index") is not None]
                base_meta["source_records"] = [s.get("source_record") for s in current_group if "source_record" in s]
                # Repeat headers if present
                header = base_meta.get("heading")
                if header:
                    combined_text = f"{header}\n\n{combined_text}"
                grouped.append({**base_meta, "text": combined_text,
                               "record": True, "record_group": True,
                               "token_count": current_tokens})
                current_group = []
                current_tokens = 0
            grouped.append(section)
            continue

        tokens = count_tokens(section.get("text", ""))
        if tokens < MIN_RECORD_TOKENS:
            # Try to group with current batch
            if current_tokens + tokens <= GROUP_TARGET_MAX:
                current_group.append(section)
                current_tokens += tokens
            else:
                # Flush and start new group
                if current_group:
                    combined_text = "\n\n".join(s["text"] for s in current_group)
                    base_meta = current_group[0].copy()
                    base_meta.pop("text", None)
                    base_meta.pop("record_index", None)
                    base_meta["record_ids"] = [s.get("record_id") for s in current_group if s.get("record_id") is not None]
                    base_meta["record_indices"] = [s.get("record_index") for s in current_group if s.get("record_index") is not None]
                    base_meta["source_records"] = [s.get("source_record") for s in current_group if "source_record" in s]
                    header = base_meta.get("heading")
                    if header:
                        combined_text = f"{header}\n\n{combined_text}"
                    grouped.append({**base_meta, "text": combined_text,
                                   "record": True, "record_group": True,
                                   "token_count": current_tokens})
                current_group = [section]
                current_tokens = tokens
        else:
            # Record is large enough to stand alone
            if current_group:
                combined_text = "\n\n".join(s["text"] for s in current_group)
                base_meta = current_group[0].copy()
                base_meta.pop("text", None)
                base_meta.pop("record_index", None)
                base_meta["record_ids"] = [s.get("record_id") for s in current_group if s.get("record_id") is not None]
                base_meta["record_indices"] = [s.get("record_index") for s in current_group if s.get("record_index") is not None]
                base_meta["source_records"] = [s.get("source_record") for s in current_group if "source_record" in s]
                header = base_meta.get("heading")
                if header:
                    combined_text = f"{header}\n\n{combined_text}"
                grouped.append({**base_meta, "text": combined_text,
                               "record": True, "record_group": True,
                               "token_count": current_tokens})
                current_group = []
                current_tokens = 0
            grouped.append({**section, "token_count": tokens})

    # Flush remaining group
    if current_group:
        combined_text = "\n\n".join(s["text"] for s in current_group)
        base_meta = current_group[0].copy()
        base_meta.pop("text", None)
        base_meta.pop("record_index", None)
        base_meta["record_ids"] = [s.get("record_id") for s in current_group if s.get("record_id") is not None]
        base_meta["record_indices"] = [s.get("record_index") for s in current_group if s.get("record_index") is not None]
        base_meta["source_records"] = [s.get("source_record") for s in current_group if "source_record" in s]
        header = base_meta.get("heading")
        if header:
            combined_text = f"{header}\n\n{combined_text}"
        grouped.append({**base_meta, "text": combined_text,
                       "record": True, "record_group": True,
                       "token_count": current_tokens})

    return grouped


def _split_oversized_record(section: dict, max_tokens: int, overlap_tokens: int) -> list[dict]:
    """Split a record that exceeds token limits, preserving metadata.

    This is a fallback for records that are too large to embed as a single unit.
    """
    text = section.get("text", "")
    base_meta = {k: v for k, v in section.items() if k != "text"}

    # For record splits, use minimal or no overlap to avoid over-splitting
    # Records preserve provenance, so overlap is less critical
    adjusted_overlap = 0  # No overlap for record splits

    # Use recursive chunking but mark as record_split strategy
    chunks = _recursive_chunk_text(text, max_tokens, adjusted_overlap, base_meta)

    # Merge tiny trailing chunk into previous chunk if it's too small
    if len(chunks) > 1 and chunks[-1]["token_count"] < 50:
        last_chunk = chunks.pop()
        chunks[-1]["text"] += " " + last_chunk["text"]
        chunks[-1]["token_count"] = count_tokens(chunks[-1]["text"])

    # Add part_index and repeat record keys in each chunk
    for i, chunk in enumerate(chunks):
        chunk["strategy"] = "record_split"
        chunk["record_split"] = True
        chunk["part_index"] = i
        chunk["part_total"] = len(chunks)
        # Repeat record keys in chunk text for context
        record_id = base_meta.get("record_id")
        if record_id:
            chunk["text"] = f"[Record ID: {record_id} (Part {i+1}/{len(chunks)})]\n\n{chunk['text']}"

    return chunks


_SCHEMA = """
CREATE TABLE IF NOT EXISTS collections (
    collection_id TEXT PRIMARY KEY,
    owner_id TEXT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT PRIMARY KEY,
    collection_id TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    sections INTEGER NOT NULL DEFAULT 0,
    chunks INTEGER NOT NULL DEFAULT 0,
    word_count INTEGER NOT NULL DEFAULT 0,
    token_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    error TEXT,
    created_at REAL NOT NULL,
    created_by TEXT,
    meta TEXT
);
CREATE INDEX IF NOT EXISTS documents_collection_idx ON documents(collection_id);
CREATE TABLE IF NOT EXISTS chunks (
    rowid INTEGER PRIMARY KEY AUTOINCREMENT,
    chunk_id TEXT NOT NULL UNIQUE,
    document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
    collection_id TEXT NOT NULL,
    ord INTEGER NOT NULL,
    page INTEGER,
    heading TEXT,
    question TEXT,
    text TEXT NOT NULL,
    meta TEXT,
    embedding BLOB,
    embedding_model TEXT,
    parent_id TEXT,
    strategy TEXT,
    chunk_index INTEGER,
    token_count INTEGER
);
CREATE INDEX IF NOT EXISTS chunks_collection_idx ON chunks(collection_id);
CREATE INDEX IF NOT EXISTS chunks_document_idx ON chunks(document_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    question, heading, text, content='chunks', content_rowid='rowid', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid, question, heading, text) VALUES (new.rowid, new.question, new.heading, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, question, heading, text)
  VALUES ('delete', old.rowid, old.question, old.heading, old.text);
END;
"""


def chunk_sections(sections: Sequence[dict]) -> list[dict]:
    """Token-aware chunking with record handling and recursive text splitting.

    - Records are grouped if short (< 50 tokens) to avoid tiny chunks
    - Oversized records (> MAX_CHUNK_TOKENS) are split with metadata preservation
    - Unstructured text uses recursive splitting (headings -> paragraphs -> sentences)
    - All chunks get metadata: strategy, parent_id, chunk_index, token_count
    """
    chunk_tokens = DEFAULT_CHUNK_TOKENS
    overlap_tokens = DEFAULT_OVERLAP_TOKENS

    # Convert sections to list for multiple passes
    sections_list = list(sections)

    # Keep source records distinct so metadata and per-record lineage survive
    # parsing and can be carried by each derived chunk.

    out: list[dict] = []
    chunk_index = 0

    for section in sections_list:
        text = re.sub(r"[ \t]+", " ", str(section.get("text") or "")).strip()
        if not text:
            continue

        # Build base metadata
        base = {k: section.get(k) for k in ("page", "heading", "question", "record_id", "record_index",
                                             "record_ids", "record_indices", "record_fields", "record_kind", "record_group",
                                             "record_split", "part_index", "part_total", "parent_id", "topic", "tags", "source",
                                             "source_record", "source_metadata")
                if section.get(k) not in (None, "")}
        base["source_text"] = str(section.get("text") or "")
        doc_meta = section.get("document_meta")
        if isinstance(doc_meta, dict) and doc_meta:
            base["document_meta"] = doc_meta
        for key in ("source_record", "source_metadata"):
            if key in section:
                base[key] = section[key]

        token_count = count_tokens(text)

        # Handle records
        if section.get("record"):
            # Check if record is oversized
            if token_count > MAX_CHUNK_TOKENS:
                # Fallback: split oversized record
                split_chunks = _split_oversized_record(
                    {**base, "text": text}, chunk_tokens, overlap_tokens
                )
                for i, chunk in enumerate(split_chunks):
                    chunk["chunk_index"] = chunk_index + i
                    chunk["strategy"] = "record_split"
                out.extend(split_chunks)
                chunk_index += len(split_chunks)
            else:
                # Normal record: one chunk per record
                # Prepend title and heading to text for better embedding context
                title = base.get("document_meta", {}).get("title") if isinstance(base.get("document_meta"), dict) else None
                heading = base.get("heading")
                prefix_parts = []
                if title:
                    prefix_parts.append(f"Title: {title}")
                if heading:
                    prefix_parts.append(f"Section: {heading}")
                if prefix_parts:
                    text = "\n".join(prefix_parts) + "\n\n" + text
                    # Recalculate token count after adding prefix
                    token_count = count_tokens(text)

                chunk = {**base, "text": text, "token_count": token_count,
                         "chunk_index": chunk_index, "strategy": "record"}
                out.append(chunk)
                chunk_index += 1
            continue

        # Handle unstructured text
        if token_count <= chunk_tokens:
            # Small text: single chunk
            # Prepend title and heading to text for better embedding context
            title = base.get("document_meta", {}).get("title") if isinstance(base.get("document_meta"), dict) else None
            heading = base.get("heading")
            prefix_parts = []
            if title:
                prefix_parts.append(f"Title: {title}")
            if heading:
                prefix_parts.append(f"Section: {heading}")
            if prefix_parts:
                text = "\n".join(prefix_parts) + "\n\n" + text
                token_count = count_tokens(text)

            chunk = {**base, "text": text, "token_count": token_count,
                     "chunk_index": chunk_index, "strategy": "single"}
            out.append(chunk)
            chunk_index += 1
        else:
            # Large text: recursive chunking
            # Prepend title to base meta so it's included in all chunks
            title = base.get("document_meta", {}).get("title") if isinstance(base.get("document_meta"), dict) else None
            if title:
                base["_title"] = title
            text_chunks = _recursive_chunk_text(
                text, chunk_tokens, overlap_tokens, base, chunk_index
            )
            # Add title/heading prefix to each chunk
            for chunk in text_chunks:
                chunk["strategy"] = "recursive"
                heading = chunk.get("heading") or base.get("heading")
                prefix_parts = []
                if title:
                    prefix_parts.append(f"Title: {title}")
                if heading:
                    prefix_parts.append(f"Section: {heading}")
                if prefix_parts:
                    chunk["text"] = "\n".join(prefix_parts) + "\n\n" + chunk["text"]
                    chunk["token_count"] = count_tokens(chunk["text"])
                # Clean up internal _title field
                chunk.pop("_title", None)
            out.extend(text_chunks)
            chunk_index += len(text_chunks)

    bounded: list[dict] = []
    for chunk in out:
        if count_tokens(chunk["text"]) <= MAX_CHUNK_TOKENS:
            chunk["token_count"] = count_tokens(chunk["text"])
            bounded.append(chunk)
            continue
        metadata = {key: value for key, value in chunk.items() if key not in {"text", "token_count", "chunk_index"}}
        bounded.extend(_hard_split_text(chunk["text"], MAX_CHUNK_TOKENS, overlap_tokens, metadata, len(bounded)))
    for index, chunk in enumerate(bounded):
        chunk["chunk_index"] = index
    return bounded


def build_embedding_text(chunk: dict) -> str:
    question = str(chunk.get("question") or "").strip()
    text = str(chunk.get("text") or "")
    return f"{question}\n{text}" if question else text


def enforce_embedding_cap(chunks: Sequence[dict], max_tokens: int | None = None) -> list[dict]:
    """Ensure the complete embedding input, including question prefix, fits."""
    limit = min(int(max_tokens or MAX_CHUNK_TOKENS), MAX_CHUNK_TOKENS)
    output: list[dict] = []
    for chunk in chunks:
        prefix = str(chunk.get("question") or "").strip()
        reserve = count_tokens(prefix) + (1 if prefix else 0)
        text_budget = max(1, limit - reserve)
        if count_tokens(build_embedding_text(chunk)) <= limit:
            output.append({**chunk, "token_count": count_tokens(str(chunk.get("text") or ""))})
            continue
        metadata = {key: value for key, value in chunk.items() if key not in {"text", "token_count", "chunk_index"}}
        splits = _hard_split_text(str(chunk.get("text") or ""), text_budget,
                                  min(DEFAULT_OVERLAP_TOKENS, max(0, text_budget // 4)), metadata, len(output))
        for split in splits:
            while count_tokens(build_embedding_text(split)) > limit and len(split["text"].split()) > 1:
                split["text"] = " ".join(split["text"].split()[:-1])
                split["token_count"] = count_tokens(split["text"])
            output.append(split)
    for index, chunk in enumerate(output):
        chunk["chunk_index"] = index
    return output


def _fts_query(text: str) -> str:
    terms = list(dict.fromkeys(t.casefold() for t in _TOKEN.findall(text) if len(t) > 1))[:32]
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)


def _chunk_page(locator: str | None, fallback: object = None) -> int | None:
    match = re.search(r"(?:^|/)page:(\d+)(?:/|$)", locator or "")
    if match:
        return int(match.group(1))
    try:
        return int(fallback) if fallback is not None else None
    except (TypeError, ValueError):
        return None


def _display_text(text: str, record_kind: str | None = None) -> str:
    """Source-facing text: Q/A records show the answer, not the schema wrapper."""
    t = str(text or "")
    if record_kind == "qa" or t.startswith(("Q:", "A:")):
        m = re.search(r"(?ms)^A:\s*(.*)$", t)
        if m:
            return m.group(1).strip()
        if t.startswith("A:"):
            return t[2:].strip()
    return t


class KnowledgeIndex:
    def __init__(self, path: str | Path, embed_dir: str | Path | None = None,
                 data_root: str | Path | None = None):
        self.path = Path(path)
        self.file_vector_store = FileVectorStore(
            Path(data_root) if data_root is not None else self.path.parent)
        self.embeddings = EmbeddingStore(embed_dir) if embed_dir else None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        self._vec_cache: dict[tuple, tuple[np.ndarray, list[str]]] = {}
        self._vec_lock = threading.Lock()
        self._vec_gen = 0  # bumped on every write; guards against storing stale matrices
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(_SCHEMA)
            # WP-15: additive lifecycle column on collections. CREATE TABLE
            # IF NOT EXISTS cannot add columns to existing DBs, so this is a
            # guarded ALTER — idempotent, backwards compatible ('active').
            cols = {r[1] for r in c.execute("PRAGMA table_info(collections)")}
            if "status" not in cols:
                c.execute("ALTER TABLE collections ADD COLUMN status "
                          "TEXT NOT NULL DEFAULT 'active'")
            # WP/P2: additive provenance metadata column on documents
            # (e.g. v5 intake source_id + snapshot version). Same guarded
            # ALTER pattern — idempotent, NULL for pre-existing rows.
            dcols = {r[1] for r in c.execute("PRAGMA table_info(documents)")}
            if "meta" not in dcols:
                c.execute("ALTER TABLE documents ADD COLUMN meta TEXT")
            if "word_count" not in dcols:
                c.execute("ALTER TABLE documents ADD COLUMN word_count INTEGER NOT NULL DEFAULT 0")
            if "token_count" not in dcols:
                c.execute("ALTER TABLE documents ADD COLUMN token_count INTEGER NOT NULL DEFAULT 0")
            # Chunk parent-child relationship and metadata for recursive chunking
            ccols = {r[1] for r in c.execute("PRAGMA table_info(chunks)")}
            if "parent_id" not in ccols:
                c.execute("ALTER TABLE chunks ADD COLUMN parent_id TEXT")
            if "strategy" not in ccols:
                c.execute("ALTER TABLE chunks ADD COLUMN strategy TEXT")
            if "chunk_index" not in ccols:
                c.execute("ALTER TABLE chunks ADD COLUMN chunk_index INTEGER")
            if "token_count" not in ccols:
                c.execute("ALTER TABLE chunks ADD COLUMN token_count INTEGER")
            # collection membership roles (viewer/editor) — canonical ACL
            c.execute("CREATE TABLE IF NOT EXISTS collection_members("
                      "collection_id TEXT NOT NULL, user_id TEXT NOT NULL, "
                      "role TEXT NOT NULL, created_at REAL NOT NULL, "
                      "PRIMARY KEY(collection_id,user_id))")
            ensure_ragplus_schema(c)
            migrate_ragplus_legacy(c)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        try:
            yield conn
            conn.commit()
        finally:
            if conn.total_changes:  # this connection wrote something: drop cached matrices
                with self._vec_lock:
                    self._vec_gen += 1
                    self._vec_cache.clear()
            conn.close()

    # ---- collections --------------------------------------------------------
    def create_collection(self, name: str, owner_id: str | None, description: str = "") -> dict:
        name = (name or "").strip()[:120]
        if not name:
            raise ValueError("Collection name is required.")
        row = {"collection_id": uuid.uuid4().hex, "owner_id": owner_id, "name": name,
               "description": (description or "")[:1000], "created_at": time.time()}
        with self.connect() as c:
            c.execute("INSERT INTO collections(collection_id,owner_id,name,description,created_at,status) "
                      "VALUES (:collection_id,:owner_id,:name,:description,:created_at,'active')", row)
        return {**row, "documents": 0, "chunks": 0, "scope": "personal" if owner_id else "global"}

    def visible_collections(self, user_id: str | None, include_global: bool = True,
                            include_archived: bool = False) -> list[dict]:
        """Collections visible to ``user_id`` (own + global when allowed).

        WP-15 lifecycle: status='deleted' collections are never listed;
        'archived' collections are hidden unless ``include_archived`` (the
        V5 index service uses that for management/restore views).
        """
        with self.connect() as c:
            rows = c.execute(
                "SELECT c.*, (SELECT COUNT(*) FROM documents d WHERE d.collection_id=c.collection_id) documents, "
                "(SELECT COUNT(*) FROM chunks k WHERE k.collection_id=c.collection_id) chunks "
                "FROM collections c WHERE ((c.owner_id = ?) OR (? AND c.owner_id IS NULL) "
                "OR EXISTS(SELECT 1 FROM collection_members m WHERE m.collection_id=c.collection_id "
                "AND m.user_id=?)) "
                "AND COALESCE(c.status, 'active') != 'deleted' "
                "AND (? OR COALESCE(c.status, 'active') != 'archived') "
                "ORDER BY c.created_at",
                (user_id, int(include_global), user_id, int(include_archived))).fetchall()
        result = [{**dict(r), "scope": "personal" if r["owner_id"] else "global"} for r in rows]
        # The canonical file-backed store is authoritative when the legacy
        # SQLite catalog has not been materialized yet (e.g. fresh installs).
        if self.file_vector_store.is_active():
            result = self.file_vector_store.collection_catalog()
        return result

    def member_role(self, collection_id: str, user_id: str | None) -> str | None:
        if not user_id:
            return None
        with self.connect() as c:
            r = c.execute("SELECT role FROM collection_members WHERE collection_id=? AND user_id=?",
                          (collection_id, user_id)).fetchone()
        return r["role"] if r else None

    def get_collection(self, collection_id: str) -> dict | None:
        with self.connect() as c:
            r = c.execute("SELECT * FROM collections WHERE collection_id=?", (collection_id,)).fetchone()
        return dict(r) if r else None

    def delete_collection(self, collection_id: str) -> None:
        if self.embeddings is not None:
            self.embeddings.delete_collection(collection_id)
        with self._write_lock, self.connect() as c:
            c.execute("DELETE FROM chunks WHERE collection_id=?", (collection_id,))
            c.execute("DELETE FROM documents WHERE collection_id=?", (collection_id,))
            c.execute("DELETE FROM ragplus_records WHERE collection=?", (collection_id,))
            c.execute("DELETE FROM collections WHERE collection_id=?", (collection_id,))
        self._vec_cache.clear()

    def set_collection_status(self, collection_id: str, status: str) -> None:
        """WP-15 lifecycle write for collections (active/archived/deleted)."""
        with self.connect() as c:
            c.execute("UPDATE collections SET status=? WHERE collection_id=?",
                      (status, collection_id))

    def get_collection_status(self, collection_id: str) -> str | None:
        with self.connect() as c:
            r = c.execute("SELECT status FROM collections WHERE collection_id=?",
                          (collection_id,)).fetchone()
        return (r["status"] if r and r["status"] is not None else "active") if r else None

    def delete_user_data(self, user_id: str) -> None:
        for col in [c for c in self.visible_collections(user_id, include_global=False)]:
            self.delete_collection(col["collection_id"])

    # ---- documents ----------------------------------------------------------
    def list_documents(self, collection_id: str, limit: int | None = None,
                       offset: int = 0) -> list[dict]:
        with self.connect() as c:
            sql = "SELECT * FROM documents WHERE collection_id=? ORDER BY created_at DESC"
            params: tuple = (collection_id,)
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                params += (max(1, int(limit)), max(0, int(offset)))
            return [dict(r) for r in c.execute(sql, params)]

    def list_documents_for_collections(self, collection_ids: list[str]) -> list[dict]:
        """Flat document list across collections — one query instead of the
        per-collection fan-out library views used to perform."""
        ids = [str(i) for i in collection_ids if i]
        if not ids:
            return []
        marks = ",".join("?" for _ in ids)
        with self.connect() as c:
            return [dict(r) for r in c.execute(
                f"SELECT * FROM documents WHERE collection_id IN ({marks}) "  # noqa: S608 - placeholders only
                "ORDER BY created_at DESC", ids)]

    def get_document(self, document_id: str) -> dict | None:
        with self.connect() as c:
            r = c.execute("SELECT * FROM documents WHERE document_id=?", (document_id,)).fetchone()
        return dict(r) if r else None

    def create_document(self, collection_id: str, name: str, kind: str, data_hash: str, size: int,
                        created_by: str | None, meta: dict | None = None) -> dict:
        with self.connect() as c:
            dup = c.execute("SELECT document_id FROM documents WHERE collection_id=? AND sha256=? AND status='ready'",
                            (collection_id, data_hash)).fetchone()
            if dup:
                raise ValueError("This exact file is already in the collection.")
            row = {"document_id": uuid.uuid4().hex, "collection_id": collection_id, "name": name[:255],
                   "kind": kind, "sha256": data_hash, "bytes": size, "status": "processing",
                   "created_at": time.time(), "created_by": created_by,
                   "meta": json.dumps(meta, sort_keys=True) if meta else None}
            c.execute("INSERT INTO documents(document_id,collection_id,name,kind,sha256,bytes,status,created_at,created_by,meta) "
                      "VALUES (:document_id,:collection_id,:name,:kind,:sha256,:bytes,:status,:created_at,:created_by,:meta)", row)
        return row

    def fail_document(self, document_id: str, error: str) -> None:
        with self.connect() as c:
            c.execute("UPDATE documents SET status='failed', error=? WHERE document_id=?", (error[:500], document_id))
            c.execute("UPDATE ragplus_lineage SET status='failed' WHERE document_id=?", (document_id,))

    def set_document_status(self, document_id: str, status: str,
                            error: str | None = None) -> None:
        """WP-15 lifecycle write for documents (archived/deleted/processing/…).

        ``error=None`` preserves the existing error column; pass a string to
        set/clear it explicitly is NOT supported — use fail_document for
        failures so the message is always recorded.
        """
        with self.connect() as c:
            c.execute("UPDATE documents SET status=?, error=COALESCE(?, error) "
                      "WHERE document_id=?", (status, error, document_id))
            mapping = {"ready": "ready", "processing": "processing", "failed": "failed",
                       "superseded": "superseded", "archived": "archived", "deleted": "archived"}
            if status in mapping:
                c.execute("UPDATE ragplus_lineage SET status=? WHERE document_id=?", (mapping[status], document_id))

    def add_chunks(self, document_id: str, collection_id: str, chunks: list[dict], sections: int,
                   embeddings: list[list[float]] | None = None, embedding_model: str | None = None) -> int:
        rows = []
        total_word_count = 0
        total_token_count = 0
        for i, ch in enumerate(chunks):
            chunk_tokens = ch.get("token_count") or count_tokens(ch["text"])
            emb = None
            if embeddings is not None:
                emb = np.asarray(embeddings[i], dtype=np.float32).tobytes()
            meta = {k: ch[k] for k in ("record_id", "record_ids", "record_index", "record_indices", "record_fields", "record_kind",
                                        "document_meta", "topic", "tags", "source", "rating",
                                        "record_group", "record_split", "source_records") if k in ch}
            rows.append((f"{document_id}:{i}", document_id, collection_id, i, ch.get("page"), ch.get("heading"),
                         ch.get("question"), ch["text"], json.dumps(meta) if meta else None, emb,
                         embedding_model if emb is not None else None,
                         ch.get("parent_id"),  # parent_id for hierarchical chunks
                         ch.get("strategy"),   # chunking strategy used
                         ch.get("chunk_index", i),  # index within document
                         chunk_tokens))  # actual token count
            # Accumulate word and token counts (estimate words from tokens if not available)
            total_token_count += chunk_tokens
            total_word_count += int(chunk_tokens * 0.75) if chunk_tokens else len(ch["text"].split())
        with self._write_lock, self.connect() as c:
            c.executemany("INSERT INTO chunks(chunk_id,document_id,collection_id,ord,page,heading,question,text,meta,"
                          "embedding,embedding_model,parent_id,strategy,chunk_index,token_count) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            doc = c.execute("SELECT name,kind,meta,sha256,status FROM documents WHERE document_id=?",
                            (document_id,)).fetchone()
            if not doc:
                raise ValueError("Document not found while persisting RAG+ records")
            doc_meta = json.loads(doc["meta"] or "{}")
            c.execute("UPDATE ragplus_lineage SET status='superseded' WHERE source_uri=? "
                      "AND source_system='rms_ingest' AND document_id<>? AND status='ready' "
                      "AND record_id IN (SELECT record_id FROM ragplus_records WHERE collection=?)",
                      (doc["name"], document_id, collection_id))
            grouped: dict[str, dict] = {}
            for i, ch in enumerate(chunks):
                locator_parts = []
                if ch.get("page") is not None:
                    locator_parts.append(f"page:{ch['page']}")
                if ch.get("heading"):
                    locator_parts.append(f"heading:{str(ch['heading'])[:120]}")
                if ch.get("record_index") is not None:
                    locator_parts.append(f"record:{ch['record_index']}")
                locator_parts.append(f"chunk:{ch.get('chunk_index', i)}")
                locator = "/".join(locator_parts)
                raw_source = ch.get("source_record")
                source_record = ch.get("record_id")
                if source_record is None and isinstance(raw_source, dict):
                    source_record = raw_source.get("record_id") or raw_source.get("id")
                source_key = (source_record if source_record is not None else ch.get("record_ids")
                              or ch.get("record_index") or ch.get("record_indices")
                              or f"page:{ch.get('page')}|heading:{ch.get('heading')}"
                              or "document")
                identity = "\0".join((collection_id, doc["name"], str(source_key)))
                record_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "rms:" + identity))
                vec = np.asarray(embeddings[i], dtype=np.float32).tobytes() if embeddings is not None else None
                kind = str(ch.get("record_kind") or doc["kind"] or "text").lower().replace("-", "_")
                kind = re.sub(r"[^a-z0-9_]", "_", kind)[:40] or "text"
                if not kind[0].isalpha() or not kind[0].islower():
                    kind = "source_" + kind
                if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", kind):
                    kind = "text"
                group = grouped.setdefault(record_id, {"first": ch, "kind": kind, "title": str(ch.get("heading") or doc["name"]),
                                                        "source_record": source_record, "chunks": [], "tags": []})
                raw_tags = ch.get("tags") or []
                if isinstance(raw_tags, str):
                    raw_tags = re.split(r"[,;]", raw_tags)
                group["tags"].extend(raw_tags)
                group["chunks"].append((i, ch, locator, vec))
            for record_id, group in grouped.items():
                first = group["first"]
                source_text = str(first.get("source_text") or "\n\n".join(item[1]["text"] for item in group["chunks"]))
                parser_extension = {key: value for key, value in first.items()
                                    if key not in {"text", "source_text", "tags"}}
                derived = []
                for ordinal, (_legacy_ord, ch, locator, vec) in enumerate(group["chunks"]):
                    derived.append({"locator": locator, "question": ch.get("question") or "", "text": ch["text"],
                                    "token_count": ch.get("token_count") or count_tokens(ch["text"]),
                                    "vector": vec, "model": embedding_model if vec is not None else None})
                upsert_ragplus_record(
                    c, record_id=record_id, collection=collection_id, kind=group["kind"], title=group["title"],
                    text=source_text, tags=group["tags"],
                    extensions={"rms_ingest": {"parser": parser_extension, "document": doc_meta}},
                    status="ready", language=doc_meta.get("language", "en"), source_system="rms_ingest",
                    original_id=str(group["source_record"]) if group["source_record"] is not None else None,
                    document_id=document_id, source_uri=doc["name"], revision=1, chunks=derived)
                for ordinal, (legacy_ord, _ch, _locator, _vec) in enumerate(group["chunks"]):
                    legacy_chunk_id = f"{document_id}:{legacy_ord}"
                    ragplus_chunk_id = hashlib.sha256(f"{record_id}:{ordinal}".encode()).hexdigest()
                    c.execute("INSERT OR REPLACE INTO ragplus_legacy_chunk_map(legacy_chunk_id,ragplus_chunk_id) VALUES(?,?)",
                              (legacy_chunk_id, ragplus_chunk_id))
            c.execute("UPDATE documents SET status='ready', sections=?, chunks=?, word_count=?, token_count=?, error=NULL WHERE document_id=?",
                      (sections, len(rows), total_word_count, total_token_count, document_id))
        self._vec_cache.clear()
        return len(rows)

    def delete_document(self, document_id: str) -> None:
        with self._write_lock, self.connect() as c:
            if self.embeddings is not None:
                rows = c.execute("SELECT rowid, collection_id FROM chunks WHERE document_id=?",
                                 (document_id,)).fetchall()
                by_col: dict[str, list[int]] = {}
                for rid, cid in rows:
                    by_col.setdefault(cid, []).append(rid)
            c.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
            c.execute("DELETE FROM ragplus_records WHERE record_id IN (SELECT record_id FROM ragplus_lineage WHERE document_id=?)",
                      (document_id,))
            c.execute("DELETE FROM documents WHERE document_id=?", (document_id,))
        if self.embeddings is not None:
            for cid, rids in by_col.items():
                self.embeddings.delete_rowids(cid, rids)
        self._vec_cache.clear()

    def clear_document_chunks(self, document_id: str) -> None:
        """Clear derived index data while keeping the source document row/id."""
        with self._write_lock, self.connect() as c:
            rows = c.execute("SELECT rowid,collection_id FROM chunks WHERE document_id=?", (document_id,)).fetchall()
            c.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
            c.execute("DELETE FROM ragplus_records WHERE record_id IN "
                      "(SELECT record_id FROM ragplus_lineage WHERE document_id=?)", (document_id,))
            c.execute("UPDATE documents SET status='processing',sections=0,chunks=0,word_count=0,token_count=0,error=NULL "
                      "WHERE document_id=?", (document_id,))
        if self.embeddings is not None:
            by_collection: dict[str, list[int]] = {}
            for row in rows:
                by_collection.setdefault(row["collection_id"], []).append(row["rowid"])
            for collection_id, rowids in by_collection.items():
                self.embeddings.delete_rowids(collection_id, rowids)
        self._vec_cache.clear()

    def get_document_word_count(self, document_id: str) -> int:
        """Get total word count for a document from the documents table.

        Returns 0 if document has no word_count stored.
        """
        with self.connect() as c:
            r = c.execute("SELECT word_count FROM documents WHERE document_id=?",
                         (document_id,)).fetchone()
            return r["word_count"] if r and r["word_count"] else 0

    def should_return_full_document(self, document_id: str) -> bool:
        """Check if document exceeds 30k-word threshold for LLM context.

        Documents under 30k words should return the full document to the LLM.
        Documents over 30k words should return only the matching sections.

        This should be called during context assembly in the retrieval pipeline.
        """
        with self.connect() as c:
            r = c.execute("SELECT word_count FROM documents WHERE document_id=?",
                         (document_id,)).fetchone()
            word_count = r["word_count"] if r and r["word_count"] else 0
        return word_count <= MAX_DOC_WORDS_FOR_LLM

    def expand_retrieved_chunks(self, chunks: list[dict], token_budget: int | None = None) -> list[dict]:
        """Expand retrieved chunks based on 30k-word threshold.

        For each unique document in the retrieved chunks:
        - If document ≤ 30k words, return all chunks from that document
        - If document > 30k words, return only the retrieved chunks

        This should be called after retrieval and before reranking.
        """
        if not chunks:
            return chunks

        deduped: list[dict] = []
        seen: set[str] = set()
        for chunk in chunks:
            key = str(chunk.get("chunk_id") or chunk.get("record_id") or id(chunk))
            if key not in seen:
                seen.add(key)
                deduped.append(chunk)
        chunks = deduped
        if all(chunk.get("locator") for chunk in chunks):
            return self._within_token_budget(chunks, token_budget)

        # Group chunks by document_id
        by_doc: dict[str, list[dict]] = {}
        for chunk in chunks:
            doc_id = chunk.get("document_id")
            if doc_id:
                by_doc.setdefault(doc_id, []).append(chunk)

        expanded = []
        for doc_id, doc_chunks in by_doc.items():
            if self.should_return_full_document(doc_id):
                # Return all chunks from this document
                with self.connect() as c:
                    all_chunks = c.execute(
                        "SELECT * FROM chunks WHERE document_id=? ORDER BY ord",
                        (doc_id,)
                    ).fetchall()
                    expanded.extend([dict(r) for r in all_chunks])
            else:
                # Return only the retrieved chunks
                expanded.extend(doc_chunks)

        unique: list[dict] = []
        seen.clear()
        for chunk in expanded:
            key = str(chunk.get("chunk_id") or chunk.get("record_id") or id(chunk))
            if key not in seen:
                seen.add(key)
                unique.append(chunk)
        return self._within_token_budget(unique, token_budget)

    @staticmethod
    def _within_token_budget(chunks: list[dict], token_budget: int | None) -> list[dict]:
        if token_budget is None:
            return chunks
        kept: list[dict] = []
        used = 0
        for chunk in chunks:
            cost = count_tokens(str(chunk.get("display_text") or chunk.get("text") or ""))
            if used + cost <= token_budget:
                kept.append(chunk)
                used += cost
        return kept

    def chunks_missing_embeddings(self, collection_ids: list[str], model: str,
                                  limit: int = 256, after_rowid: int = 0,
                                  document_id: str | None = None) -> list[dict]:
        if not collection_ids:
            return []
        marks = ",".join("?" * len(collection_ids))
        document_sql = " AND document_id=?" if document_id else ""
        document_params = (document_id,) if document_id else ()
        if self.embeddings is None:
            with self.connect() as c:
                return [dict(r) for r in c.execute(
                    f"SELECT rowid, text, question FROM chunks WHERE collection_id IN ({marks}) "  # noqa: S608
                    f"AND rowid > ? AND (embedding IS NULL OR embedding_model IS NOT ?){document_sql} "
                    "ORDER BY rowid LIMIT ?", (*collection_ids, after_rowid, model, *document_params, limit))]
        out: list[dict] = []
        scan_after = after_rowid
        scan_batch = max(2048, limit * 8)
        with self.connect() as c:
            while len(out) < limit:
                rows = [dict(r) for r in c.execute(
                    f"SELECT rowid, text, question, document_id, collection_id FROM chunks "  # noqa: S608
                    f"WHERE collection_id IN ({marks}) AND rowid > ?{document_sql} "
                    "ORDER BY rowid LIMIT ?", (*collection_ids, scan_after, *document_params, scan_batch))]
                if not rows:
                    break
                scan_after = rows[-1]["rowid"]
                by_col: dict[str, list[int]] = {}
                for r in rows:
                    by_col.setdefault(r["collection_id"], []).append(r["rowid"])
                have = {cid: self.embeddings.present(cid, rids, model)
                        for cid, rids in by_col.items()}
                for r in rows:
                    if document_id and r["document_id"] != document_id:
                        continue
                    if r["rowid"] not in have.get(r["collection_id"], set()):
                        out.append(r)
                        if len(out) >= limit:
                            break
                if len(rows) < scan_batch:
                    break
        return out[:limit]

    def set_embeddings(self, items: list[tuple[int, list[float]]], model: str) -> None:
        if self.embeddings is not None:
            rowids = [rid for rid, _ in items]
            marks = ",".join("?" * len(rowids))
            meta = {}
            with self.connect() as c:
                for r in c.execute(
                        f"SELECT rowid, document_id, collection_id FROM chunks WHERE rowid IN ({marks})",  # noqa: S608
                        rowids):
                    meta[r[0]] = (r[1], r[2])
            by_col: dict[str, list] = {}
            for rid, v in items:
                did, cid = meta.get(rid, ("", ""))
                if cid:
                    by_col.setdefault(cid, []).append((rid, did, v))
            for cid, group in by_col.items():
                self.embeddings.set(cid, group, model)
        else:
            with self._write_lock, self.connect() as c:
                c.executemany("UPDATE chunks SET embedding=?, embedding_model=? WHERE rowid=?",
                              [(np.asarray(v, dtype=np.float32).tobytes(), model, rid) for rid, v in items])
        # Keep a self-contained model-tagged vector projection in SQLite even
        # when the legacy compatibility store uses external embedding shards.
        if items:
            with self._write_lock, self.connect() as c:
                marks = ",".join("?" for _ in items)
                ids = [rid for rid, _ in items]
                legacy_ids = {r[0]: r[1] for r in c.execute(
                    f"SELECT rowid,chunk_id FROM chunks WHERE rowid IN ({marks})", ids)}
                for rowid, values in items:
                    legacy_id = legacy_ids.get(rowid)
                    if not legacy_id:
                        continue
                    mapped = c.execute("SELECT ragplus_chunk_id FROM ragplus_legacy_chunk_map WHERE legacy_chunk_id=?",
                                       (legacy_id,)).fetchone()
                    if mapped:
                        vector = np.asarray(values, dtype=np.float32)
                        c.execute("INSERT OR REPLACE INTO ragplus_vectors(chunk_id,model,dimensions,vector) VALUES(?,?,?,?)",
                                  (mapped[0], model, int(vector.size), vector.tobytes()))
        self._vec_cache.clear()

    # ---- search -------------------------------------------------------------
    def _rows_to_records(self, rows) -> list[dict]:
        out = []
        for r in rows:
            meta = json.loads(r["meta"]) if r["meta"] else {}
            out.append({
                "record_id": meta.get("record_id") or r["chunk_id"], "chunk_id": r["chunk_id"],
                "document_id": r["document_id"], "collection_id": r["collection_id"],
                "document_name": r["document_name"], "page": r["page"], "heading": r["heading"],
                "locator": "/".join(part for part in ((f"page:{r['page']}" if r["page"] else ""),
                                                        (f"heading:{r['heading']}" if r["heading"] else ""),
                                                        f"chunk:{r['chunk_index'] if r['chunk_index'] is not None else r['ord']}") if part),
                "question": r["question"] or "", "text": r["text"],
                "display_text": _display_text(r["text"], meta.get("record_kind")),
                "topic": meta.get("topic", ""),
                "record_index": meta.get("record_index"),
                "record_fields": meta.get("record_fields"),
                "record_kind": meta.get("record_kind"),
                "document_meta": meta.get("document_meta"),
                "source_type": "knowledge",
            })
        return out

    @staticmethod
    def _ragplus_filters(filters: dict | None) -> tuple[str, list]:
        filters = filters or {}
        clauses: list[str] = []
        params: list = []
        for field in ("kind", "language", "source_system", "source_uri"):
            value = filters.get(field)
            if value:
                column = "r.kind" if field == "kind" else f"l.{field}"
                clauses.append(f"{column}=?")
                params.append(str(value))
        if filters.get("document_id"):
            clauses.append("l.document_id=?")
            params.append(str(filters["document_id"]))
        if filters.get("page") is not None:
            clauses.append("instr('/'||k.locator||'/', '/page:'||?||'/')>0")
            params.append(str(filters["page"]))
        if filters.get("quote"):
            clauses.append("instr(k.text, ?)>0")
            params.append(str(filters["quote"]))
        tags = filters.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        for tag in tags:
            clauses.append("EXISTS(SELECT 1 FROM json_each(r.tags) WHERE value=?)")
            params.append(str(tag).strip().lower())
        for key, op in (("created_after", ">="), ("created_before", "<=")):
            if filters.get(key):
                clauses.append(f"r.created_at{op}?")
                params.append(str(filters[key]))
        return (" AND " + " AND ".join(clauses) if clauses else ""), params

    def bm25(self, query: str, collection_ids: list[str], limit: int = 40,
             filters: dict | None = None) -> list[dict]:
        query_started = time.perf_counter()
        match = _fts_query(query)
        if not match or not collection_ids:
            BUS.publish("fts.query_done", {"status": "ok", "row_count": 0,
                        "query_category": "empty", "duration_ms": 0})
            return []
        marks = ",".join("?" * len(collection_ids))
        filter_sql, filter_params = self._ragplus_filters(filters)
        with self.connect() as c:
            rows = c.execute(
                "SELECT k.chunk_id,k.ordinal,k.record_id,k.locator,k.text,k.token_count,r.collection,r.title,r.kind,"
                "r.tags,r.extensions,l.document_id,l.source_uri,m.legacy_chunk_id,bm25(ragplus_fts,3.0,2.0,1.0,1.0) score "
                "FROM ragplus_fts JOIN ragplus_chunks k ON k.rowid=ragplus_fts.rowid "
                "JOIN ragplus_records r ON r.record_id=k.record_id "
                "JOIN ragplus_lineage l ON l.record_id=r.record_id "
                "LEFT JOIN ragplus_legacy_chunk_map m ON m.ragplus_chunk_id=k.chunk_id "
                f"WHERE ragplus_fts MATCH ? AND r.collection IN ({marks}) AND l.status='ready'{filter_sql} "
                "ORDER BY score LIMIT ?",
                (match, *collection_ids, *filter_params, limit)).fetchall()
        BUS.publish("fts.query_done", {"status": "ok", "row_count": len(rows),
                    "query_category": "knowledge_fts5", "duration_ms": round((time.perf_counter()-query_started)*1000, 2)})
        recs = []
        for row in rows:
            meta = json.loads(row["extensions"] or "{}")
            parser = meta.get("rms_ingest", {}).get("parser", {})
            recs.append({"record_id": row["record_id"], "chunk_id": row["legacy_chunk_id"] or row["chunk_id"],
                         "ragplus_chunk_id": row["chunk_id"],
                         "cite_id": row["legacy_chunk_id"] or f"{row['document_id']}:{row['ordinal']}",
                         "locator": row["locator"], "document_id": row["document_id"],
                         "collection_id": row["collection"], "document_name": row["source_uri"] or row["title"],
                         "title": row["title"], "kind": row["kind"],
                         "page": _chunk_page(row["locator"], parser.get("page")),
                         "heading": parser.get("heading"), "text": row["text"],
                         "display_text": _display_text(row["text"], parser.get("record_kind")),
                         "question": parser.get("question") or "", "record_index": parser.get("record_index"),
                         "record_fields": parser.get("record_fields"), "record_kind": parser.get("record_kind"),
                         "document_meta": meta.get("document"),
                         "source_type": "knowledge", "bm25_score": -float(row["score"])})
        return recs

    _VEC_CACHE_MAX = 8

    _VEC_DETAIL_SQL = ("SELECT v.chunk_id,v.vector,k.ordinal,k.record_id,k.locator,k.text,r.collection,r.title,r.kind,"
                       "r.extensions,l.document_id,l.source_uri,m.legacy_chunk_id FROM ragplus_vectors v "
                       "JOIN ragplus_chunks k USING(chunk_id) JOIN ragplus_records r USING(record_id) "
                       "JOIN ragplus_lineage l USING(record_id) "
                       "LEFT JOIN ragplus_legacy_chunk_map m ON m.ragplus_chunk_id=k.chunk_id ")

    def _vector_matrix(self, model: str, collection_ids: list[str], filter_sql: str,
                       filter_params: list) -> tuple[np.ndarray, list[str]]:
        """Normalized vector matrix + chunk ids for one scope; cached until the next write."""
        key = (model, tuple(collection_ids), filter_sql, tuple(filter_params))
        with self._vec_lock:
            cached = self._vec_cache.get(key)
            gen = self._vec_gen
        if cached is not None:
            return cached
        marks = ",".join("?" for _ in collection_ids)
        with self.connect() as c:
            rows = c.execute("SELECT v.chunk_id,v.vector FROM ragplus_vectors v "
                             "JOIN ragplus_chunks k USING(chunk_id) JOIN ragplus_records r USING(record_id) "
                             "JOIN ragplus_lineage l USING(record_id) "
                             f"WHERE v.model=? AND r.collection IN ({marks}) AND l.status='ready'{filter_sql}",
                             (model, *collection_ids, *filter_params)).fetchall()
        if rows:
            mat = np.vstack([np.frombuffer(row["vector"], dtype=np.float32) for row in rows])
            mat /= np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9
            built = (mat, [row["chunk_id"] for row in rows])
        else:
            built = (np.zeros((0, 0), dtype=np.float32), [])
        with self._vec_lock:
            if gen == self._vec_gen:  # no write happened while we were reading
                if len(self._vec_cache) >= self._VEC_CACHE_MAX:
                    self._vec_cache.pop(next(iter(self._vec_cache)))
                self._vec_cache[key] = built
        return built

    def _vector_identities(self, collection_ids: list[str], filter_sql: str,
                           filter_params: list) -> list[dict]:
        marks = ",".join("?" for _ in collection_ids)
        with self.connect() as c:
            rows = c.execute(
                "SELECT v.model,v.dimensions,COUNT(*) AS vector_count "
                "FROM ragplus_vectors v "
                "JOIN ragplus_chunks k USING(chunk_id) "
                "JOIN ragplus_records r USING(record_id) "
                "JOIN ragplus_lineage l USING(record_id) "
                f"WHERE r.collection IN ({marks}) AND l.status='ready'{filter_sql} "
                "GROUP BY v.model,v.dimensions ORDER BY v.model,v.dimensions",
                (*collection_ids, *filter_params)).fetchall()
        return [{"model": row["model"], "dimensions": int(row["dimensions"]),
                 "vector_count": int(row["vector_count"])} for row in rows]

    def vector(self, query_vec: list[float], collection_ids: list[str], model: str, limit: int = 40,
               filters: dict | None = None) -> list[dict]:
        query_started = time.perf_counter()
        if not collection_ids:
            BUS.publish("vectorstore.query_done", {"status": "ok", "row_count": 0,
                        "model": model, "distance_metric": "cosine", "duration_ms": 0})
            return []
        filter_sql, filter_params = self._ragplus_filters(filters)
        mat, chunk_ids = self._vector_matrix(model, collection_ids, filter_sql, filter_params)
        q = np.asarray(query_vec, dtype=np.float32)
        BUS.publish("vectorstore.query_done", {"status": "ok", "row_count": len(chunk_ids),
                    "model": model, "distance_metric": "cosine",
                    "duration_ms": round((time.perf_counter()-query_started)*1000, 2)})
        if not chunk_ids:
            stored = self._vector_identities(collection_ids, filter_sql, filter_params)
            BUS.publish("vectorstore.embedding_mismatch", {
                "status": "warning",
                "reason": "no_vectors_in_scope" if not stored else "model_identity_mismatch",
                "expected_model": model,
                "expected_dimensions": int(q.shape[0]) if q.ndim else 0,
                "stored_identities": stored,
                "collection_ids": collection_ids,
            })
            return []
        if q.shape[0] != mat.shape[1]:
            BUS.publish("vectorstore.embedding_mismatch", {
                "status": "warning",
                "reason": "query_dimension_mismatch",
                "expected_model": model,
                "expected_dimensions": int(q.shape[0]),
                "stored_identities": self._vector_identities(
                    collection_ids, filter_sql, filter_params),
                "collection_ids": collection_ids,
            })
            return []
        q = q / (np.linalg.norm(q) + 1e-9)
        scores = mat @ q
        top = np.argsort(-scores)[:limit]
        top_ids = [chunk_ids[int(i)] for i in top]
        marks = ",".join("?" for _ in top_ids)
        with self.connect() as c:
            details = {row["chunk_id"]: row for row in c.execute(
                self._VEC_DETAIL_SQL + f"WHERE v.model=? AND v.chunk_id IN ({marks})",
                (model, *top_ids)).fetchall()}
        recs = []
        for i, chunk_id in zip(top, top_ids):
            row = details.get(chunk_id)
            if row is None:
                continue
            meta = json.loads(row["extensions"] or "{}")
            parser = meta.get("rms_ingest", {}).get("parser", {})
            recs.append({"record_id": row["record_id"], "chunk_id": row["legacy_chunk_id"] or row["chunk_id"],
                         "ragplus_chunk_id": row["chunk_id"],
                         "cite_id": row["legacy_chunk_id"] or f"{row['document_id']}:{row['ordinal']}",
                         "locator": row["locator"], "document_id": row["document_id"],
                         "collection_id": row["collection"], "document_name": row["source_uri"] or row["title"],
                         "title": row["title"], "kind": row["kind"],
                         "page": _chunk_page(row["locator"], parser.get("page")),
                         "heading": parser.get("heading"), "text": row["text"],
                         "display_text": _display_text(row["text"], parser.get("record_kind")),
                         "question": parser.get("question") or "", "record_index": parser.get("record_index"),
                         "record_fields": parser.get("record_fields"), "record_kind": parser.get("record_kind"),
                         "document_meta": meta.get("document"),
                         "source_type": "knowledge", "vector_score": float(scores[i])})
        return recs

    def hybrid(self, queries: list[str], collection_ids: list[str], *, query_vecs: list[list[float]] | None = None,
               model: str | None = None, candidates: int = 40, rrf_k: int = 60,
               filters: dict | None = None) -> tuple[list[dict], dict]:
        if not self.file_vector_store.is_active():
            rankings = [self.bm25(query, collection_ids, candidates, filters)
                        for query in queries if query.strip()]
            fused = reciprocal_rank_fusion(rankings, k=rrf_k)[:candidates]
            return fused, {"backend": "fts5", "candidates": sum(map(len, rankings)),
                           "selected": len(fused), "embedding_mismatch_count": 0}
        return self.file_vector_store.search(
            queries, query_vecs, model, collection_ids, candidates, filters)

    def get_chunk(self, chunk_id: str) -> dict | None:
        """Fetch one chunk as a retrieval-shaped record (WP-15 citation resolve)."""
        with self.connect() as c:
            r = c.execute("SELECT k.*, d.name document_name FROM chunks k "
                          "JOIN documents d USING(document_id) WHERE k.chunk_id=?",
                          (chunk_id,)).fetchone()
            if r:
                return self._rows_to_records([r])[0]
            row = c.execute("SELECT k.chunk_id,k.record_id,k.locator,k.text,r.collection,r.title,r.kind,"
                            "r.extensions,l.document_id,l.source_uri FROM ragplus_chunks k "
                            "JOIN ragplus_records r USING(record_id) JOIN ragplus_lineage l USING(record_id) "
                            "WHERE k.chunk_id=?", (chunk_id,)).fetchone()
        if not row:
            return None
        return {"chunk_id": row["chunk_id"], "record_id": row["record_id"], "locator": row["locator"],
                "text": row["text"], "collection_id": row["collection"], "document_name": row["source_uri"] or row["title"],
                "document_id": row["document_id"], "kind": row["kind"], "title": row["title"]}

    def stats(self) -> dict:
        with self.connect() as c:
            return {
                "collections": c.execute("SELECT COUNT(*) FROM collections").fetchone()[0],
                "documents": c.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
                "chunks": c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
                "embedded_chunks": (self.embeddings.total() if self.embeddings is not None
                                    else c.execute("SELECT COUNT(*) FROM chunks WHERE embedding IS NOT NULL").fetchone()[0]),
            }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()
