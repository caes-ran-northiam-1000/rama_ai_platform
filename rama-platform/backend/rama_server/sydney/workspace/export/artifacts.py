"""Export artifact lifecycle service for Sydney Workspace.

Tracks every file produced under ``data/sydney_exports/<user>/`` in the
``sydney_export_artifacts`` table (created by ``ProjectService``'s schema),
giving exports an expiry, ownership checks, cleanup, and an audit trail.

Lifecycle::

    ready ──(expires_at passes)──▶ expired ──(cleanup_expired)──▶ row+file deleted
      │
      └──(delete_artifact)──▶ deleted ──▶ row+file removed

This module is deliberately service-only: routers call the methods below and
map ``ArtifactNotFound`` → 404 and ``ArtifactExpired`` → 410. Nothing here
touches HTTP or the workspace runtime.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, UTC
from pathlib import Path
from typing import Any
from collections.abc import Callable, Mapping

try:  # package import path; flat test imports may run without rama_server
    from rama_server.observability import emit as _obs_emit
except Exception:  # noqa: BLE001 - observability must never break exports
    _obs_emit = None

DEFAULT_TTL_DAYS = 7.0
_STATUSES = {"ready", "expired", "deleted"}


def _obs(level: str, event: str, **fields: Any) -> None:
    """Best-effort observability emit — never raises, never breaks a flow."""
    if _obs_emit is None:
        return
    try:
        _obs_emit(level, event, **fields)
    except Exception:  # noqa: BLE001
        pass


def _uid_hash(user_id: Any) -> str | None:
    """Short stable hash of a user id for telemetry (no raw usernames)."""
    if not user_id:
        return None
    return hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()[:12]


class ArtifactNotFound(KeyError):
    """No artifact with that name exists for the user (404-style).

    Raised for both genuinely-missing names and cross-user lookups so the
    router never leaks existence across users.
    """


class ArtifactExpired(Exception):
    """Artifact exists but its TTL elapsed (410-style).

    ``artifact`` carries the last-known row dict (status already flipped to
    ``expired`` in the DB) so the router can include metadata in the response.
    """

    def __init__(self, artifact: Mapping[str, Any]) -> None:
        super().__init__(f"export artifact expired: {artifact.get('name')}")
        self.artifact = dict(artifact)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


class ExportArtifactService:
    """CRUD + lifecycle for ``sydney_export_artifacts`` rows.

    Args:
        projects: a ``ProjectService`` instance (its SQLite connection owns
            the table) or a raw ``sqlite3.Connection`` to the same database.
        exports_root: directory exports are written under
            (``data/sydney_exports``). Used as a fallback when a stored
            ``path`` is missing, and to resolve names to files.
        ttl_days: artifact lifetime in days (default 7). ``expires_at`` is
            fixed at registration; pass ``ttl`` per-call to override.
        audit: optional callable ``audit(event: dict) -> None`` invoked for
            every lifecycle event (register/download/expire/delete). Use it
            to forward to ``PlatformDB.record_activity``; failures are
            swallowed. Events are also appended to the row's ``audit`` JSON
            column regardless.
        clock: optional ``() -> datetime`` override for tests.
    """

    def __init__(
        self,
        projects: Any,
        exports_root: str | Path | None = None,
        ttl_days: float = DEFAULT_TTL_DAYS,
        audit: Callable[[dict], None] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        # Accept ProjectService (uses its connection) or a bare sqlite3 conn.
        self._connection = getattr(projects, "_connection", projects)
        if not isinstance(self._connection, sqlite3.Connection):
            raise TypeError("projects must be a ProjectService or sqlite3.Connection")
        self.exports_root = Path(exports_root) if exports_root else None
        self.ttl = timedelta(days=float(ttl_days))
        self._audit_cb = audit
        self._clock = clock or _utcnow

    # -- internals -----------------------------------------------------------

    def _now(self) -> datetime:
        return self._clock()

    def _row_to_dict(self, row: sqlite3.Row | Mapping[str, Any]) -> dict:
        d = dict(row)
        try:
            d["audit"] = json.loads(d.get("audit") or "[]")
        except (TypeError, json.JSONDecodeError):
            d["audit"] = []
        return d

    def _audit(self, artifact_id: str, user_id: str, action: str,
               detail: str | None = None) -> None:
        """Append to the row's audit JSON and fan out to the external sink."""
        event = {"ts": _iso(self._now()), "action": action, "detail": detail}
        try:
            row = self._connection.execute(
                "SELECT audit FROM sydney_export_artifacts WHERE id = ?",
                (artifact_id,)).fetchone()
            audit_list = json.loads(row["audit"] or "[]") if row else []
            audit_list.append(event)
            self._connection.execute(
                "UPDATE sydney_export_artifacts SET audit = ? WHERE id = ?",
                (json.dumps(audit_list[-50:], ensure_ascii=False), artifact_id))
            self._connection.commit()
        except Exception:  # noqa: BLE001 - audit must never break the op
            pass
        if self._audit_cb is not None:
            try:
                self._audit_cb({"artifact_id": artifact_id, "user_id": user_id,
                                "action": action, "detail": detail,
                                "ts": event["ts"]})
            except Exception:  # noqa: BLE001
                pass

    def _file_for(self, artifact: Mapping[str, Any]) -> Path | None:
        """Resolve the on-disk file for an artifact row (never escapes root)."""
        raw = str(artifact.get("path") or "")
        candidates = []
        if raw:
            candidates.append(Path(raw))
        name = str(artifact.get("name") or "")
        if name and self.exports_root is not None:
            candidates.append(self.exports_root / artifact.get("user_id", "") / Path(name).name)
        for cand in candidates:
            try:
                resolved = cand.resolve()
            except OSError:
                continue
            if resolved.is_file():
                return resolved
        return None

    def _is_expired(self, artifact: Mapping[str, Any], now: datetime | None = None) -> bool:
        exp = _parse_ts(artifact.get("expires_at"))
        if exp is None:
            return False
        return exp <= (now or self._now())

    def _mark_expired(self, artifact_id: str) -> None:
        self._connection.execute(
            "UPDATE sydney_export_artifacts SET status = 'expired' "
            "WHERE id = ? AND status = 'ready'", (artifact_id,))
        self._connection.commit()

    def _get_row(self, name: str, user_id: str) -> sqlite3.Row | None:
        return self._connection.execute(
            "SELECT * FROM sydney_export_artifacts "
            "WHERE user_id = ? AND name = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (user_id, name)).fetchone()

    # -- public API ------------------------------------------------------------

    def register_artifact(
        self,
        user_id: str,
        name: str,
        format: str,
        path: str | Path,
        bytes: int | None = None,  # noqa: A002 - mirrors export result field
        ttl: timedelta | None = None,
    ) -> dict:
        """Record a completed export. Call after the file is written.

        ``name`` is the basename served at ``/api/sydney/workspace/exports/{name}``;
        ``path`` may be absolute or relative to ``exports_root``.
        Returns the artifact dict (status ``ready``).
        """
        if not user_id:
            raise ValueError("user_id is required")
        name = Path(str(name)).name
        if not name:
            raise ValueError("artifact name is required")
        p = Path(path)
        size = int(bytes) if bytes is not None else (
            p.stat().st_size if p.is_file() else 0)
        now = self._now()
        expires = now + (ttl if ttl is not None else self.ttl)
        artifact_id = f"exp_{uuid.uuid4().hex[:16]}"
        stored_path = str(p if p.is_absolute() else
                          (self.exports_root / user_id / name if self.exports_root
                           else p))
        with self._connection:
            self._connection.execute(
                "INSERT INTO sydney_export_artifacts "
                "(id, user_id, name, format, path, bytes, created_at, "
                " expires_at, status, audit) "
                "VALUES (?,?,?,?,?,?,?,?, 'ready', '[]')",
                (artifact_id, user_id, name, format or "", stored_path,
                 size, _iso(now), _iso(expires)))
        self._audit(artifact_id, user_id, "register",
                    f"{format} {name} ({size} bytes)")
        row = self._connection.execute(
            "SELECT * FROM sydney_export_artifacts WHERE id = ?",
            (artifact_id,)).fetchone()
        artifact = self._public(self._row_to_dict(row))
        # Telemetry: name/id/size only — no on-disk path (may contain the
        # user id) and no raw user id (hashed instead).
        _obs("info", "sydney.export.registered",
             name=artifact.get("name"), format=artifact.get("format"),
             bytes=artifact.get("bytes"), artifact_id=artifact.get("id"),
             user_id_hash=_uid_hash(user_id))
        return artifact

    def register_result(self, user_id: str, result: Mapping[str, Any]) -> dict:
        """Convenience wrapper for the ``{name,url,format,bytes,path}`` dict
        returned by ``WorkspaceRuntime.export_chat`` / ``export_project_zip``.
        """
        return self.register_artifact(
            user_id,
            name=str(result.get("name") or ""),
            format=str(result.get("format") or ""),
            path=str(result.get("path") or ""),
            bytes=result.get("bytes"),
        )

    def list_artifacts(
        self,
        user_id: str,
        include_expired: bool = False,
        limit: int = 200,
    ) -> list[dict]:
        """List a user's artifacts, newest first. Lazily flips ready rows
        past ``expires_at`` to ``expired`` before listing."""
        self._expire_due()
        sql = ("SELECT * FROM sydney_export_artifacts WHERE user_id = ? "
               + ("" if include_expired else "AND status = 'ready' ")
               + "ORDER BY created_at DESC LIMIT ?")
        rows = self._connection.execute(sql, (user_id, int(limit))).fetchall()
        return [self._public(self._row_to_dict(r)) for r in rows]

    def get_artifact(self, name: str, user_id: str) -> dict:
        """Fetch one artifact by served name.

        Raises ``ArtifactNotFound`` (404) for missing/cross-user names and
        ``ArtifactExpired`` (410) once ``expires_at`` has passed — the row is
        marked ``expired`` and a ``download`` audit attempt is recorded.
        Successful fetches update ``last_accessed_at``.
        """
        row = self._get_row(Path(str(name)).name, user_id)
        if row is None or row["status"] == "deleted":
            raise ArtifactNotFound(f"export not found: {name}")
        artifact = self._row_to_dict(row)
        if artifact["status"] == "expired" or self._is_expired(artifact):
            if artifact["status"] != "expired":
                self._mark_expired(artifact["id"])
            artifact["status"] = "expired"
            self._audit(artifact["id"], user_id, "download_expired",
                        f"{artifact.get('name')} after {artifact.get('expires_at')}")
            _obs("warning", "sydney.export.expired",
                 name=artifact.get("name"), format=artifact.get("format"),
                 bytes=artifact.get("bytes"), artifact_id=artifact.get("id"),
                 user_id_hash=_uid_hash(user_id))
            raise ArtifactExpired(artifact)
        now_iso = _iso(self._now())
        self._connection.execute(
            "UPDATE sydney_export_artifacts SET last_accessed_at = ? WHERE id = ?",
            (now_iso, artifact["id"]))
        self._connection.commit()
        artifact["last_accessed_at"] = now_iso
        self._audit(artifact["id"], user_id, "download", artifact.get("name"))
        return self._public(artifact)

    def delete_artifact(self, name: str, user_id: str) -> dict:
        """Explicitly delete an artifact: removes the file and the row.

        Raises ``ArtifactNotFound`` for missing/cross-user names.
        """
        row = self._get_row(Path(str(name)).name, user_id)
        if row is None:
            raise ArtifactNotFound(f"export not found: {name}")
        artifact = self._row_to_dict(row)
        f = self._file_for(artifact)
        if f is not None:
            try:
                f.unlink()
            except OSError:
                pass
        with self._connection:
            self._connection.execute(
                "DELETE FROM sydney_export_artifacts WHERE id = ?",
                (artifact["id"],))
        self._audit(artifact["id"], user_id, "delete", artifact.get("name"))
        _obs("info", "sydney.export.deleted",
             name=artifact.get("name"), format=artifact.get("format"),
             bytes=artifact.get("bytes"), artifact_id=artifact.get("id"),
             file_removed=f is not None,
             user_id_hash=_uid_hash(user_id))
        return {"id": artifact["id"], "name": artifact["name"],
                "status": "deleted", "file_removed": f is not None}

    def cleanup_expired(self, now: datetime | None = None) -> dict:
        """Expire due rows, then delete expired rows + their files.

        Returns ``{"expired": <rows flipped>, "deleted": <rows+files removed>}``.
        Safe to call periodically (e.g. from a job or on list/get).
        """
        now = now or self._now()
        expired_count = self._expire_due(now)
        rows = self._connection.execute(
            "SELECT * FROM sydney_export_artifacts WHERE status = 'expired'"
        ).fetchall()
        deleted = 0
        for r in rows:
            artifact = self._row_to_dict(r)
            f = self._file_for(artifact)
            if f is not None:
                try:
                    f.unlink()
                except OSError:
                    pass
            with self._connection:
                self._connection.execute(
                    "DELETE FROM sydney_export_artifacts WHERE id = ?",
                    (artifact["id"],))
            self._audit(artifact["id"], artifact["user_id"], "cleanup",
                        artifact.get("name"))
            deleted += 1
        # Batch telemetry: counts only — per-artifact detail would flood logs.
        _obs("info", "sydney.export.cleanup",
             expired=expired_count, deleted=deleted)
        return {"expired": expired_count, "deleted": deleted}

    def _expire_due(self, now: datetime | None = None) -> int:
        """Flip ready rows past expires_at to 'expired'. Returns count."""
        now = now or self._now()
        rows = self._connection.execute(
            "SELECT id, expires_at FROM sydney_export_artifacts "
            "WHERE status = 'ready'").fetchall()
        count = 0
        for r in rows:
            exp = _parse_ts(r["expires_at"])
            if exp is not None and exp <= now:
                self._mark_expired(r["id"])
                count += 1
        return count

    @staticmethod
    def _public(artifact: Mapping[str, Any]) -> dict:
        """Router-facing shape: no internal path/audit unless asked."""
        out = {k: artifact.get(k) for k in (
            "id", "user_id", "name", "format", "bytes", "created_at",
            "expires_at", "status", "last_accessed_at")}
        out["url"] = f"/api/sydney/workspace/exports/{out['name']}"
        return out
