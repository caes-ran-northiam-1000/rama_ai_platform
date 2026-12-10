"""SourceVersionTracker — version snapshots + retention rights for sources.

Two responsibilities from the master-v4 data/knowledge direction:

1. **Version snapshots** — every captured source state is stored with its
   ``content_hash``; re-capturing identical content resolves to the existing
   version (``changed=False``), new content appends a new version row so the
   history is never rewritten. Column shape mirrors the canonical
   ``v4_source_versions`` table in ``platform_db`` so ids can be referenced
   interchangeably.

2. **Retention metadata** — license, attribution, terms and an OWIS-style
   rights split describing what the platform may do with the content:
   ``discover_link | transient | cache | persist | redistribute | train``.
   Per AUTHORIZATION_RETENTION_COPYRIGHT.md: distinguish permission to
   analyze from permission to reproduce/redistribute, and never infer a
   license from public accessibility — unknown rights stay ``None``, not a
   guessed permissive default.

Storage shares the evidence package's dedicated SQLite file
(``data/v4_evidence.sqlite3`` by default) in tables ``v4_source_snapshots``
and ``v4_source_rights`` — additive ``CREATE TABLE IF NOT EXISTS`` only.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from ... import dbutil
from ._common import content_hash, default_db_path, dumps, loads, utcnow_iso

# OWIS rights split — what the platform may do with captured content.
RIGHTS_USES = (
    "discover_link",   # discover and link to the source
    "transient",       # hold content transiently for a single request
    "cache",           # cache content for reuse within a bounded window
    "persist",         # persist content in durable storage
    "redistribute",    # republish / export the content to others
    "train",           # use content for model training/fine-tuning
)

RIGHTS_USES_FROZEN = frozenset(RIGHTS_USES)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_source_snapshots (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    content_hash TEXT,
    version_number INTEGER NOT NULL,
    version_label TEXT,
    captured_at TEXT NOT NULL,
    published_at TEXT,
    storage_ref TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE (source_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_v4snap_source
    ON v4_source_snapshots(source_id, version_number);
CREATE INDEX IF NOT EXISTS idx_v4snap_hash
    ON v4_source_snapshots(content_hash);
CREATE INDEX IF NOT EXISTS idx_v4snap_captured
    ON v4_source_snapshots(captured_at);

CREATE TABLE IF NOT EXISTS v4_source_rights (
    source_id TEXT PRIMARY KEY,
    license TEXT,
    attribution TEXT,
    terms TEXT,
    allowed_uses_json TEXT NOT NULL DEFAULT '{}',
    notes TEXT,
    updated_at TEXT NOT NULL
);
"""


