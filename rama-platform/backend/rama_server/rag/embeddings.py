"""Per-collection embedding shards: data/embeddings/<collection_id>.sqlite3.

Keeps vector blobs out of the main knowledge.sqlite3 so the primary DB stays
small and the vectors can be rebuilt/replaced independently.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from collections.abc import Iterator

import numpy as np


class EmbeddingStore:
    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _safe(collection_id: str) -> str:
        return re.sub(r"[^A-Za-z0-9_-]", "_", collection_id) or "global"

    def path(self, collection_id: str) -> Path:
        return self.dir / f"{self._safe(collection_id)}.sqlite3"

    def connect(self, collection_id: str) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path(collection_id), timeout=15)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS vecs("
            "rowid INTEGER PRIMARY KEY, document_id TEXT NOT NULL, "
            "model TEXT NOT NULL, embedding BLOB NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS vecs_doc_idx ON vecs(document_id)")
        return conn

    @contextmanager
    def _connection(self, collection_id: str) -> Iterator[sqlite3.Connection]:
        """Internal short-lived connection scope; public connect stays raw."""
        conn = self.connect(collection_id)
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def set(self, collection_id: str, items: list[tuple[int, str, list[float]]], model: str) -> None:
        """items: (chunk rowid, document_id, vector)."""
        if not items:
            return
        with self._connection(collection_id) as c:
            c.executemany(
                "INSERT OR REPLACE INTO vecs(rowid,document_id,model,embedding) VALUES (?,?,?,?)",
                [(rid, did, model, np.asarray(v, dtype=np.float32).tobytes()) for rid, did, v in items])

    def vectors(self, collection_id: str, model: str) -> list[tuple[int, bytes]]:
        p = self.path(collection_id)
        if not p.exists():
            return []
        with self._connection(collection_id) as c:
            return [(r[0], r[1]) for r in c.execute(
                "SELECT rowid, embedding FROM vecs WHERE model=?", (model,))]

    def present(self, collection_id: str, rowids: list[int], model: str) -> set[int]:
        if not rowids:
            return set()
        p = self.path(collection_id)
        if not p.exists():
            return set()
        marks = ",".join("?" * len(rowids))
        with self._connection(collection_id) as c:
            return {r[0] for r in c.execute(
                f"SELECT rowid FROM vecs WHERE model=? AND rowid IN ({marks})",  # noqa: S608
                (model, *rowids))}

    def counts_by_document(self, collection_id: str) -> dict[str, int]:
        p = self.path(collection_id)
        if not p.exists():
            return {}
        with self._connection(collection_id) as c:
            return {r[0]: r[1] for r in c.execute(
                "SELECT document_id, COUNT(*) FROM vecs GROUP BY document_id")}

    def total(self, model: str | None = None) -> int:
        n = 0
        for p in self.dir.glob("*.sqlite3"):
            try:
                with closing(sqlite3.connect(p)) as c:
                    if model:
                        n += c.execute("SELECT COUNT(*) FROM vecs WHERE model=?", (model,)).fetchone()[0]
                    else:
                        n += c.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
            except sqlite3.Error:
                continue
        return n

    def delete_rowids(self, collection_id: str, rowids: list[int]) -> None:
        if not rowids:
            return
        p = self.path(collection_id)
        if not p.exists():
            return
        marks = ",".join("?" * len(rowids))
        with self._connection(collection_id) as c:
            c.execute(f"DELETE FROM vecs WHERE rowid IN ({marks})", rowids)  # noqa: S608

    def delete_collection(self, collection_id: str) -> None:
        for suffix in ("", "-wal", "-shm"):
            self.path(collection_id).with_name(self.path(collection_id).name + suffix).unlink(missing_ok=True)

    def iter_shards(self) -> Iterator[tuple[str, Path]]:
        for p in sorted(self.dir.glob("*.sqlite3")):
            yield p.stem, p
