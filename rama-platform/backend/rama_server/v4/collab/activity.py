"""Collaboration activity feed — per-object audit trail.

Every mutation in the collab slice (workspace membership changes, share
grants/revokes, comments, resolves) appends a row to ``v4_collab_activity``.
``feed`` reads it back scoped to what the principal may see:

- tenant admins see everything in the tenant;
- members see rows bound to workspaces they belong to;
- unscoped rows (``workspace_id IS NULL``) are visible to their actor only.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from ._common import (
    Principal,
    connect,
    decode_cursor,
    dumps,
    encode_cursor,
    loads,
    new_id,
    row_to_dict,
    utcnow,
)

ACTIVITY_JSON_FIELDS = ("actor_json", "detail_json")


def record_activity(
    conn: sqlite3.Connection,
    *,
    tenant_id: str,
    object_type: str,
    object_id: str,
    actor: dict[str, Any],
    action: str,
    detail: dict[str, Any] | None = None,
    workspace_id: str | None = None,
) -> str:
    """Append one activity row; returns its id. Used by sibling services."""
    activity_id = new_id("act")
    conn.execute(
        """
        INSERT INTO v4_collab_activity (
            id, tenant_id, workspace_id, object_type, object_id,
            actor_id, actor_json, action, detail_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            activity_id,
            tenant_id,
            workspace_id,
            object_type,
            object_id,
            str(actor.get("user_id") or actor.get("id") or ""),
            dumps(actor) or "{}",
            action,
            dumps(detail or {}),
            utcnow(),
        ),
    )
    return activity_id


class ActivityService:
    """Read side of the collab activity feed."""

    def __init__(self, db: sqlite3.Connection | str | Path):
        self._owns_conn = not isinstance(db, sqlite3.Connection)
        self.conn = connect(db)

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> "ActivityService":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @staticmethod
    def _visibility_clause(principal: Principal, params: list[Any]) -> str:
        clauses = ["tenant_id = ?"]
        params.append(principal.tenant_id)
        if principal.is_admin:
            return " AND ".join(clauses)
        inner = [
            "actor_id = ?",
            "workspace_id IN (SELECT workspace_id FROM v4_workspace_members "
            "WHERE tenant_id = ? AND user_id = ?)",
        ]
        params.extend([principal.user_id, principal.tenant_id, principal.user_id])
        clauses.append("(" + " OR ".join(inner) + ")")
        return " AND ".join(clauses)

    def feed(
        self,
        principal: Principal,
        *,
        object_type: str | None = None,
        object_id: str | None = None,
        workspace_id: str | None = None,
        actor_id: str | None = None,
        action: str | None = None,
        cursor: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Keyset-paginated activity feed, newest first."""
        limit = max(1, min(int(limit or 25), 100))
        params: list[Any] = []
        clause = self._visibility_clause(principal, params)
        sql = f"SELECT * FROM v4_collab_activity WHERE {clause}"

        if object_type is not None:
            sql += " AND object_type = ?"
            params.append(object_type)
        if object_id is not None:
            sql += " AND object_id = ?"
            params.append(object_id)
        if workspace_id is not None:
            sql += " AND workspace_id = ?"
            params.append(workspace_id)
        if actor_id is not None:
            sql += " AND actor_id = ?"
            params.append(actor_id)
        if action is not None:
            sql += " AND action = ?"
            params.append(action)

        key = decode_cursor(cursor)
        if key is not None:
            created_at, object_key = key
            sql += " AND (created_at < ? OR (created_at = ? AND id < ?))"
            params.extend([created_at, created_at, object_key])

        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(limit + 1)

        rows = self.conn.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = [self._to_dict(r) for r in rows]
        next_cursor = None
        if has_more and rows:
            last = rows[-1]
            next_cursor = encode_cursor(last["created_at"], last["id"])
        return {"items": items, "next_cursor": next_cursor, "limit": limit}

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return row_to_dict(row, ACTIVITY_JSON_FIELDS)


__all__ = ["ActivityService", "record_activity"]
