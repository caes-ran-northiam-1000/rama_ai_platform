"""Shared plumbing for the v4 collaboration slice.

Owns the additive sqlite schema for ``data/v4_collab.sqlite3``:

- ``v4_workspaces`` / ``v4_workspace_members`` — first-class workspace
  containers with ``owner|admin|editor|viewer`` roles;
- ``v4_share_grants`` — cross-workspace/org/user object shares;
- ``v4_comments`` — threaded comments on missions/claims/sources/documents;
- ``v4_collab_activity`` — per-object collaboration activity feed.

Reuses ``Principal`` and the small helpers from ``v4.missions._common`` so
the whole v4 surface speaks the same actor-first, tenant-scoped dialect.
The exception hierarchy mirrors the missions slice (``CollabError`` base,
``NotFoundError``/``ForbiddenError``/``ConflictError``).
"""
from __future__ import annotations

from ...data_paths import store_path
import sqlite3
from pathlib import Path
from typing import Any

from ... import dbutil
from ..missions._common import (
    Principal,
    decode_cursor,
    dumps,
    encode_cursor,
    loads,
    new_id,
    row_to_dict,
    utcnow,
)

SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS v4_workspaces (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  owner_id TEXT NOT NULL,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  archived_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_workspaces_tenant
  ON v4_workspaces(tenant_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS v4_workspace_members (
  workspace_id TEXT NOT NULL,
  tenant_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  role TEXT NOT NULL,
  added_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_v4_ws_members_user
  ON v4_workspace_members(tenant_id, user_id);
CREATE INDEX IF NOT EXISTS idx_v4_ws_members_ws
  ON v4_workspace_members(workspace_id, role);

CREATE TABLE IF NOT EXISTS v4_share_grants (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  grantee_kind TEXT NOT NULL,
  grantee_id TEXT NOT NULL,
  permission TEXT NOT NULL,
  note TEXT,
  expires_at TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  revoked_at TEXT,
  revoked_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_shares_object
  ON v4_share_grants(tenant_id, object_type, object_id, revoked_at);
CREATE INDEX IF NOT EXISTS idx_v4_shares_grantee
  ON v4_share_grants(tenant_id, grantee_kind, grantee_id, revoked_at);

CREATE TABLE IF NOT EXISTS v4_comments (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  workspace_id TEXT,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  parent_comment_id TEXT,
  author_id TEXT NOT NULL,
  body TEXT NOT NULL,
  mentions_json TEXT NOT NULL DEFAULT '[]',
  resolved INTEGER NOT NULL DEFAULT 0,
  resolved_by TEXT,
  resolved_at TEXT,
  created_at TEXT NOT NULL,
  edited_at TEXT,
  deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_comments_object
  ON v4_comments(tenant_id, object_type, object_id, created_at);
CREATE INDEX IF NOT EXISTS idx_v4_comments_parent
  ON v4_comments(parent_comment_id);

CREATE TABLE IF NOT EXISTS v4_collab_activity (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  workspace_id TEXT,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  actor_id TEXT NOT NULL,
  actor_json TEXT NOT NULL,
  action TEXT NOT NULL,
  detail_json TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_collab_activity_object
  ON v4_collab_activity(tenant_id, object_type, object_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_collab_activity_ws
  ON v4_collab_activity(tenant_id, workspace_id, created_at DESC);
"""

# Workspace roles ordered by privilege. ``owner`` is the workspace creator /
# primary administrator; ``admin`` can manage members and settings;
# ``editor`` can mutate shared objects; ``viewer`` is read-only.
ROLE_RANK: dict[str, int] = {
    "viewer": 0,
    "editor": 1,
    "admin": 2,
    "owner": 3,
}
ROLES = frozenset(ROLE_RANK)

# Share permissions. ``write`` implies ``read``.
PERMISSIONS = frozenset({"read", "write"})
GRANTEE_KINDS = frozenset({"workspace", "org", "user"})

# Object types comments/shares/feeds may attach to. Kept as plain strings so
# new v4 objects (documents, notebooks) plug in without a migration.
COMMENTABLE_TYPES = frozenset(
    {"mission", "claim", "source", "document", "web_source", "report", "decision"}
)


# ---------------------------------------------------------------------------
# Errors (mirror the missions slice naming so routers can map both)
# ---------------------------------------------------------------------------

class CollabError(Exception):
    """Base error for the collaboration slice."""


class NotFoundError(CollabError):
    """Object does not exist or is not visible to the principal."""


class ForbiddenError(CollabError):
    """Principal may see the object but may not perform the mutation."""


class ConflictError(CollabError):
    """State conflict (duplicate membership, already-shared, etc.)."""


class InvalidStateError(CollabError):
    """Operation is not valid in the object's current state."""


# ---------------------------------------------------------------------------
# db helpers
# ---------------------------------------------------------------------------

def default_db_path() -> Path:
    """Canonical collab store: ``<backend>/data/v4_collab.sqlite3``."""
    return store_path(Path(__file__).resolve().parents[3] / "data",
                      "v4", "v4_collab.sqlite3")


def connect(db: sqlite3.Connection | str | Path) -> sqlite3.Connection:
    """Accept an existing connection or a filesystem path; return a Connection."""
    if isinstance(db, sqlite3.Connection):
        conn = db
    else:
        conn = dbutil.connect(str(db), timeout=10, wal=True)
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    dbutil.stamp_schema_version(conn, "v4.collab", SCHEMA_VERSION)
    conn.commit()
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)
    conn.commit()


def now_iso() -> str:
    return utcnow()


def role_at_least(role: str | None, minimum: str) -> bool:
    """True when ``role`` ranks at or above ``minimum`` in ROLE_RANK."""
    if role is None:
        return False
    return ROLE_RANK.get(role, -1) >= ROLE_RANK.get(minimum, 99)


def permission_allows(granted: str | None, required: str) -> bool:
    """``write`` implies ``read``; anything else must match exactly."""
    if granted is None:
        return False
    if required == "read":
        return granted in PERMISSIONS
    return granted == "write"


def is_expired(expires_at: str | None, now: str | None = None) -> bool:
    """ISO-8601 string compare is safe for the utcnow() format we emit."""
    if not expires_at:
        return False
    return expires_at <= (now or utcnow())


def valid_object_type(object_type: str) -> bool:
    return bool(object_type) and object_type in COMMENTABLE_TYPES


# ---------------------------------------------------------------------------
# membership lookups (read-side helpers for other v4 domains — COL-001)
# ---------------------------------------------------------------------------

def member_workspace_ids(db: sqlite3.Connection | str | Path,
                         tenant_id: str, user_id: str) -> set[str]:
    """Workspace ids ``user_id`` belongs to within ``tenant_id``.

    Read-only projection of ``v4_workspace_members`` used to populate
    ``Principal.workspace_ids`` on other v4 surfaces (missions, evidence).
    """
    owns = not isinstance(db, sqlite3.Connection)
    conn = connect(db)
    try:
        rows = conn.execute(
            "SELECT workspace_id FROM v4_workspace_members "
            "WHERE tenant_id = ? AND user_id = ?",
            (tenant_id, user_id),
        ).fetchall()
        return {str(r["workspace_id"]) for r in rows}
    finally:
        if owns:
            conn.close()


def workspace_exists(db: sqlite3.Connection | str | Path,
                     tenant_id: str, workspace_id: str) -> bool:
    """True when ``workspace_id`` is a registered collab workspace."""
    owns = not isinstance(db, sqlite3.Connection)
    conn = connect(db)
    try:
        row = conn.execute(
            "SELECT 1 FROM v4_workspaces WHERE id = ? AND tenant_id = ?",
            (workspace_id, tenant_id),
        ).fetchone()
        return row is not None
    finally:
        if owns:
            conn.close()


def workspace_member_role(db: sqlite3.Connection | str | Path,
                          tenant_id: str, workspace_id: str,
                          user_id: str) -> str | None:
    """Raw stored membership role (``owner|admin|editor|viewer``) or None."""
    owns = not isinstance(db, sqlite3.Connection)
    conn = connect(db)
    try:
        row = conn.execute(
            "SELECT role FROM v4_workspace_members "
            "WHERE workspace_id = ? AND user_id = ? AND tenant_id = ?",
            (workspace_id, user_id, tenant_id),
        ).fetchone()
        return str(row["role"]) if row else None
    finally:
        if owns:
            conn.close()


__all__ = [
    "Principal",
    "SCHEMA_VERSION",
    "DDL",
    "ROLE_RANK",
    "ROLES",
    "PERMISSIONS",
    "GRANTEE_KINDS",
    "COMMENTABLE_TYPES",
    "CollabError",
    "NotFoundError",
    "ForbiddenError",
    "ConflictError",
    "InvalidStateError",
    "default_db_path",
    "connect",
    "ensure_schema",
    "now_iso",
    "role_at_least",
    "permission_allows",
    "is_expired",
    "valid_object_type",
    "member_workspace_ids",
    "workspace_exists",
    "workspace_member_role",
    "new_id",
    "utcnow",
    "dumps",
    "loads",
    "row_to_dict",
    "decode_cursor",
    "encode_cursor",
]
