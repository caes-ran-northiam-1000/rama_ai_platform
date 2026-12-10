"""WorkspaceService — first-class collaboration containers.

Workspaces group missions, documents, sources and comments under one
membership boundary (docs/v4 .../09_WORK_AND_COLLABORATION). Roles are
ordered ``owner > admin > editor > viewer``; tenant admins pass every
membership check but still act inside the tenant scope.

Actor-first API: every method takes a ``Principal`` (from
``v4.missions._common``) as its first argument.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from ._common import (
    ROLES,
    Principal,
    connect,
    decode_cursor,
    encode_cursor,
    new_id,
    now_iso,
    role_at_least,
    row_to_dict,
)
from ._common import (
    ConflictError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
)
from .activity import record_activity

WS_JSON_FIELDS: tuple[str, ...] = ()
MEMBER_JSON_FIELDS: tuple[str, ...] = ()

PATCHABLE_WORKSPACE_FIELDS = frozenset({"name", "description", "status"})


class WorkspaceService:
    """CRUD + membership over ``v4_workspaces`` / ``v4_workspace_members``."""

    def __init__(self, db: sqlite3.Connection | str | Path):
        self._owns_conn = not isinstance(db, sqlite3.Connection)
        self.conn = connect(db)

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> "WorkspaceService":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _ws_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return row_to_dict(row, WS_JSON_FIELDS)

    @staticmethod
    def _member_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return row_to_dict(row, MEMBER_JSON_FIELDS)

    def _fetch_workspace(self, workspace_id: str, tenant_id: str) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT * FROM v4_workspaces WHERE id = ? AND tenant_id = ?",
            (workspace_id, tenant_id),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"workspace {workspace_id!r} not found")
        return row

    def _fetch_member_row(
        self, workspace_id: str, user_id: str
    ) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM v4_workspace_members "
            "WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, user_id),
        ).fetchone()

    def member_role(self, principal: Principal, workspace_id: str) -> str | None:
        """Effective role for ``principal`` in ``workspace_id``.

        Tenant admins resolve to ``"owner"`` (platform-level override, still
        tenant-scoped via ``_fetch_workspace``); everyone else gets their
        stored membership role or ``None``.
        """
        if principal.is_admin:
            # Verify the workspace exists in this tenant before granting.
            self._fetch_workspace(workspace_id, principal.tenant_id)
            return "owner"
        row = self._fetch_member_row(workspace_id, principal.user_id)
        return row["role"] if row else None

    def require_role(
        self, principal: Principal, workspace_id: str, minimum: str
    ) -> str:
        """Return the effective role or raise ``ForbiddenError``/``NotFoundError``."""
        ws = self._fetch_workspace(workspace_id, principal.tenant_id)
        if ws["status"] == "archived":
            raise InvalidStateError(f"workspace {workspace_id!r} is archived")
        role = self.member_role(principal, workspace_id)
        if not role_at_least(role, minimum):
            raise ForbiddenError(
                f"requires {minimum!r} role in workspace {workspace_id!r}"
            )
        return role

    def _is_member(self, principal: Principal, workspace_id: str) -> bool:
        return self._fetch_member_row(workspace_id, principal.user_id) is not None

    def _owner_count(self, workspace_id: str) -> int:
        return int(
            self.conn.execute(
                "SELECT COUNT(*) AS n FROM v4_workspace_members "
                "WHERE workspace_id = ? AND role = 'owner'",
                (workspace_id,),
            ).fetchone()["n"]
        )

    def _guard_last_owner(
        self, workspace_id: str, member: sqlite3.Row, action: str
    ) -> None:
        """Block demoting/removing/leaving the sole owner of an active ws."""
        if member["role"] != "owner" or self._owner_count(workspace_id) > 1:
            return
        # Cheap status refetch by id (tenant already validated by callers).
        row = self.conn.execute(
            "SELECT status FROM v4_workspaces WHERE id = ?", (workspace_id,)
        ).fetchone()
        if row and row["status"] == "active":
            raise ConflictError(
                f"cannot {action} the last owner of an active workspace; "
                "transfer ownership or archive the workspace first"
            )

    # -- workspace CRUD --------------------------------------------------------

    def create(
        self,
        principal: Principal,
        *,
        name: str,
        description: str = "",
    ) -> dict[str, Any]:
        """Create a workspace; the creator becomes its ``owner``."""
        name = (name or "").strip()
        if not name:
            raise ConflictError("workspace name is required")
        now = now_iso()
        workspace_id = new_id("wks")
        self.conn.execute(
            """
            INSERT INTO v4_workspaces (
                id, tenant_id, name, description, status, owner_id,
                created_by, created_at, updated_at, archived_at
            ) VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, NULL)
            """,
            (
                workspace_id,
                principal.tenant_id,
                name,
                description or "",
                principal.user_id,
                principal.user_id,
                now,
                now,
            ),
        )
        self.conn.execute(
            """
            INSERT INTO v4_workspace_members (
                workspace_id, tenant_id, user_id, role, added_by,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'owner', ?, ?, ?)
            """,
            (workspace_id, principal.tenant_id, principal.user_id,
             principal.user_id, now, now),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            object_type="workspace",
            object_id=workspace_id,
            actor=principal.actor_json(),
            action="workspace.created",
            detail={"name": name},
        )
        self.conn.commit()
        return self.get(principal, workspace_id)

    def get(self, principal: Principal, workspace_id: str) -> dict[str, Any]:
        """Fetch one workspace; members and tenant admins only."""
        ws = self._fetch_workspace(workspace_id, principal.tenant_id)
        if not principal.is_admin and not self._is_member(principal, workspace_id):
            raise NotFoundError(f"workspace {workspace_id!r} not found")
        data = self._ws_to_dict(ws)
        data["role"] = self.member_role(principal, workspace_id)
        data["member_count"] = self.conn.execute(
            "SELECT COUNT(*) AS n FROM v4_workspace_members WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()["n"]
        return data

    def list(
        self,
        principal: Principal,
        *,
        status: str | None = None,
        cursor: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Workspaces the principal belongs to (admins: whole tenant)."""
        limit = max(1, min(int(limit or 25), 100))
        params: list[Any] = []
        if principal.is_admin:
            sql = "SELECT w.* FROM v4_workspaces w WHERE w.tenant_id = ?"
            params.append(principal.tenant_id)
        else:
            sql = (
                "SELECT w.* FROM v4_workspaces w "
                "JOIN v4_workspace_members m "
                "  ON m.workspace_id = w.id AND m.user_id = ? "
                "WHERE w.tenant_id = ?"
            )
            params.extend([principal.user_id, principal.tenant_id])
        if status is not None:
            sql += " AND w.status = ?"
            params.append(status)
        key = decode_cursor(cursor)
        if key is not None:
            updated_at, object_id = key
            sql += " AND (w.updated_at < ? OR (w.updated_at = ? AND w.id < ?))"
            params.extend([updated_at, updated_at, object_id])
        sql += " ORDER BY w.updated_at DESC, w.id DESC LIMIT ?"
        params.append(limit + 1)
        rows = self.conn.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = [self._ws_to_dict(r) for r in rows]
        next_cursor = None
        if has_more and rows:
            last = rows[-1]
            next_cursor = encode_cursor(last["updated_at"], last["id"])
        return {"items": items, "next_cursor": next_cursor, "limit": limit}

    def update(
        self,
        principal: Principal,
        workspace_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Patch name/description/status; ``admin``+ required."""
        self.require_role(principal, workspace_id, "admin")
        if status is not None and status not in ("active", "archived"):
            raise ConflictError(f"unknown status {status!r}")
        sets: list[str] = []
        params: list[Any] = []
        for key, value in (
            ("name", name),
            ("description", description),
            ("status", status),
        ):
            if value is None:
                continue
            value = value.strip() if isinstance(value, str) else value
            sets.append(f"{key} = ?")
            params.append(value)
            if key == "status" and value == "archived":
                sets.append("archived_at = ?")
                params.append(now_iso())
        if not sets:
            raise ConflictError("no fields to update")
        sets.append("updated_at = ?")
        params.append(now_iso())
        params.append(workspace_id)
        self.conn.execute(
            f"UPDATE v4_workspaces SET {', '.join(sets)} WHERE id = ?",
            params,
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            object_type="workspace",
            object_id=workspace_id,
            actor=principal.actor_json(),
            action="workspace.updated",
            detail={
                "fields": sorted(
                    k for k, v in
                    (("name", name), ("description", description), ("status", status))
                    if v is not None
                )
            },
        )
        self.conn.commit()
        return self.get(principal, workspace_id)

    # -- membership --------------------------------------------------------------

    def join(self, principal: Principal, workspace_id: str) -> dict[str, Any]:
        """Self-join an active workspace as ``viewer``; idempotent."""
        ws = self._fetch_workspace(workspace_id, principal.tenant_id)
        if ws["status"] == "archived":
            raise InvalidStateError(f"workspace {workspace_id!r} is archived")
        existing = self._fetch_member_row(workspace_id, principal.user_id)
        if existing is not None:
            return self._member_to_dict(existing)
        now = now_iso()
        self.conn.execute(
            """
            INSERT INTO v4_workspace_members (
                workspace_id, tenant_id, user_id, role, added_by,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'viewer', ?, ?, ?)
            """,
            (workspace_id, principal.tenant_id, principal.user_id,
             principal.user_id, now, now),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            object_type="workspace",
            object_id=workspace_id,
            actor=principal.actor_json(),
            action="workspace.member.joined",
            detail={"user_id": principal.user_id, "role": "viewer"},
        )
        self.conn.commit()
        return self._member_to_dict(
            self._fetch_member_row(workspace_id, principal.user_id)
        )

    def leave(self, principal: Principal, workspace_id: str) -> None:
        """Remove self; the last owner cannot leave an active workspace."""
        ws = self._fetch_workspace(workspace_id, principal.tenant_id)
        member = self._fetch_member_row(workspace_id, principal.user_id)
        if member is None:
            raise NotFoundError(
                f"user {principal.user_id!r} is not a member of {workspace_id!r}"
            )
        self._guard_last_owner(workspace_id, member, "leave")
        self.conn.execute(
            "DELETE FROM v4_workspace_members "
            "WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, principal.user_id),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            object_type="workspace",
            object_id=workspace_id,
            actor=principal.actor_json(),
            action="workspace.member.left",
            detail={"user_id": principal.user_id},
        )
        self.conn.commit()

    def add_member(
        self,
        principal: Principal,
        workspace_id: str,
        user_id: str,
        *,
        role: str = "viewer",
    ) -> dict[str, Any]:
        """Add a member (or re-role an existing one); ``admin``+ required."""
        self.require_role(principal, workspace_id, "admin")
        if role not in ROLES:
            raise ConflictError(f"unknown role {role!r}")
        existing = self._fetch_member_row(workspace_id, user_id)
        if existing is not None:
            return self.update_member_role(
                principal, workspace_id, user_id, role=role
            )
        now = now_iso()
        self.conn.execute(
            """
            INSERT INTO v4_workspace_members (
                workspace_id, tenant_id, user_id, role, added_by,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (workspace_id, principal.tenant_id, user_id,
             role, principal.user_id, now, now),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            object_type="workspace",
            object_id=workspace_id,
            actor=principal.actor_json(),
            action="workspace.member.added",
            detail={"user_id": user_id, "role": role},
        )
        self.conn.commit()
        return self._member_to_dict(
            self._fetch_member_row(workspace_id, user_id)
        )

    def update_member_role(
        self,
        principal: Principal,
        workspace_id: str,
        user_id: str,
        *,
        role: str,
    ) -> dict[str, Any]:
        """Change a member's role; requires ``admin``+. Last-owner guard."""
        self.require_role(principal, workspace_id, "admin")
        if role not in ROLES:
            raise ConflictError(f"unknown role {role!r}")
        member = self._fetch_member_row(workspace_id, user_id)
        if member is None:
            raise NotFoundError(
                f"user {user_id!r} is not a member of {workspace_id!r}"
            )
        if member["role"] == "owner" and role != "owner":
            self._guard_last_owner(workspace_id, member, "demote")
        now = now_iso()
        self.conn.execute(
            "UPDATE v4_workspace_members SET role = ?, updated_at = ? "
            "WHERE workspace_id = ? AND user_id = ?",
            (role, now, workspace_id, user_id),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            object_type="workspace",
            object_id=workspace_id,
            actor=principal.actor_json(),
            action="workspace.member.role_changed",
            detail={"user_id": user_id, "from": member["role"], "to": role},
        )
        self.conn.commit()
        return self._member_to_dict(
            self._fetch_member_row(workspace_id, user_id)
        )

    def remove_member(
        self, principal: Principal, workspace_id: str, user_id: str
    ) -> None:
        """Remove a member; requires ``admin``+. Last-owner guard applies."""
        self.require_role(principal, workspace_id, "admin")
        member = self._fetch_member_row(workspace_id, user_id)
        if member is None:
            raise NotFoundError(
                f"user {user_id!r} is not a member of {workspace_id!r}"
            )
        self._guard_last_owner(workspace_id, member, "remove")
        self.conn.execute(
            "DELETE FROM v4_workspace_members "
            "WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, user_id),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            object_type="workspace",
            object_id=workspace_id,
            actor=principal.actor_json(),
            action="workspace.member.removed",
            detail={"user_id": user_id, "role": member["role"]},
        )
        self.conn.commit()

    def members(
        self, principal: Principal, workspace_id: str
    ) -> dict[str, Any]:
        """List members; any member (or tenant admin) may read."""
        self.require_role(principal, workspace_id, "viewer")
        rows = self.conn.execute(
            "SELECT * FROM v4_workspace_members WHERE workspace_id = ? "
            "ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 "
            "WHEN 'editor' THEN 2 ELSE 3 END, user_id",
            (workspace_id,),
        ).fetchall()
        return {"items": [self._member_to_dict(r) for r in rows]}


__all__ = [
    "WorkspaceService",
    "PATCHABLE_WORKSPACE_FIELDS",
]
