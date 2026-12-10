"""Corpus analytics — read-only statistics over ``knowledge.sqlite3``.

The knowledge index schema (see ``rama_server.rag.index``) is::

    collections(collection_id, owner_id, name, description, created_at REAL)
    documents(document_id, collection_id, name, kind, sha256, bytes,
              sections, chunks, status, error, created_at REAL, created_by)
    chunks(rowid, chunk_id, document_id, collection_id, ord, page, heading,
           question, text, meta, embedding BLOB, embedding_model)
    chunks_fts  (FTS5 over question/heading/text)

All connections are opened with ``mode=ro`` so analytics can never mutate
the index. Timestamps are epoch seconds (REAL).
"""
from __future__ import annotations

import math
import re
import sqlite3
import time
from contextlib import contextmanager
from collections import Counter
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from ... import dbutil
from ...data_paths import knowledge_database_path

_BACKEND_ROOT = Path(__file__).resolve().parents[3]   # rama-platform/backend
_PLATFORM_ROOT = Path(__file__).resolve().parents[4]  # rama-platform


def _default_data_file(name: str) -> Path:
    """Locate ``<data_root>/<name>``.

    The server resolves ``data_root`` from the project root, which may be
    either ``rama-platform/`` or ``rama-platform/backend/`` depending on
    launch flags — prefer whichever candidate actually exists on disk.
    """
    if name == "knowledge.sqlite3":
        for root in (_BACKEND_ROOT / "data", _PLATFORM_ROOT / "data"):
            path = knowledge_database_path(root)
            if path.exists():
                return path
    candidates = [_BACKEND_ROOT / "data" / name,
                  _PLATFORM_ROOT / "data" / name]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


DEFAULT_KNOWLEDGE_DB = _default_data_file("knowledge.sqlite3")

_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{2,}")
# Common English stopwords — kept small on purpose; this is a frequency aid,
# not a linguistic analysis.
_STOPWORDS = frozenset(
    ["the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "was", "were", "be", "been", "for", "on", "with", "as", "at", "by", "from", "that", "this", "it", "its", "into", "over", "under", "between", "during", "before", "after", "not", "no", "yes", "can", "could", "should", "would", "will", "shall", "may", "might", "must", "do", "does", "did", "have", "has", "had", "i", "you", "he", "she", "we", "they", "them", "his", "her", "their", "our", "your", "my", "me", "what", "which", "who", "whom", "when", "where", "why", "how"]
)

# Cap on rows scanned for term/growth statistics so analytics stay cheap on
# large corpora. Callers can override per-call.
_MAX_TERM_ROWS = 50_000
_MAX_GROWTH_ROWS = 200_000


def _ro_connect(path: str | Path) -> sqlite3.Connection:
    """Open *path* strictly read-only (URI ``mode=ro``)."""
    uri = f"file:{Path(path).resolve()}?mode=ro"
    conn = dbutil.connect(uri, uri=True, row_factory=sqlite3.Row)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _epoch_to_iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(ts)))
    except (TypeError, ValueError, OverflowError):
        return None


