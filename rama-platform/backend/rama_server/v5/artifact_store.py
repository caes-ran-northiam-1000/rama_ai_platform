"""Durable workspace artifact store for Athena.

SQLite-backed, owner-scoped persistence for frontend ``Artifact`` objects.
The webapp keeps a local cache for offline-first rendering; this store is
the canonical server-side copy once the backend is reachable.
"""
from __future__ import annotations

from ..data_paths import store_path
import json
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator

DDL = """
CREATE TABLE IF NOT EXISTS artifacts (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  thread_id TEXT,
  message_id TEXT,
  project_id TEXT,
  title TEXT NOT NULL,
  kind TEXT NOT NULL,
  content TEXT NOT NULL,
  spec_json TEXT NOT NULL DEFAULT '{}',
  versions_json TEXT NOT NULL DEFAULT '[]',
  updated_at TEXT NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_user_thread ON artifacts(user_id, thread_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_user_updated ON artifacts(user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS artifact_shares (
  token TEXT PRIMARY KEY,
  artifact_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  revoked_at TEXT,
  expires_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_artifact_shares_artifact ON artifact_shares(artifact_id);
"""

KINDS = {
    "brief", "table", "checklist", "timeline", "chart", "document",
    "diagram", "image", "dataset",
}


class ArtifactStoreError(Exception):
    pass


class ArtifactNotFound(ArtifactStoreError):
    pass


class ArtifactConflict(ArtifactStoreError):
    pass


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


APP_DATA_KEY = "ramaAppData"


def _row_to_artifact(row: sqlite3.Row, *, include_app_data: bool = True) -> dict[str, Any]:
    try:
        spec = json.loads(row["spec_json"] or "{}")
    except json.JSONDecodeError:
        spec = {}
    if not include_app_data:
        spec.pop(APP_DATA_KEY, None)
    try:
        versions = json.loads(row["versions_json"] or "[]")
    except json.JSONDecodeError:
        versions = []
    return {
        "id": row["id"],
        "threadId": row["thread_id"],
        "messageId": row["message_id"],
        "projectId": row["project_id"],
        "title": row["title"],
        "kind": row["kind"],
        "content": row["content"],
        "spec": spec,
        "versions": versions,
        "updatedAt": row["updated_at"],
        "archived": bool(row["archived"]),
    }


