"""V5 parse provenance store — sidecar sqlite persistence.

ADR-05: service-owned sqlite. This store owns ``v5_parse.sqlite3`` under
``settings.data_root`` (registered in ``v5/storage_manifest.yaml``) and keeps
one row per normalized document: the typed :class:`ProvenanceRecord` plus an
optional JSON payload (e.g. the full NormalizedDocument or a pointer to the
sydney ``parsed.json``).

Idempotent: ``record`` upserts on ``document_id``; reprocessing with a new
parser version creates a new row only when ``document_id`` differs — callers
that version documents should pass a versioned id (blueprint: reprocessing
must not erase prior lineage; use ``relation="reprocessed_from"`` and a new
``source_id``/``document_id`` when lineage matters).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any
from collections.abc import Mapping

from ...dbutil import connect
from .models import ProvenanceRecord, canonical_json
from datetime import UTC

DEFAULT_DB_NAME = "v5_parse.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v5_parse_provenance (
  document_id     TEXT PRIMARY KEY,
  source_id       TEXT NOT NULL,
  content_hash    TEXT NOT NULL,
  sections_hash   TEXT,
  output_hash     TEXT NOT NULL,
  parser_name     TEXT NOT NULL,
  parser_version  TEXT NOT NULL,
  status          TEXT NOT NULL,
  snapshot_version INTEGER,
  kind            TEXT,
  media_type      TEXT,
  page_count      INTEGER,
  block_count     INTEGER,
  warnings        TEXT NOT NULL DEFAULT '[]',
  relation        TEXT NOT NULL DEFAULT 'parsed_from',
  extracted_at    TEXT NOT NULL,
  payload         TEXT,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v5_parse_prov_source
  ON v5_parse_provenance(source_id);
CREATE INDEX IF NOT EXISTS idx_v5_parse_prov_content
  ON v5_parse_provenance(content_hash);
"""


class ProvenanceStore:
    """Thread-safe (RLock) sidecar store for V5 parse provenance."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = connect(self.path, check_same_thread=False,
                             row_factory=sqlite3.Row,
                             wal=True, foreign_keys=False)
        with self._lock:
            self._conn.executescript(_SCHEMA)
            # Additive columns for pre-P2-02 databases — CREATE TABLE IF NOT
            # EXISTS cannot ALTER, so guard with PRAGMA table_info.
            cols = {r[1] for r in self._conn.execute(
                "PRAGMA table_info(v5_parse_provenance)")}
            for col, ddl in (("sections_hash", "TEXT"),
                             ("snapshot_version", "INTEGER")):
                if col not in cols:
                    self._conn.execute(
                        f"ALTER TABLE v5_parse_provenance ADD COLUMN {col} {ddl}")
            self._conn.commit()

    # -- writes ---------------------------------------------------------

    def record(self, document_id: str, provenance: ProvenanceRecord | Mapping[str, Any],
               *, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Upsert the provenance row for ``document_id``.

        ``provenance`` may be a :class:`ProvenanceRecord` or its
        ``model_dump(mode="json")`` dict. ``payload`` is stored verbatim as
        JSON (e.g. ``normalized.model_dump(mode="json")``).
        """
        if isinstance(provenance, ProvenanceRecord):
            prov = provenance.model_dump(mode="json")
        else:
            prov = dict(provenance)
        warnings = prov.get("warnings") or []
        extracted_at = str(prov.get("extracted_at") or "")
        now = _now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO v5_parse_provenance
                  (document_id, source_id, content_hash, sections_hash,
                   output_hash, parser_name, parser_version, status,
                   snapshot_version, kind, media_type,
                   page_count, block_count, warnings, relation,
                   extracted_at, payload, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(document_id) DO UPDATE SET
                  source_id=excluded.source_id,
                  content_hash=excluded.content_hash,
                  sections_hash=excluded.sections_hash,
                  output_hash=excluded.output_hash,
                  parser_name=excluded.parser_name,
                  parser_version=excluded.parser_version,
                  status=excluded.status,
                  snapshot_version=excluded.snapshot_version,
                  kind=excluded.kind,
                  media_type=excluded.media_type,
                  page_count=excluded.page_count,
                  block_count=excluded.block_count,
                  warnings=excluded.warnings,
                  relation=excluded.relation,
                  extracted_at=excluded.extracted_at,
                  payload=excluded.payload,
                  updated_at=excluded.updated_at
                """,
                (
                    document_id,
                    str(prov.get("source_id") or ""),
                    str(prov.get("content_hash") or ""),
                    prov.get("sections_hash"),
                    str(prov.get("output_hash") or ""),
                    str(prov.get("parser_name") or ""),
                    str(prov.get("parser_version") or ""),
                    str(prov.get("status") or ""),
                    prov.get("snapshot_version"),
                    prov.get("kind"),
                    prov.get("media_type"),
                    prov.get("page_count"),
                    prov.get("block_count"),
                    canonical_json(warnings),
                    str(prov.get("relation") or "parsed_from"),
                    extracted_at,
                    canonical_json(payload) if payload is not None else None,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get(document_id)  # type: ignore[return-value]

    # -- reads ----------------------------------------------------------

    def get(self, document_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM v5_parse_provenance WHERE document_id=?",
                (document_id,)).fetchone()
        return self._decode(row) if row else None

    def get_by_source_id(self, source_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM v5_parse_provenance WHERE source_id=? "
                "ORDER BY updated_at DESC", (source_id,)).fetchall()
        return [self._decode(r) for r in rows]

    def get_by_content_hash(self, content_hash: str) -> list[dict[str, Any]]:
        """All documents parsed from identical input bytes (dedup/lineage)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM v5_parse_provenance WHERE content_hash=? "
                "ORDER BY updated_at DESC", (content_hash,)).fetchall()
        return [self._decode(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- internals ------------------------------------------------------

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["warnings"] = json.loads(d.get("warnings") or "[]")
        except (TypeError, json.JSONDecodeError):
            d["warnings"] = []
        payload = d.pop("payload", None)
        if payload:
            try:
                d["payload"] = json.loads(payload)
            except (TypeError, json.JSONDecodeError):
                d["payload"] = payload
        return d


def _now_iso() -> str:
    from datetime import datetime
    return datetime.now(UTC).isoformat()
