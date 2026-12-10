"""CommentService — threaded comments on missions/claims/sources/etc.

Comments attach to any ``COMMENTABLE_TYPES`` object and support one level
of explicit threading via ``parent_comment_id`` (replies to replies are
allowed; the tree is built client-side from the flat list).

``@mentions`` are extracted at write time into ``mentions_json`` and fan
out to the Sydney notification service when it is importable and an
``app_state`` was supplied — the hook is best-effort and never breaks the
comment write.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

from ._common import (
    Principal,
    connect,
    new_id,
    now_iso,
    row_to_dict,
    valid_object_type,
)
from ._common import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from .activity import record_activity

log = logging.getLogger(__name__)

COMMENT_JSON_FIELDS: tuple[str, ...] = ("mentions_json",)

MENTION_RE = re.compile(r"@([A-Za-z0-9][A-Za-z0-9_.\-]{0,63})")
MAX_BODY = 8000
MAX_MENTIONS = 20


def extract_mentions(body: str) -> list[str]:
    """Ordered, de-duplicated ``@user`` handles found in ``body``."""
    seen: list[str] = []
    for match in MENTION_RE.finditer(body or ""):
        handle = match.group(1)
        if handle not in seen:
            seen.append(handle)
        if len(seen) >= MAX_MENTIONS:
            break
    return seen


class CommentService:
    """Threaded comments over ``v4_comments``."""

    def __init__(
        self,
        db: sqlite3.Connection | str | Path,
        *,
        app_state: Any = None,
        access_check: Any = None,
    ):
        """``access_check(principal, object_type, object_id, workspace_id)
        -> bool`` is an optional read-gate wired by routers (e.g. backed by
        ``ShareService.resolve_access``). ``None`` means allow — services are
        actor-first and leave object-level authz to the composition layer.
        """
        self._owns_conn = not isinstance(db, sqlite3.Connection)
        self.conn = connect(db)
        self._app_state = app_state
        self._access_check = access_check

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> "CommentService":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- internals -------------------------------------------------------------

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return row_to_dict(row, COMMENT_JSON_FIELDS)

    def _fetch_comment(self, comment_id: str, tenant_id: str) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT * FROM v4_comments WHERE id = ? AND tenant_id = ?",
            (comment_id, tenant_id),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"comment {comment_id!r} not found")
        return row

    def _check_access(
        self,
        principal: Principal,
        object_type: str,
        object_id: str,
        workspace_id: str | None,
    ) -> None:
        if self._access_check is not None:
            allowed = self._access_check(
                principal, object_type, object_id, workspace_id
            )
            if not allowed:
                raise NotFoundError(
                    f"{object_type} {object_id!r} not found"
                )

    def _notify_mentions(
        self,
        *,
        comment_id: str,
        object_type: str,
        object_id: str,
        author_id: str,
        mentions: list[str],
    ) -> None:
        """Best-effort @mention fan-out to sydney notifications.

        Tries ``rama_server.sydney.notifications.service.emit_notification``;
        any failure (missing module, flag off, no app_state) is swallowed —
        notification delivery must never break commenting.
        """
        targets = [m for m in mentions if m != author_id]
        if not targets:
            return
        try:
            from ...sydney.notifications.service import emit_notification
        except Exception:  # noqa: BLE001 - sydney slice may be absent
            log.debug("sydney notifications unavailable; mention stub", exc_info=True)
            return
        for user_id in targets:
            try:
                emit_notification(
                    self._app_state,
                    user_id,
                    "collab.mention",
                    title=f"{author_id} mentioned you",
                    body=f"Comment on {object_type} {object_id}",
                    link=f"#/collab/{object_type}/{object_id}#comment-{comment_id}",
                )
            except Exception:  # noqa: BLE001
                log.debug("mention notification failed for %s", user_id, exc_info=True)

    # -- API ---------------------------------------------------------------------

    def add(
        self,
        principal: Principal,
        *,
        object_type: str,
        object_id: str,
        body: str,
        parent_comment_id: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """Post a comment (optionally a reply via ``parent_comment_id``)."""
        if not valid_object_type(object_type):
            raise ConflictError(f"object_type must be one of the known types")
        body = (body or "").strip()
        if not body:
            raise ConflictError("comment body is required")
        if len(body) > MAX_BODY:
            raise ConflictError(f"comment body exceeds {MAX_BODY} chars")
        self._check_access(principal, object_type, object_id, workspace_id)
        if parent_comment_id is not None:
            parent = self._fetch_comment(parent_comment_id, principal.tenant_id)
            if parent["object_type"] != object_type or parent["object_id"] != object_id:
                raise ConflictError(
                    "parent comment belongs to a different object"
                )
            if parent["deleted_at"] is not None:
                raise ConflictError("cannot reply to a deleted comment")

        mentions = extract_mentions(body)
        now = now_iso()
        comment_id = new_id("cmt")
        self.conn.execute(
            """
            INSERT INTO v4_comments (
                id, tenant_id, workspace_id, object_type, object_id,
                parent_comment_id, author_id, body, mentions_json,
                resolved, created_at, edited_at, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL, NULL)
            """,
            (
                comment_id,
                principal.tenant_id,
                workspace_id,
                object_type,
                object_id,
                parent_comment_id,
                principal.user_id,
                body,
                _dumps_list(mentions),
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
            action="comment.added",
            detail={
                "comment_id": comment_id,
                "parent_comment_id": parent_comment_id,
                "mentions": mentions,
            },
        )
        self.conn.commit()
        self._notify_mentions(
            comment_id=comment_id,
            object_type=object_type,
            object_id=object_id,
            author_id=principal.user_id,
            mentions=mentions,
        )
        return self.get(principal, comment_id)

    def get(self, principal: Principal, comment_id: str) -> dict[str, Any]:
        row = self._fetch_comment(comment_id, principal.tenant_id)
        return self._to_dict(row)

    def list(
        self,
        principal: Principal,
        *,
        object_type: str,
        object_id: str,
        workspace_id: str | None = None,
        include_deleted: bool = False,
        unresolved_only: bool = False,
    ) -> dict[str, Any]:
        """Flat comment list for one object, oldest-first (thread client-side)."""
        self._check_access(principal, object_type, object_id, workspace_id)
        clauses = [
            "tenant_id = ?",
            "object_type = ?",
            "object_id = ?",
        ]
        params: list[Any] = [principal.tenant_id, object_type, object_id]
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        if unresolved_only:
            clauses.append("resolved = 0")
        sql = (
            "SELECT * FROM v4_comments WHERE "
            + " AND ".join(clauses)
            + " ORDER BY created_at ASC, id ASC"
        )
        rows = self.conn.execute(sql, params).fetchall()
        return {"items": [self._to_dict(r) for r in rows]}

    def thread(
        self,
        principal: Principal,
        *,
        object_type: str,
        object_id: str,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """Nested thread view: top-level comments with ``replies`` attached."""
        flat = self.list(
            principal,
            object_type=object_type,
            object_id=object_id,
            workspace_id=workspace_id,
        )["items"]
        by_id = {c["id"]: dict(c, replies=[]) for c in flat}
        roots: list[dict[str, Any]] = []
        for comment in flat:
            node = by_id[comment["id"]]
            parent_id = comment.get("parent_comment_id")
            if parent_id and parent_id in by_id:
                by_id[parent_id]["replies"].append(node)
            else:
                roots.append(node)
        return {"items": roots}

    def edit(
        self,
        principal: Principal,
        comment_id: str,
        *,
        body: str,
    ) -> dict[str, Any]:
        """Edit body; author or tenant admin only. Re-extracts mentions."""
        row = self._fetch_comment(comment_id, principal.tenant_id)
        if row["deleted_at"] is not None:
            raise ConflictError("cannot edit a deleted comment")
        if row["author_id"] != principal.user_id and not principal.is_admin:
            raise ForbiddenError("only the author may edit this comment")
        body = (body or "").strip()
        if not body:
            raise ConflictError("comment body is required")
        if len(body) > MAX_BODY:
            raise ConflictError(f"comment body exceeds {MAX_BODY} chars")
        mentions = extract_mentions(body)
        self.conn.execute(
            "UPDATE v4_comments SET body = ?, mentions_json = ?, edited_at = ? "
            "WHERE id = ?",
            (body, _dumps_list(mentions), now_iso(), comment_id),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=row["workspace_id"],
            object_type=row["object_type"],
            object_id=row["object_id"],
            actor=principal.actor_json(),
            action="comment.edited",
            detail={"comment_id": comment_id},
        )
        self.conn.commit()
        return self.get(principal, comment_id)

    def delete(
        self, principal: Principal, comment_id: str
    ) -> dict[str, Any]:
        """Soft-delete; author or tenant admin only."""
        row = self._fetch_comment(comment_id, principal.tenant_id)
        if row["deleted_at"] is not None:
            raise ConflictError("comment already deleted")
        if row["author_id"] != principal.user_id and not principal.is_admin:
            raise ForbiddenError("only the author may delete this comment")
        self.conn.execute(
            "UPDATE v4_comments SET deleted_at = ? WHERE id = ?",
            (now_iso(), comment_id),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=row["workspace_id"],
            object_type=row["object_type"],
            object_id=row["object_id"],
            actor=principal.actor_json(),
            action="comment.deleted",
            detail={"comment_id": comment_id},
        )
        self.conn.commit()
        return self.get(principal, comment_id)

    def set_resolved(
        self,
        principal: Principal,
        comment_id: str,
        *,
        resolved: bool = True,
    ) -> dict[str, Any]:
        """Mark a top-level comment resolved/unresolved (any writer-ish actor
        who passes the object access check; v1 keeps it permissive)."""
        row = self._fetch_comment(comment_id, principal.tenant_id)
        self._check_access(
            principal, row["object_type"], row["object_id"], row["workspace_id"]
        )
        self.conn.execute(
            "UPDATE v4_comments SET resolved = ?, resolved_by = ?, "
            "resolved_at = ? WHERE id = ?",
            (
                1 if resolved else 0,
                principal.user_id if resolved else None,
                now_iso() if resolved else None,
                comment_id,
            ),
        )
        self.conn.commit()
        record_activity(
            self.conn,
            tenant_id=principal.tenant_id,
            workspace_id=row["workspace_id"],
            object_type=row["object_type"],
            object_id=row["object_id"],
            actor=principal.actor_json(),
            action="comment.resolved" if resolved else "comment.reopened",
            detail={"comment_id": comment_id},
        )
        self.conn.commit()
        return self.get(principal, comment_id)


def _dumps_list(values: list[str]) -> str:
    import json

    return json.dumps(values, ensure_ascii=False)


__all__ = ["CommentService", "extract_mentions", "MENTION_RE"]