class ArtifactStore:
    def __init__(self, data_root: Path):
        self.path = store_path(data_root, "v5", "v5_artifacts.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(DDL)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA journal_mode=WAL")
            with conn:
                yield conn
        finally:
            conn.close()

    def _validate(self, data: dict[str, Any]) -> dict[str, Any]:
        artifact_id = str(data.get("id") or "").strip()
        if not artifact_id:
            artifact_id = f"art-{uuid.uuid4().hex[:12]}"
        title = str(data.get("title") or "").strip()
        kind = str(data.get("kind") or "document").strip()
        content = data.get("content")
        if not title:
            raise ArtifactStoreError("title is required")
        if kind not in KINDS:
            raise ArtifactStoreError("invalid artifact kind")
        if not isinstance(content, str):
            raise ArtifactStoreError("content must be a string")
        spec = data.get("spec") or {}
        if not isinstance(spec, dict):
            raise ArtifactStoreError("spec must be an object")
        versions = data.get("versions") or []
        if not isinstance(versions, list):
            raise ArtifactStoreError("versions must be a list")
        return {
            "id": artifact_id[:200],
            "thread_id": data.get("threadId") or data.get("thread_id"),
            "message_id": data.get("messageId") or data.get("message_id"),
            "project_id": data.get("projectId") or data.get("project_id"),
            "title": title[:500],
            "kind": kind,
            "content": content,
            "spec": spec,
            "versions": versions[-50:],
            "updated_at": str(data.get("updatedAt") or data.get("updated_at") or _now()),
            "archived": bool(data.get("archived", False)),
        }

    def upsert(self, data: dict[str, Any], user_id: str) -> dict[str, Any]:
        item = self._validate(data)
        now = _now()
        with self._connect() as conn:
            existing = conn.execute("SELECT user_id FROM artifacts WHERE id=?", (item["id"],)).fetchone()
            if existing and existing["user_id"] != user_id:
                raise ArtifactConflict("Artifact id is owned by another user")
            conn.execute(
                """INSERT INTO artifacts
                   (id,user_id,thread_id,message_id,project_id,title,kind,content,spec_json,versions_json,updated_at,archived,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     thread_id=excluded.thread_id,message_id=excluded.message_id,
                     project_id=excluded.project_id,title=excluded.title,kind=excluded.kind,
                     content=excluded.content,spec_json=excluded.spec_json,
                     versions_json=excluded.versions_json,updated_at=excluded.updated_at,
                     archived=excluded.archived""",
                (item["id"], user_id, item["thread_id"], item["message_id"], item["project_id"],
                 item["title"], item["kind"], item["content"], json.dumps(item["spec"]),
                 json.dumps(item["versions"]), item["updated_at"], int(item["archived"]), now))
            row = conn.execute("SELECT * FROM artifacts WHERE id=?", (item["id"],)).fetchone()
        return _row_to_artifact(row)

    def get(self, artifact_id: str, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM artifacts WHERE id=? AND user_id=?", (artifact_id, user_id)).fetchone()
        if row is None:
            raise ArtifactNotFound("Artifact not found")
        return _row_to_artifact(row)

    def list(self, user_id: str, thread_id: str | None = None, limit: int = 200,
             app_id: str | None = None, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        clauses = ["user_id=?"]
        params: list[Any] = [user_id]
        if thread_id:
            clauses.append("(thread_id=? OR thread_id IS NULL)")
            params.append(thread_id)
        if app_id:
            clauses.append("json_extract(spec_json, '$.ramaAppId')=?")
            params.append(app_id)
        params.extend((limit, offset))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM artifacts WHERE {' AND '.join(clauses)} "
                "ORDER BY updated_at DESC, id ASC LIMIT ? OFFSET ?", params).fetchall()
        return [_row_to_artifact(row, include_app_data=bool(app_id)) for row in rows]

    def update(self, artifact_id: str, user_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        current = self.get(artifact_id, user_id)
        merged = {**current, **{k: v for k, v in patch.items() if v is not None}}
        # Preserve camelCase contract while allowing snake_case patch keys.
        for camel, snake in (("threadId", "thread_id"), ("messageId", "message_id"), ("projectId", "project_id"), ("updatedAt", "updated_at")):
            if snake in patch and camel not in merged:
                merged[camel] = patch[snake]
        merged["id"] = artifact_id
        return self.upsert(merged, user_id)

    def save_version(self, artifact_id: str, user_id: str, content: str, label: str | None = None) -> dict[str, Any]:
        current = self.get(artifact_id, user_id)
        saved_at = _now()
        versions = list(current.get("versions") or [])
        versions.append({"content": current.get("content", ""), "savedAt": saved_at, **({"label": label[:80]} if label else {})})
        return self.upsert({**current, "content": content, "updatedAt": saved_at, "versions": versions[-50:]}, user_id)

    def delete(self, artifact_id: str, user_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM artifacts WHERE id=? AND user_id=?", (artifact_id, user_id))
            return cur.rowcount > 0

    # -- public share links -------------------------------------------------

    def create_share(self, artifact_id: str, user_id: str,
                     expires_at: str | None = None) -> dict[str, Any]:
        """Mint a read-only public link token for an owned artifact."""
        art = self.get(artifact_id, user_id)  # raises ArtifactNotFound
        token = secrets.token_urlsafe(24)
        now = _now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO artifact_shares (token,artifact_id,user_id,created_at,expires_at)"
                " VALUES (?,?,?,?,?)",
                (token, artifact_id, user_id, now, expires_at))
        return {"token": token, "artifact_id": artifact_id,
                "created_at": now, "expires_at": expires_at,
                "title": art["title"]}

    def get_shared(self, token: str) -> dict[str, Any] | None:
        """Resolve a live share token to a read-only artifact snapshot."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT s.artifact_id, s.revoked_at, s.expires_at, a.*"
                " FROM artifact_shares s JOIN artifacts a ON a.id = s.artifact_id"
                " WHERE s.token = ?", (token,)).fetchone()
        if row is None or row["revoked_at"]:
            return None
        if row["expires_at"] and row["expires_at"] <= _now():
            return None
        art = _row_to_artifact(row)
        return {
            "id": art["id"], "title": art["title"], "kind": art["kind"],
            "content": art["content"], "spec": art.get("spec") or {},
            "updatedAt": art.get("updatedAt"), "shared": True,
        }

    def revoke_share(self, token: str, user_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE artifact_shares SET revoked_at = ?"
                " WHERE token = ? AND user_id = ? AND revoked_at IS NULL",
                (_now(), token, user_id))
            return cur.rowcount > 0

    def list_shares(self, artifact_id: str, user_id: str) -> list[dict[str, Any]]:
        self.get(artifact_id, user_id)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT token, created_at, expires_at, revoked_at"
                " FROM artifact_shares WHERE artifact_id = ? AND user_id = ?"
                " ORDER BY created_at DESC", (artifact_id, user_id)).fetchall()
        return [dict(r) for r in rows]
