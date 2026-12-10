"""ShareService — cross-workspace/org/user object sharing.

A *share grant* gives a grantee (a workspace, an org, or a single user)
``read`` or ``write`` access to one object (mission, claim, source,
document, web_source, report, decision). ``resolve_access`` computes the
effective access as the union of:

- **owned** — ``owner_id`` matches the principal (callers pass the object's
  owner when known; tenant admins always pass);
- **workspace** — the object's ``workspace_id`` where the principal holds a
  membership role (viewer→read, editor+→write);
- **shared** — an active, unexpired grant matching the principal directly,
  via a workspace they belong to, or via an org they belong to
  (``org_member_lookup`` hook — wire the sydney org registry in routers);
- **org-visible** — when ``org_id`` is supplied and the principal is an org
  member, org-scoped objects are readable.

Sharing defaults to private: nothing is visible unless one of the above
holds. ``share()`` requires the actor to already hold *write* access.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
from collections.abc import Callable

from ._common import (
    GRANTEE_KINDS,
    PERMISSIONS,
    Principal,
    connect,
    decode_cursor,
    encode_cursor,
    is_expired,
    new_id,
    now_iso,
    permission_allows,
    role_at_least,
    row_to_dict,
    valid_object_type,
)
from ._common import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from .activity import record_activity
from .workspace import WorkspaceService

SHARE_JSON_FIELDS: tuple[str, ...] = ()


class ShareService:
    """Grant management + effective-access resolution over ``v4_share_grants``."""

    def __init__(
        self,
        db: sqlite3.Connection | str | Path,
        *,
        workspace_service: WorkspaceService | None = None,
        org_member_lookup: Callable[[str, str], bool] | None = None,
    ):
        self._owns_conn = not isinstance(db, sqlite3.Connection)
        self.conn = connect(db)
        self._workspaces = workspace_service or WorkspaceService(self.conn)
        # ``org_member_lookup(org_id, user_id) -> bool``; default denies.
        self._org_member_lookup = org_member_lookup or (lambda org_id, user_id: False)

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> ShareService:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return row_to_dict(row, SHARE_JSON_FIELDS)

    # -- grant CRUD ---------------------------------------------------------

    def _fetch_grant(self, grant_id: str, tenant_id: str) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT * FROM v4_share_grants WHERE id = ? AND tenant_id = ?",
            (grant_id, tenant_id),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"share grant {grant_id!r} not found")
        return row

    def share(
        self,
        principal: Principal,
        *,
        object_type: str,
        object_id: str,
        grantee_kind: str,
        grantee_id: str,
        permission: str = "read",
        expires_at: str | None = None,
        workspace_id: str | None = None,
        owner_id: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Create a share grant. Requires write access on the object."""
        if not valid_object_type(object_type):
            raise ConflictError("object_type must be one of the known types")
        if grantee_kind not in GRANTEE_KINDS:
            raise ConflictError(f"grantee_kind must be one of {sorted(GRANTEE_KINDS)}")
        if permission not in PERMISSIONS:
            raise ConflictError(f"permission must be one of {sorted(PERMISSIONS)}")
        if not object_id or not grantee_id:
            raise ConflictError("object_id and grantee_id are required")
        self._validate_grantee(principal, grantee_kind, grantee_id)

        access = self.resolve_access(
            principal,
            object_type,
            object_id,
            owner_id=owner_id,
            workspace_id=workspace_id,
        )
        if not access["write"]:
            raise ForbiddenError(
                f"cannot share {object_type} {object_id!r}: write access required"
            )

        now = now_iso()
        grant_id = new_id("shr")
        self.conn.execute(
            """
            INSERT INTO v4_share_grants (
                id, tenant_id, object_type, object_id, grantee_kind,
                grantee_id, permission, note, expires_at, created_by,
                created_at, revoked_at, revoked_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)
            """,
            (
                grant_id,
                principal.tenant_id,
                object_type,
                object_id,
                grantee_kind,
                grantee_id,
                permission,
                note,
                expires_at,
                principal.user_id,
                now,
            ),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            object_type=object_type,
            object_id=object_id,
            actor=principal.actor_json(),
            action="share.granted",
            detail={
                "grant_id": grant_id,
                "grantee_kind": grantee_kind,
                "grantee_id": grantee_id,
                "permission": permission,
            },
        )
        self.conn.commit()
        return self.get_grant(principal, grant_id)

    def get_grant(self, principal: Principal, grant_id: str) -> dict[str, Any]:
        row = self._fetch_grant(grant_id, principal.tenant_id)
        # Grant rows are visible to their creator, tenant admins, and anyone
        # who can already read the underlying object.
        if (
            not principal.is_admin
            and row["created_by"] != principal.user_id
            and not self._grantee_matches(row, principal)
        ):
            raise NotFoundError(f"share grant {grant_id!r} not found")
        return self._to_dict(row)

    def list_grants(
        self,
        principal: Principal,
        *,
        object_type: str | None = None,
        object_id: str | None = None,
        grantee_kind: str | None = None,
        grantee_id: str | None = None,
        include_revoked: bool = False,
        cursor: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Grants the principal created or received (admins: all tenant)."""
        limit = max(1, min(int(limit or 25), 100))
        params: list[Any] = [principal.tenant_id]
        clauses = ["tenant_id = ?"]
        if not principal.is_admin:
            clauses.append(
                "(created_by = ? OR (grantee_kind = 'user' AND grantee_id = ?) "
                "OR (grantee_kind = 'workspace' AND grantee_id IN "
                "(SELECT workspace_id FROM v4_workspace_members "
                " WHERE tenant_id = ? AND user_id = ?)))"
            )
            params.extend(
                [principal.user_id, principal.user_id,
                 principal.tenant_id, principal.user_id]
            )
        if not include_revoked:
            clauses.append("revoked_at IS NULL")
        if object_type is not None:
            clauses.append("object_type = ?")
            params.append(object_type)
        if object_id is not None:
            clauses.append("object_id = ?")
            params.append(object_id)
        if grantee_kind is not None:
            clauses.append("grantee_kind = ?")
            params.append(grantee_kind)
        if grantee_id is not None:
            clauses.append("grantee_id = ?")
            params.append(grantee_id)
        sql = "SELECT * FROM v4_share_grants WHERE " + " AND ".join(clauses)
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

    def revoke(
        self,
        principal: Principal,
        grant_id: str,
        *,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Revoke a grant; creator, tenant admin, or object write-access."""
        row = self._fetch_grant(grant_id, principal.tenant_id)
        if row["revoked_at"] is not None:
            raise ConflictError(f"share grant {grant_id!r} already revoked")
        allowed = (
            principal.is_admin
            or row["created_by"] == principal.user_id
            or self.resolve_access(
                principal, row["object_type"], row["object_id"],
                workspace_id=None,
            )["write"]
        )
        if not allowed:
            raise ForbiddenError("cannot revoke this share grant")
        now = now_iso()
        self.conn.execute(
            "UPDATE v4_share_grants SET revoked_at = ?, revoked_by = ? "
            "WHERE id = ?",
            (now, principal.user_id, grant_id),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            object_type=row["object_type"],
            object_id=row["object_id"],
            actor=principal.actor_json(),
            action="share.revoked",
            detail={"grant_id": grant_id, "reason": reason},
        )
        self.conn.commit()
        return self.get_grant(principal, grant_id)

    # -- effective access -----------------------------------------------------

    def _grantee_matches(self, grant: sqlite3.Row, principal: Principal) -> bool:
        """True when an *active* grant row applies to this principal."""
        if grant["revoked_at"] is not None:
            return False
        if is_expired(grant["expires_at"]):
            return False
        kind, gid = grant["grantee_kind"], grant["grantee_id"]
        if kind == "user":
            return gid == principal.user_id
        if kind == "workspace":
            return self._workspaces.member_role(principal, gid) is not None
        if kind == "org":
            return bool(self._org_member_lookup(gid, principal.user_id))
        return False

    def _active_grants_for(
        self, principal: Principal, object_type: str, object_id: str
    ) -> list[sqlite3.Row]:
        rows = self.conn.execute(
            "SELECT * FROM v4_share_grants "
            "WHERE tenant_id = ? AND object_type = ? AND object_id = ? "
            "AND revoked_at IS NULL",
            (principal.tenant_id, object_type, object_id),
        ).fetchall()
        return [r for r in rows if self._grantee_matches(r, principal)]

    def resolve_access(
        self,
        principal: Principal,
        object_type: str,
        object_id: str,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
        org_id: str | None = None,
    ) -> dict[str, Any]:
        """Effective ``{read, write, sources}`` for one object.

        ``sources`` lists which rule granted each capability — useful for
        "shared via …" UI hints and for tests.
        """
        read_sources: list[str] = []
        write_sources: list[str] = []

        if principal.is_admin:
            read_sources.append("admin")
            write_sources.append("admin")

        if owner_id is not None and owner_id == principal.user_id:
            read_sources.append("owner")
            write_sources.append("owner")

        ws_role = None
        if workspace_id:
            try:
                ws_role = self._workspaces.member_role(principal, workspace_id)
            except Exception:
                ws_role = None
            if ws_role is not None:
                read_sources.append(f"workspace:{workspace_id}:{ws_role}")
                if role_at_least(ws_role, "editor"):
                    write_sources.append(f"workspace:{workspace_id}:{ws_role}")

        if org_id and self._org_member_lookup(org_id, principal.user_id):
            read_sources.append(f"org:{org_id}")

        for grant in self._active_grants_for(principal, object_type, object_id):
            label = f"share:{grant['id']}"
            if permission_allows(grant["permission"], "read"):
                read_sources.append(label)
            if permission_allows(grant["permission"], "write"):
                write_sources.append(label)

        return {
            "read": bool(read_sources),
            "write": bool(write_sources),
            "sources": {
                "read": read_sources,
                "write": write_sources,
            },
        }

    # -- internals -------------------------------------------------------------

    def _validate_grantee(
        self, principal: Principal, grantee_kind: str, grantee_id: str
    ) -> None:
        if grantee_kind == "workspace":
            # Must be a real workspace in this tenant (404 otherwise).
            self._workspaces.get(principal, grantee_id)
        elif grantee_kind == "org":
            # Orgs live in the sydney registry; when a lookup is wired we can
            # only sanity-check membership-style ids, not existence — skip.
            pass
        elif grantee_kind == "user":
            if grantee_id == principal.user_id:
                raise ConflictError("cannot share an object with yourself")


__all__ = ["ShareService"]