class CorpusAnalytics:
    """Read-only analytics over a knowledge index database.

    Parameters
    ----------
    db_path:
        Path to ``knowledge.sqlite3``. Defaults to the platform data dir.
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_KNOWLEDGE_DB

    # -- internals ---------------------------------------------------------

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = _ro_connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _has_table(self, conn: sqlite3.Connection, name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') "
            "AND name = ?", (name,)).fetchone()
        return row is not None

    # -- overview ----------------------------------------------------------

    def overview(self) -> dict[str, Any]:
        """Top-level corpus totals."""
        with self._connect() as conn:
            out: dict[str, Any] = {"db_path": str(self.db_path)}
            for table, key in (("collections", "collections"),
                               ("documents", "documents"),
                               ("chunks", "chunks")):
                if self._has_table(conn, table):
                    out[key] = conn.execute(
                        f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                else:
                    out[key] = 0
            if self._has_table(conn, "documents"):
                row = conn.execute(
                    "SELECT COALESCE(SUM(bytes),0) AS b, "
                    "       COALESCE(SUM(chunks),0) AS c "
                    "FROM documents").fetchone()
                out["total_bytes"] = int(row["b"] or 0)
                out["document_chunks_declared"] = int(row["c"] or 0)
            if self._has_table(conn, "chunks"):
                row = conn.execute(
                    "SELECT COUNT(embedding) AS e, "
                    "       COUNT(DISTINCT embedding_model) AS m "
                    "FROM chunks").fetchone()
                out["embedded_chunks"] = int(row["e"] or 0)
                out["embedding_models"] = int(row["m"] or 0)
            out["generated_at"] = _epoch_to_iso(time.time())
            return out

    # -- per-collection breakdown ------------------------------------------

    def collections(self) -> list[dict[str, Any]]:
        """Per-collection doc/chunk counts, coverage, and status mix."""
        with self._connect() as conn:
            if not self._has_table(conn, "collections"):
                return []
            rows = conn.execute(
                "SELECT c.collection_id, c.name, c.owner_id, c.created_at, "
                "       COUNT(DISTINCT d.document_id) AS documents, "
                "       COALESCE(SUM(d.bytes),0) AS bytes "
                "FROM collections c "
                "LEFT JOIN documents d ON d.collection_id = c.collection_id "
                "GROUP BY c.collection_id "
                "ORDER BY documents DESC, c.name").fetchall()
            out = []
            for r in rows:
                cid = r["collection_id"]
                stats = self._collection_chunk_stats(conn, cid)
                status = self._status_distribution(conn, cid)
                out.append({
                    "collection_id": cid,
                    "name": r["name"],
                    "owner_id": r["owner_id"],
                    "created_at": _epoch_to_iso(r["created_at"]),
                    "documents": int(r["documents"] or 0),
                    "bytes": int(r["bytes"] or 0),
                    "chunks": stats["chunks"],
                    "embedded_chunks": stats["embedded"],
                    "embedding_coverage": stats["coverage"],
                    "status_distribution": status,
                })
            return out

    def _collection_chunk_stats(self, conn: sqlite3.Connection,
                                collection_id: str) -> dict[str, Any]:
        if not self._has_table(conn, "chunks"):
            return {"chunks": 0, "embedded": 0, "coverage": None}
        row = conn.execute(
            "SELECT COUNT(*) AS n, COUNT(embedding) AS e "
            "FROM chunks WHERE collection_id = ?",
            (collection_id,)).fetchone()
        n = int(row["n"] or 0)
        e = int(row["e"] or 0)
        return {"chunks": n, "embedded": e,
                "coverage": (e / n) if n else None}

    def _status_distribution(self, conn: sqlite3.Connection,
                             collection_id: str | None = None
                             ) -> dict[str, int]:
        if not self._has_table(conn, "documents"):
            return {}
        sql = "SELECT status, COUNT(*) AS n FROM documents"
        params: tuple[Any, ...] = ()
        if collection_id is not None:
            sql += " WHERE collection_id = ?"
            params = (collection_id,)
        sql += " GROUP BY status ORDER BY n DESC"
        return {r["status"]: int(r["n"]) for r in conn.execute(sql, params)}

    # -- documents ---------------------------------------------------------

    def document_stats(self, collection_id: str | None = None,
                       limit: int = 100) -> list[dict[str, Any]]:
        """Per-document stats; optionally filtered to one collection."""
        limit = max(1, min(int(limit), 1000))
        with self._connect() as conn:
            if not self._has_table(conn, "documents"):
                return []
            sql = (
                "SELECT d.document_id, d.collection_id, d.name, d.kind, "
                "       d.bytes, d.sections, d.chunks AS declared_chunks, "
                "       d.status, d.error, d.created_at, d.created_by, "
                "       (SELECT COUNT(*) FROM chunks ch "
                "         WHERE ch.document_id = d.document_id) AS chunks, "
                "       (SELECT COUNT(ch2.embedding) FROM chunks ch2 "
                "         WHERE ch2.document_id = d.document_id) AS embedded "
                "FROM documents d")
            params: list[Any] = []
            if collection_id is not None:
                sql += " WHERE d.collection_id = ?"
                params.append(collection_id)
            sql += " ORDER BY d.created_at DESC LIMIT ?"
            params.append(limit)
            return [{
                "document_id": r["document_id"],
                "collection_id": r["collection_id"],
                "name": r["name"],
                "kind": r["kind"],
                "bytes": int(r["bytes"] or 0),
                "sections": int(r["sections"] or 0),
                "chunks": int(r["chunks"] or 0),
                "declared_chunks": int(r["declared_chunks"] or 0),
                "embedded_chunks": int(r["embedded"] or 0),
                "status": r["status"],
                "error": r["error"],
                "created_at": _epoch_to_iso(r["created_at"]),
                "created_by": r["created_by"],
            } for r in conn.execute(sql, params)]

    # -- embedding coverage --------------------------------------------------

    def embedding_coverage(self) -> dict[str, Any]:
        """Embedding coverage overall and per ``embedding_model``."""
        with self._connect() as conn:
            if not self._has_table(conn, "chunks"):
                return {"total_chunks": 0, "embedded_chunks": 0,
                        "coverage": None, "by_model": []}
            row = conn.execute(
                "SELECT COUNT(*) AS n, COUNT(embedding) AS e "
                "FROM chunks").fetchone()
            n = int(row["n"] or 0)
            e = int(row["e"] or 0)
            by_model = [{
                "embedding_model": r["embedding_model"] or "(none)",
                "chunks": int(r["n"]),
                "embedded": int(r["e"]),
                "coverage": (int(r["e"]) / int(r["n"])) if r["n"] else None,
            } for r in conn.execute(
                "SELECT embedding_model, COUNT(*) AS n, "
                "       COUNT(embedding) AS e FROM chunks "
                "GROUP BY embedding_model ORDER BY n DESC")]
            return {"total_chunks": n, "embedded_chunks": e,
                    "coverage": (e / n) if n else None, "by_model": by_model}

    # -- status distribution -------------------------------------------------

    def status_distribution(self,
                            collection_id: str | None = None
                            ) -> dict[str, Any]:
        """Document status counts (ready/failed/processing/...)."""
        with self._connect() as conn:
            dist = self._status_distribution(conn, collection_id)
            total = sum(dist.values())
            return {"total_documents": total,
                    "distribution": dist,
                    "collection_id": collection_id}

    # -- top terms -----------------------------------------------------------

    def top_terms(self, limit: int = 25,
                  collection_id: str | None = None,
                  per_collection: bool = False) -> dict[str, Any]:
        """Most frequent terms across chunk text (stopwords removed).

        Scans at most ``_MAX_TERM_ROWS`` chunks — pass ``collection_id`` to
        narrow scope on large corpora.
        """
        limit = max(1, min(int(limit), 500))
        with self._connect() as conn:
            if not self._has_table(conn, "chunks"):
                return {"terms": [], "chunks_scanned": 0}
            sql = ("SELECT text FROM chunks WHERE text IS NOT NULL "
                   "ORDER BY rowid LIMIT ?")
            params: list[Any] = [_MAX_TERM_ROWS]
            if collection_id is not None:
                sql = ("SELECT text FROM chunks WHERE text IS NOT NULL "
                       "AND collection_id = ? ORDER BY rowid LIMIT ?")
                params = [collection_id, _MAX_TERM_ROWS]
            counter: Counter[str] = Counter()
            scanned = 0
            for r in conn.execute(sql, params):
                scanned += 1
                for tok in _TOKEN_RE.findall(r["text"].lower()):
                    if tok not in _STOPWORDS:
                        counter[tok] += 1
            top = [{"term": t, "count": c}
                   for t, c in counter.most_common(limit)]
            return {"terms": top, "chunks_scanned": scanned,
                    "collection_id": collection_id,
                    "truncated": scanned >= _MAX_TERM_ROWS}

    # -- growth over time ------------------------------------------------------

    def growth(self, bucket: str = "day",
               collection_id: str | None = None) -> dict[str, Any]:
        """Document/chunk creation counts bucketed by day or week.

        ``bucket`` ∈ {"day", "week"}. Empty buckets are not synthesized —
        only buckets with activity appear.
        """
        bucket = bucket if bucket in ("day", "week") else "day"
        span = 86400 if bucket == "day" else 604800
        with self._connect() as conn:
            docs: list[tuple[float, int]] = []
            if self._has_table(conn, "documents"):
                sql = "SELECT created_at FROM documents"
                params: list[Any] = []
                if collection_id is not None:
                    sql += " WHERE collection_id = ?"
                    params.append(collection_id)
                sql += " ORDER BY created_at LIMIT ?"
                params.append(_MAX_GROWTH_ROWS)
                docs = [(float(r["created_at"]), 0)
                        for r in conn.execute(sql, params)]
            chunks_n = 0
            if self._has_table(conn, "chunks"):
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM chunks").fetchone()
                chunks_n = int(row["n"] or 0)
            buckets: dict[int, dict[str, Any]] = {}
            for ts, _ in docs:
                key = int(ts // span) * span
                b = buckets.setdefault(key, {"documents": 0, "chunks": 0})
                b["documents"] += 1
            series = [{
                "bucket_start": _epoch_to_iso(k),
                "bucket": bucket,
                "documents": v["documents"],
                "chunks": v["chunks"],
            } for k, v in sorted(buckets.items())]
            return {"bucket": bucket, "series": series,
                    "total_documents": len(docs),
                    "total_chunks": chunks_n,
                    "collection_id": collection_id,
                    "note": "Chunks have no timestamp; chunk counts appear "
                            "only in totals. Buckets reflect document "
                            "created_at."}

    # -- convenience bundle -----------------------------------------------------

    def summary(self) -> dict[str, Any]:
        """Compact dashboard payload combining the main statistics."""
        return {
            "overview": self.overview(),
            "status_distribution": self.status_distribution(),
            "embedding_coverage": self.embedding_coverage(),
            "collections": self.collections(),
            "top_terms": self.top_terms(limit=15),
            "growth": self.growth(bucket="week"),
        }


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        f = float(value)
        if math.isnan(f) or math.isinf(f):
            return default
        return int(f)
    except (TypeError, ValueError):
        return default


__all__ = ["CorpusAnalytics", "DEFAULT_KNOWLEDGE_DB"]
