"""SQLite-backed in-app notification store for Sydney (v1).

Schema (``sydney_notifications.sqlite3`` under the app data root)::

    notifications(id, user_id, kind, title, body, link, read_at, created_at)
    INDEX (user_id, read_at)

All reads are strictly scoped by ``user_id`` — there is no cross-user
listing path. Timestamps are ISO-8601 UTC strings, matching the orgs
service convention.
"""
from __future__ import annotations

from ...data_paths import store_path
import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MAX_TITLE = 200
MAX_BODY = 4000
MAX_KIND = 100
MAX_LINK = 500
DEFAULT_LIMIT = 50
MAX_LIMIT = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sydney_notifications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    link TEXT,
    read_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sydney_notifications_user
ON sydney_notifications(user_id, read_at);
"""

_FLAG = "sydney_notifications_v1"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class NotificationService:
    """Per-user in-app notification store (single shared connection)."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
        self._connection.execute("PRAGMA busy_timeout=10000")
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(_SCHEMA)
        self._connection.commit()

    # -- emit -----------------------------------------------------------------

    def notify(self, user_id: str, kind: str, title: str,
               body: str = "", link: str | None = None) -> dict[str, Any]:
        """Insert one notification for ``user_id``; returns its public dict."""
        user_id = str(user_id or "").strip()
        kind = str(kind or "").strip()
        title = str(title or "").strip()
        if not user_id:
            raise ValueError("user_id is required")
        if not kind:
            raise ValueError("kind is required")
        if not title:
            raise ValueError("title is required")
        if len(kind) > MAX_KIND:
            kind = kind[:MAX_KIND]
        if len(title) > MAX_TITLE:
            title = title[:MAX_TITLE]
        body = str(body or "")[:MAX_BODY]
        link = (str(link).strip()[:MAX_LINK] or None) if link else None
        now = utc_now()
        nid = f"ntf_{uuid.uuid4().hex[:16]}"
        with self._lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO sydney_notifications
                (id, user_id, kind, title, body, link, read_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (nid, user_id, kind, title, body, link, now),
            )
        return self.get(nid)

    # -- read -----------------------------------------------------------------

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "kind": row["kind"],
            "title": row["title"],
            "body": row["body"],
            "link": row["link"],
            "read_at": row["read_at"],
            "created_at": row["created_at"],
            "unread": row["read_at"] is None,
        }

    def get(self, notification_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM sydney_notifications WHERE id=?",
                (notification_id,)).fetchone()
        if row is None:
            raise KeyError("notification not found")
        return self._row_to_dict(row)

    def list(self, user_id: str, unread_only: bool = False,
             limit: int = DEFAULT_LIMIT) -> list[dict[str, Any]]:
        """Newest-first notifications for one user (strictly scoped)."""
        limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
        where = "user_id = ?" + (" AND read_at IS NULL" if unread_only else "")
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM sydney_notifications WHERE {where} "
                "ORDER BY created_at DESC, id DESC LIMIT ?",
                (user_id, limit)).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def unread_count(self, user_id: str) -> int:
        with self._lock:
            row = self._connection.execute(
                "SELECT COUNT(*) FROM sydney_notifications "
                "WHERE user_id=? AND read_at IS NULL",
                (user_id,)).fetchone()
        return int(row[0])

    # -- read state -------------------------------------------------------------

    def mark_read(self, notification_id: str, user_id: str) -> dict[str, Any]:
        """Mark one notification read; idempotent. KeyError when not owned."""
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "UPDATE sydney_notifications SET read_at=? "
                "WHERE id=? AND user_id=? AND read_at IS NULL",
                (utc_now(), notification_id, user_id))
            self._connection.commit()
            row = self._connection.execute(
                "SELECT * FROM sydney_notifications WHERE id=? AND user_id=?",
                (notification_id, user_id)).fetchone()
        if row is None:
            raise KeyError("notification not found")
        return self._row_to_dict(row)

    def mark_all_read(self, user_id: str) -> int:
        """Mark every unread notification for ``user_id`` read; returns count."""
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "UPDATE sydney_notifications SET read_at=? "
                "WHERE user_id=? AND read_at IS NULL",
                (utc_now(), user_id))
            self._connection.commit()
        return int(cursor.rowcount)

    def close(self) -> None:
        self._connection.close()


