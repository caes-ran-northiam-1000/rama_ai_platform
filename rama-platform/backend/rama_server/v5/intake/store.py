"""V5 intake source registry — dedicated sqlite store.

Reuse check (WP-13): the existing ``ConnectorStore`` (``connectors.json``)
records connector *configs* for the sync job planner — it has no provenance
fields (origin/fetched_at/content_hash/visibility per snapshot) and is not a
per-source lifecycle registry. ``KnowledgeIndex.documents`` tracks parsed
knowledge docs, not pre-import source objects. No existing store fits, so
this module owns ``v5_intake.sqlite3`` under ``settings.data_root`` — the
same per-service sqlite pattern the v4 modules use.

Schema is additive and idempotent (``CREATE TABLE IF NOT EXISTS``).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from ...dbutil import connect, stamp_schema_version

SCHEMA_VERSION = 1
DB_NAME = "v5_intake.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v5_intake_sources (
    source_id      TEXT PRIMARY KEY,
    kind           TEXT NOT NULL,             -- url | local_doc | api
    uri            TEXT NOT NULL,             -- origin descriptor
    name           TEXT NOT NULL,
    owner_id       TEXT,                      -- NULL = unowned (shouldn't happen)
    visibility     TEXT NOT NULL,             -- private | workspace | shared
    status         TEXT NOT NULL,             -- proposed|received|captured|imported|indexed|failed
    version        INTEGER NOT NULL DEFAULT 0,
    origin_meta    TEXT,                      -- json: extra provenance
    content_hash   TEXT,                      -- sha256 of latest snapshot
    fetched_at     TEXT,                      -- ISO-8601 UTC of latest capture
    snapshot_count INTEGER NOT NULL DEFAULT 0,
    collection_id  TEXT,                      -- set by import
    document_id    TEXT,                      -- set by import
    last_error     TEXT,
    created_at     TEXT NOT NULL,
    created_by     TEXT,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS v5_intake_sources_owner_idx ON v5_intake_sources(owner_id);
CREATE TABLE IF NOT EXISTS v5_intake_snapshots (
    snapshot_id   TEXT PRIMARY KEY,
    source_id     TEXT NOT NULL REFERENCES v5_intake_sources(source_id),
    version       INTEGER NOT NULL,
    content_hash  TEXT NOT NULL,
    bytes         INTEGER NOT NULL,
    rel_path      TEXT NOT NULL,              -- path relative to data_root
    method        TEXT NOT NULL,              -- http_get | file_copy
    content_type  TEXT,
    fetched_at    TEXT NOT NULL,
    meta          TEXT,
    UNIQUE(source_id, version)
);
CREATE INDEX IF NOT EXISTS v5_intake_snapshots_source_idx ON v5_intake_snapshots(source_id);
"""

_SOURCE_COLS = (
    "source_id", "kind", "uri", "name", "owner_id", "visibility", "status",
    "version", "origin_meta", "content_hash", "fetched_at", "snapshot_count",
    "collection_id", "document_id", "last_error", "created_at", "created_by",
    "updated_at",
)


