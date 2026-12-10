"""Shared plumbing for the v4 document & publication studio.

Reuses ``v4.missions._common`` for the ``Principal`` scope type, id/time
helpers, JSON codecs and domain events; adds the studio's own additive
SQLite schema (``v4_reports``, ``v4_report_files``, ``v4_publications``,
``v4_publication_versions``) on the same ``v4.sqlite3`` store the missions
slice owns (``v4.http.v4_db_path``).
"""
from __future__ import annotations

import sqlite3
from typing import Any

from ... import dbutil
from ..missions import _common as mc

SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS v4_reports (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  workspace_id TEXT,
  owner_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  mission_id TEXT,
  research_id TEXT,
  title TEXT NOT NULL,
  template TEXT NOT NULL,
  report_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'ready',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_reports_tenant_updated
  ON v4_reports(tenant_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_reports_subject
  ON v4_reports(tenant_id, kind, mission_id, research_id);
CREATE INDEX IF NOT EXISTS idx_v4_reports_owner
  ON v4_reports(tenant_id, owner_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS v4_report_files (
  id TEXT PRIMARY KEY,
  report_id TEXT NOT NULL,
  format TEXT NOT NULL,
  path TEXT NOT NULL,
  sha256 TEXT,
  bytes INTEGER,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_report_files_report
  ON v4_report_files(report_id, format);

CREATE TABLE IF NOT EXISTS v4_publications (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  workspace_id TEXT,
  org_id TEXT,
  owner_id TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  title TEXT NOT NULL,
  visibility TEXT NOT NULL DEFAULT 'private',
  status TEXT NOT NULL DEFAULT 'published',
  current_version INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_v4_publications_subject
  ON v4_publications(tenant_id, object_type, object_id)
  WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_v4_publications_owner
  ON v4_publications(tenant_id, owner_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS v4_publication_versions (
  id TEXT PRIMARY KEY,
  publication_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  report_id TEXT,
  title TEXT,
  summary_json TEXT,
  changelog TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(publication_id, version)
);
CREATE INDEX IF NOT EXISTS idx_v4_pub_versions_pub
  ON v4_publication_versions(publication_id, version DESC);
"""

VISIBILITIES = frozenset({"private", "workspace", "org"})
REPORT_FORMATS = frozenset({"markdown", "md", "docx", "pdf"})


# ---------------------------------------------------------------------------
# Errors (subclass the missions hierarchy so v4.http.domain_error maps them)
# ---------------------------------------------------------------------------

class StudioError(mc.MissionError):
    """Base error for the studio slice."""


class ReportNotFoundError(mc.NotFoundError, StudioError):
    pass


class PublicationNotFoundError(mc.NotFoundError, StudioError):
    pass


class UnsupportedFormatError(StudioError):
    pass


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)
    conn.commit()


def connect(db: "sqlite3.Connection | str") -> sqlite3.Connection:
    """Accept a connection or path; returns a Connection with both schemas."""
    if isinstance(db, sqlite3.Connection):
        conn = db
    else:
        conn = dbutil.connect(str(db), timeout=10, wal=True)
    conn.row_factory = sqlite3.Row
    mc.ensure_schema(conn)   # missions tables (same v4.sqlite3 file)
    ensure_schema(conn)
    dbutil.stamp_schema_version(conn, "v4.studio", SCHEMA_VERSION)
    conn.commit()
    return conn


def utcnow() -> str:
    return mc.utcnow()


def new_id(prefix: str) -> str:
    return mc.new_id(prefix)


def dumps(value: Any) -> str | None:
    return mc.dumps(value)


def loads(raw: Any, default: Any) -> Any:
    return mc.loads(raw, default)


def emit_event(conn: sqlite3.Connection, **kwargs: Any) -> str:
    return mc.emit_event(conn, **kwargs)


__all__ = [
    "StudioError",
    "ReportNotFoundError",
    "PublicationNotFoundError",
    "UnsupportedFormatError",
    "VISIBILITIES",
    "REPORT_FORMATS",
    "connect",
    "ensure_schema",
    "utcnow",
    "new_id",
    "dumps",
    "loads",
    "emit_event",
    "Principal",
]

from ..missions._common import Principal  # noqa: E402  (re-export)