# -- public emit helpers -------------------------------------------------------

def _service_for(app_state: Any) -> NotificationService | None:
    """Flag check + lazily-built service cached on ``app_state``."""
    rt = getattr(app_state, "sydney", None)
    if rt is None or not getattr(rt, "flags", {}).get(_FLAG):
        return None
    svc = getattr(app_state, "notifications_service", None)
    if svc is None:
        data_root = getattr(getattr(app_state, "settings", None),
                            "data_root", None)
        if data_root is None:
            return None
        svc = NotificationService(store_path(data_root, "sydney", "sydney_notifications.sqlite3"))
        app_state.notifications_service = svc
    return svc


# Maps a notification ``kind`` to the ``notification_prefs`` key that can
# suppress it. Kinds not listed here are always delivered. Missing pref keys
# default to ON — only an explicit ``False`` opts out.
_KIND_PREF_KEY = {
    "job": "job",
    "job.done": "job",
    "canvas.comment": "canvas_comment",
    "digest": "digest",
}


def _notification_enabled(app_state: Any, user_id: str, kind: str) -> bool:
    """True unless the user explicitly disabled this kind via preferences."""
    pref_key = _KIND_PREF_KEY.get(str(kind or ""))
    if pref_key is None:
        return True
    accounts = getattr(app_state, "accounts", None)
    get_prefs = getattr(accounts, "get_preferences", None)
    if get_prefs is None:
        return True
    prefs = get_prefs(str(user_id)) or {}
    notif_prefs = prefs.get("notification_prefs") or {}
    return notif_prefs.get(pref_key) is not False


def emit_notification(app_state: Any, user_id: str, kind: str, title: str,
                      body: str = "", link: str | None = None) -> dict | None:
    """Best-effort public emit hook for other modules.

    Returns the created notification dict, or ``None`` when the
    ``sydney_notifications_v1`` flag is off, the user opted out of this kind
    via ``notification_prefs``, or emission fails. Never raises —
    notification delivery must not break the calling feature.
    """
    try:
        svc = _service_for(app_state)
        if svc is None:
            return None
        if not _notification_enabled(app_state, user_id, kind):
            return None
        return svc.notify(user_id, kind, title, body=body, link=link)
    except Exception:  # noqa: BLE001 - emit must never break callers
        log.exception("sydney notification emit failed")
        return None


def notify_canvas_comment(app_state: Any, project: Any, commenter_id: str,
                          project_id: str, item_id: str,
                          text: str) -> dict | None:
    """Canvas-comment emit rule: notify the project owner only when the
    commenter is a *different* user. No-op (``None``) otherwise.

    ``project`` may be a ``Project`` dataclass/dict or ``None``; the owner id
    is read from ``user_id``/``owner_id``. Intended call site (not wired in
    v1 — see module docstring):

        notify_canvas_comment(request.app.state, project, p.user_id,
                              project_id, item_id, body.text)
    """
    try:
        owner_id = None
        if project is not None:
            owner_id = (project.get("user_id") or project.get("owner_id")
                        if isinstance(project, dict)
                        else getattr(project, "user_id", None)
                        or getattr(project, "owner_id", None))
        if not owner_id or str(owner_id) == str(commenter_id):
            return None
        snippet = " ".join(str(text or "").split())[:140]
        return emit_notification(
            app_state, str(owner_id), "canvas.comment",
            title="New comment on your canvas",
            body=f"{commenter_id}: {snippet}" if snippet else str(commenter_id),
            link=f"#/sydney/projects/{project_id}/canvas")
    except Exception:  # noqa: BLE001
        log.exception("sydney canvas-comment notification failed")
        return None