def _utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _row_to_source(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    try:
        d["origin_meta"] = json.loads(d.get("origin_meta") or "{}")
    except (TypeError, json.JSONDecodeError):
        d["origin_meta"] = {}
    return d


def _row_to_snapshot(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    try:
        d["meta"] = json.loads(d.get("meta") or "{}")
    except (TypeError, json.JSONDecodeError):
        d["meta"] = {}
    return d


class IntakeStore:
    """Thread-safe wrapper over ``v5_intake.sqlite3``.

    Connections are opened per call (short-lived) so the store is safe to
    share across the sync/async boundary without a pinned connection.
    """

    def __init__(self, data_root: Path):
        self.data_root = Path(data_root)
        self.path = self.data_root / DB_NAME
        self._init_lock = threading.Lock()
        self._initialized = False

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.data_root.mkdir(parents=True, exist_ok=True)
        conn = connect(self.path, wal=True, check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            if not self._initialized:
                with self._init_lock:
                    if not self._initialized:
                        conn.executescript(_SCHEMA)
                        stamp_schema_version(conn, "v5_intake", SCHEMA_VERSION)
                        conn.commit()
                        self._initialized = True
            with conn:
                yield conn
        finally:
            conn.close()

    # ---- sources ---------------------------------------------------------
    def insert_source(self, record: dict[str, Any]) -> dict[str, Any]:
        cols = ", ".join(_SOURCE_COLS)
        marks = ", ".join(f":{c}" for c in _SOURCE_COLS)
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO v5_intake_sources ({cols}) VALUES ({marks})",  # noqa: S608 - fixed cols
                record)
        return self.get_source(record["source_id"])  # type: ignore[arg-type]

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM v5_intake_sources WHERE source_id=?",
                (source_id,)).fetchone()
        return _row_to_source(row)

    def list_sources(self, owner_id: str | None = None,
                     include_shared: bool = True) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if owner_id is None:
                rows = conn.execute("SELECT * FROM v5_intake_sources").fetchall()
            elif include_shared:
                rows = conn.execute(
                    "SELECT * FROM v5_intake_sources "
                    "WHERE owner_id=? OR visibility='shared' ORDER BY created_at DESC",
                    (owner_id,)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM v5_intake_sources WHERE owner_id=? "
                    "ORDER BY created_at DESC", (owner_id,)).fetchall()
        return [_row_to_source(r) for r in rows if _row_to_source(r)]

    _UPDATABLE = frozenset(_SOURCE_COLS) - {"source_id", "created_at"}

    def update_source(self, source_id: str, **fields: Any) -> dict[str, Any] | None:
        fields = {k: v for k, v in fields.items() if k in self._UPDATABLE}
        if not fields:
            return self.get_source(source_id)
        fields["updated_at"] = _utcnow()
        sets = ", ".join(f"{k}=?" for k in fields)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE v5_intake_sources SET {sets} WHERE source_id=?",  # noqa: S608 - keys whitelisted below
                (*fields.values(), source_id))
        return self.get_source(source_id)

    def find_source_by_document(self, document_id: str) -> dict[str, Any] | None:
        """Latest intake source that imported ``document_id`` (P2-07).

        Used by citation resolution to recover the snapshot ``version`` /
        ``content_hash`` provenance for an indexed knowledge document.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM v5_intake_sources WHERE document_id=? "
                "ORDER BY updated_at DESC LIMIT 1", (document_id,)).fetchone()
        return _row_to_source(row)

    def delete_source(self, source_id: str) -> tuple[dict[str, Any] | None,
                                                    list[dict[str, Any]]]:
        """Remove a source and return its snapshot metadata for file cleanup."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM v5_intake_sources WHERE source_id=?",
                (source_id,)).fetchone()
            if row is None:
                return None, []
            snapshots = conn.execute(
                "SELECT * FROM v5_intake_snapshots WHERE source_id=?",
                (source_id,)).fetchall()
            conn.execute("DELETE FROM v5_intake_snapshots WHERE source_id=?",
                         (source_id,))
            conn.execute("DELETE FROM v5_intake_sources WHERE source_id=?",
                         (source_id,))
        return (_row_to_source(row) or {},
                [s for s in (_row_to_snapshot(r) for r in snapshots) if s])

    # ---- snapshots ---------------------------------------------------------
    def insert_snapshot(self, record: dict[str, Any]) -> dict[str, Any]:
        cols = ("snapshot_id", "source_id", "version", "content_hash", "bytes",
                "rel_path", "method", "content_type", "fetched_at", "meta")
        marks = ", ".join(f":{c}" for c in cols)
        row = dict(record)
        row["meta"] = json.dumps(row.get("meta") or {})
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO v5_intake_snapshots ({', '.join(cols)}) "  # noqa: S608
                f"VALUES ({marks})", row)
        # get_snapshot already returns meta parsed to a dict — wrapping it
        # in _row_to_snapshot again would json.loads() a dict and silently
        # drop meta to {} (pre-existing bug: capture responses lost meta).
        return self.get_snapshot(record["snapshot_id"])  # type: ignore[arg-type]

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM v5_intake_snapshots WHERE snapshot_id=?",
                (snapshot_id,)).fetchone()
        return _row_to_snapshot(row)

    def latest_snapshot(self, source_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM v5_intake_snapshots WHERE source_id=? "
                "ORDER BY version DESC LIMIT 1", (source_id,)).fetchone()
        return _row_to_snapshot(row)

    def list_snapshots(self, source_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM v5_intake_snapshots WHERE source_id=? "
                "ORDER BY version DESC", (source_id,)).fetchall()
        return [s for s in (_row_to_snapshot(r) for r in rows) if s]

    # ---- shared ------------------------------------------------------------
    def new_id(self, prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex[:16]}"
