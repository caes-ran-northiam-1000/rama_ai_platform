"""Organization service for Sydney — membership registry (v1).

Phase 4 orgs/teams/roles foundation. Orgs remain a membership registry; org→
project sharing is additive on the project side (``sydney_projects.visibility``
+ ``org_id`` in ``ProjectService``) — this service only answers membership
questions that the workspace layer consults.

Storage: dedicated ``sydney_orgs.sqlite3`` under the app data root, same
pattern as ``ProjectService`` (single connection, additive schema).

Roles: ``owner`` | ``admin`` | ``member``. Exactly one creator-owner per
org at creation; further ``owner`` rows are possible only when an owner
assigns the role (no transfer flow in v1).

v1 limitations (documented, deliberate):
- No ownership transfer: an org owner cannot remove themselves, so the
  org cannot be orphaned. Transfer is deferred.
- No "leave org" endpoint: self-removal is blocked for every role.
- Admins cannot remove or demote owners; only an owner can assign the
  ``owner`` role.
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROLES = ("owner", "admin", "member")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sydney_orgs (
    org_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sydney_org_members (
    org_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
    added_at TEXT NOT NULL,
    PRIMARY KEY (org_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_sydney_org_members_user
ON sydney_org_members(user_id);
CREATE INDEX IF NOT EXISTS idx_sydney_org_members_org
ON sydney_org_members(org_id, role);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_org_id() -> str:
    return f"org_{uuid.uuid4().hex[:16]}"


class OrgService:
    """SQLite-backed organization membership registry."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
        self._connection.execute("PRAGMA busy_timeout=10000")
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(_SCHEMA)
        self._connection.commit()

    # -- internals ------------------------------------------------------------

    def _member_role(self, org_id: str, user_id: str) -> str | None:
        row = self._connection.execute(
            "SELECT role FROM sydney_org_members WHERE org_id=? AND user_id=?",
            (org_id, user_id)).fetchone()
        return row["role"] if row else None

    def _require_member(self, org_id: str, user_id: str) -> str:
        """Return the caller's role; KeyError when not a member (404-safe)."""
        role = self._member_role(org_id, user_id)
        if role is None:
            raise KeyError("organization not found")
        return role

    def _require_admin(self, org_id: str, actor_id: str) -> str:
        """Caller must be an owner/admin member; returns their role."""
        role = self._require_member(org_id, actor_id)
        if role not in ("owner", "admin"):
            raise PermissionError("Requires an owner or admin role.")
        return role

    def _org_row(self, org_id: str) -> sqlite3.Row:
        row = self._connection.execute(
            "SELECT * FROM sydney_orgs WHERE org_id=?", (org_id,)).fetchone()
        if row is None:
            raise KeyError("organization not found")
        return row

    @staticmethod
    def _org_dict(row: sqlite3.Row, role: str | None = None) -> dict[str, Any]:
        out = {
            "org_id": row["org_id"],
            "name": row["name"],
            "owner_id": row["owner_id"],
            "created_at": row["created_at"],
        }
        if role is not None:
            out["role"] = role
        return out

    # -- orgs -----------------------------------------------------------------

    def create_org(self, owner_id: str, name: str) -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise ValueError("Organization name is required.")
        if len(name) > 200:
            raise ValueError("Organization name is too long.")
        org_id = _new_org_id()
        now = utc_now()
        with self._connection:
            self._connection.execute(
                "INSERT INTO sydney_orgs (org_id, name, owner_id, created_at)"
                " VALUES (?,?,?,?)", (org_id, name, owner_id, now))
            self._connection.execute(
                "INSERT INTO sydney_org_members (org_id, user_id, role, added_at)"
                " VALUES (?,?,?,?)", (org_id, owner_id, "owner", now))
        return {**self._org_dict(self._org_row(org_id), role="owner"),
                "members": [{"user_id": owner_id, "role": "owner", "added_at": now}]}

    def list_orgs(self, user_id: str) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            "SELECT o.*, m.role AS my_role FROM sydney_orgs o "
            "JOIN sydney_org_members m ON m.org_id = o.org_id "
            "WHERE m.user_id = ? ORDER BY o.created_at DESC", (user_id,)).fetchall()
        return [self._org_dict(r, role=r["my_role"]) for r in rows]

    def get_org(self, org_id: str, user_id: str) -> dict[str, Any]:
        """Org detail + members. KeyError for missing orgs AND non-members."""
        role = self._require_member(org_id, user_id)
        org = self._org_row(org_id)
        members = [
            {"user_id": r["user_id"], "role": r["role"], "added_at": r["added_at"]}
            for r in self._connection.execute(
                "SELECT user_id, role, added_at FROM sydney_org_members "
                "WHERE org_id=? ORDER BY added_at, user_id", (org_id,)).fetchall()
        ]
        return {**self._org_dict(org, role=role), "members": members}

    # -- members ---------------------------------------------------------------

    def add_member(self, org_id: str, actor_id: str,
                   user_id: str, role: str = "member") -> dict[str, Any]:
        if role not in ROLES:
            raise ValueError(f"Invalid role '{role}'.")
        actor_role = self._require_admin(org_id, actor_id)
        if role == "owner" and actor_role != "owner":
            raise PermissionError("Only an owner can grant the owner role.")
        if self._member_role(org_id, user_id) is not None:
            raise ValueError("User is already a member of this organization.")
        with self._connection:
            self._connection.execute(
                "INSERT INTO sydney_org_members (org_id, user_id, role, added_at)"
                " VALUES (?,?,?,?)", (org_id, user_id, role, utc_now()))
        return {"org_id": org_id, "user_id": user_id, "role": role, "added": True}

    def remove_member(self, org_id: str, actor_id: str, user_id: str) -> dict[str, Any]:
        self._require_member(org_id, actor_id)  # 404 for non-members
        # v1: no leave-org / transfer flow — block ALL self-removal so an org
        # owner cannot orphan the organization. Transfer is deferred.
        if user_id == actor_id:
            raise ValueError(
                "Members cannot remove themselves in v1; ownership transfer "
                "is not implemented yet.")
        actor_role = self._require_admin(org_id, actor_id)
        target_role = self._member_role(org_id, user_id)
        if target_role is None:
            raise KeyError("Member not found.")
        if target_role == "owner" and actor_role != "owner":
            raise PermissionError("Only an owner can remove an owner.")
        org = self._org_row(org_id)
        if user_id == org["owner_id"]:
            # unreachable via self-removal block for the owner, but guard
            # against removing the recorded owner by another owner row.
            raise PermissionError("The organization owner cannot be removed.")
        with self._connection:
            self._connection.execute(
                "DELETE FROM sydney_org_members WHERE org_id=? AND user_id=?",
                (org_id, user_id))
        return {"org_id": org_id, "user_id": user_id, "removed": True}

    # -- org lifecycle ----------------------------------------------------------

    def rename_org(self, org_id: str, actor_id: str, name: str) -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise ValueError("Organization name is required.")
        if len(name) > 200:
            raise ValueError("Organization name is too long.")
        self._require_admin(org_id, actor_id)
        self._org_row(org_id)
        with self._connection:
            self._connection.execute(
                "UPDATE sydney_orgs SET name=? WHERE org_id=?", (name, org_id))
        return self.get_org(org_id, actor_id)

    def delete_org(self, org_id: str, actor_id: str) -> dict[str, Any]:
        role = self._require_member(org_id, actor_id)
        if role != "owner":
            raise PermissionError("Only the organization owner can delete it.")
        self._org_row(org_id)
        with self._connection:
            self._connection.execute(
                "DELETE FROM sydney_org_members WHERE org_id=?", (org_id,))
            self._connection.execute(
                "DELETE FROM sydney_orgs WHERE org_id=?", (org_id,))
        return {"org_id": org_id, "deleted": True}