class SourceVersionTracker:
    """Snapshot + rights service over ``v4_source_snapshots`` /
    ``v4_source_rights`` in the evidence SQLite file.

    Parameters
    ----------
    path:
        SQLite file path. ``None`` resolves via
        :func:`_common.default_db_path`.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = dbutil.open_store(
            self.path, store="v4.evidence.versions", schema_version=1,
            check_same_thread=False, row_factory=sqlite3.Row, wal=True)
        self._connection.executescript(_SCHEMA)
        self._connection.commit()

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    # -- snapshots ---------------------------------------------------------------

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["metadata"] = loads(d.pop("metadata_json"), {})
        return d

    def _latest(self, source_id: str) -> dict[str, Any] | None:
        row = self._connection.execute(
            "SELECT * FROM v4_source_snapshots WHERE source_id = ? "
            "ORDER BY version_number DESC LIMIT 1",
            (source_id,),
        ).fetchone()
        return self._decode(row) if row else None

    def latest_version(self, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._latest(source_id)

    def get_version(self, version_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM v4_source_snapshots WHERE id = ?",
                (version_id,),
            ).fetchone()
        return self._decode(row) if row else None

    def list_versions(
        self, source_id: str, *, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM v4_source_snapshots WHERE source_id = ? "
                "ORDER BY version_number ASC LIMIT ?",
                (source_id, max(1, min(int(limit), 2000))),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def find_by_hash(self, content_hash_value: str) -> list[dict[str, Any]]:
        """All snapshots carrying a given content hash (mirror/lineage aid)."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM v4_source_snapshots WHERE content_hash = ? "
                "ORDER BY captured_at ASC",
                (content_hash_value,),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def snapshot(
        self,
        source_id: str,
        content: str | bytes | None = None,
        *,
        content_hash_value: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        version_label: str | None = None,
        published_at: str | None = None,
        storage_ref: str | None = None,
        captured_at: str | None = None,
    ) -> dict[str, Any]:
        """Record a source capture; detect content-hash changes.

        ``content`` is hashed with SHA-256 when given; alternatively pass a
        precomputed ``content_hash_value`` (e.g. from OWIS ``content_hash``).
        If the hash matches the latest snapshot the existing version is
        returned with ``"changed": False`` — snapshots are immutable.

        Returns ``{"version": <row>, "changed": bool, "previous": <row|None>}``.
        """
        if not source_id:
            raise ValueError("source_id is required")
        if content is not None and content_hash_value is not None:
            raise ValueError("pass content or content_hash_value, not both")
        if content is not None:
            chash = content_hash(content)
        elif content_hash_value:
            chash = str(content_hash_value)
        else:
            chash = None

        with self._lock:
            latest = self._latest(source_id)
            if latest is not None and chash is not None \
                    and latest["content_hash"] == chash:
                return {
                    "version": latest,
                    "changed": False,
                    "previous": latest,
                }

            version_number = (latest["version_number"] + 1) if latest else 1
            version_id = uuid.uuid4().hex
            now = utcnow_iso()
            self._connection.execute(
                """
                INSERT INTO v4_source_snapshots
                (id, source_id, content_hash, version_number, version_label,
                 captured_at, published_at, storage_ref, metadata_json,
                 created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id, source_id, chash, version_number,
                    version_label, captured_at or now, published_at,
                    storage_ref, dumps(dict(metadata or {})), now,
                ),
            )
            self._connection.commit()
            row = self._connection.execute(
                "SELECT * FROM v4_source_snapshots WHERE id = ?",
                (version_id,),
            ).fetchone()
        return {
            "version": self._decode(row),
            "changed": True,
            "previous": latest,
        }

    def check_for_update(
        self, source_id: str, content: str | bytes
    ) -> dict[str, Any]:
        """Hash-only change probe — ``{"changed", "latest", "new_hash"}``.

        Does not write a snapshot; use :meth:`snapshot` to record one.
        """
        latest = self.latest_version(source_id)
        new_hash = content_hash(content)
        changed = latest is None or latest.get("content_hash") != new_hash
        return {"changed": changed, "latest": latest, "new_hash": new_hash}

    # -- rights / retention ---------------------------------------------------------

    def record_rights(
        self,
        source_id: str,
        *,
        license: str | None = None,
        attribution: str | None = None,
        terms: str | None = None,
        allowed_uses: Mapping[str, bool] | Iterable[str] | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Upsert retention rights for a source.

        ``allowed_uses`` accepts either a mapping ``{"persist": True,
        "train": False, ...}`` or an iterable of permitted use names.
        Unknown use names raise ``ValueError``; omitted uses default to
        ``False`` (deny-by-default — never infer permission).
        """
        if not source_id:
            raise ValueError("source_id is required")
        uses: dict[str, bool] = {name: False for name in RIGHTS_USES}
        if allowed_uses is not None:
            if isinstance(allowed_uses, Mapping):
                for key, value in allowed_uses.items():
                    if key not in RIGHTS_USES_FROZEN:
                        raise ValueError(
                            f"unknown allowed_use {key!r}; "
                            f"expected subset of {list(RIGHTS_USES)}")
                    uses[key] = bool(value)
            else:
                for key in allowed_uses:
                    if key not in RIGHTS_USES_FROZEN:
                        raise ValueError(
                            f"unknown allowed_use {key!r}; "
                            f"expected subset of {list(RIGHTS_USES)}")
                    uses[key] = True
        now = utcnow_iso()
        with self._lock:
            self._connection.execute(
                """
                INSERT INTO v4_source_rights
                (source_id, license, attribution, terms, allowed_uses_json,
                 notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    license=excluded.license,
                    attribution=excluded.attribution,
                    terms=excluded.terms,
                    allowed_uses_json=excluded.allowed_uses_json,
                    notes=excluded.notes,
                    updated_at=excluded.updated_at
                """,
                (source_id, license, attribution, terms, dumps(uses),
                 notes, now),
            )
            self._connection.commit()
        return self.get_rights(source_id)

    def get_rights(self, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM v4_source_rights WHERE source_id = ?",
                (source_id,),
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["allowed_uses"] = loads(d.pop("allowed_uses_json"), {})
        return d

    def permits(self, source_id: str, use: str) -> bool:
        """Whether ``use`` (one of :data:`RIGHTS_USES`) is allowed.

        Missing rights metadata or an unrecorded use both resolve to
        ``False`` — the safe default.
        """
        if use not in RIGHTS_USES_FROZEN:
            raise ValueError(
                f"use must be one of {list(RIGHTS_USES)}")
        rights = self.get_rights(source_id)
        if rights is None:
            return False
        return bool(rights["allowed_uses"].get(use, False))
