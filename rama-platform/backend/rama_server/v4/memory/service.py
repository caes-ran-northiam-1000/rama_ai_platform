"""Scoped memory service — Rama v4.

Actor model
-----------
Every public method takes an ``actor`` mapping produced by the router layer:

    {
        "user_id": str,            # required
        "org_id": str | None,      # tenant binding (from session/org context)
        "project_id": str | None,  # optional project binding
        "session_id": str | None,  # optional session binding
        "role": str,               # owner|admin|manager|editor|contributor|reviewer|viewer|guest
    }

Access matrix (object-level, not just role):

- ``personal``  — owner only.
- ``project``   — owner, or any actor bound to the same ``workspace_id``
  (project). Writers need role in {owner, admin, manager, editor}.
- ``org``       — any actor in the same ``org_id`` may read; writers need
  role in {owner, admin, manager, editor}.
- ``session``   — owner only; items are transient and exempt from durability
  guarantees but still versioned while the session lives.

Provenance / source safety
--------------------------
``source`` is one of ``user_stated | inferred | imported``. Items created
with ``inferred`` or ``imported`` land with ``review_status='pending'`` and
are hidden from ``list()`` unless ``include_pending=True`` or they have been
explicitly approved — model output never silently becomes durable memory.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Iterator, Mapping

from ... import dbutil

SCOPES = frozenset({"personal", "project", "org", "session"})
SOURCES = frozenset({"user_stated", "inferred", "imported"})
REVIEW_STATUSES = frozenset({"pending", "approved", "rejected", "expired"})
WRITER_ROLES = frozenset({"owner", "admin", "manager", "editor"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_items (
    memory_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL,
    provenance TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL,
    workspace_id TEXT,
    org_id TEXT,
    session_id TEXT,
    permissions TEXT NOT NULL DEFAULT '{}',
    expires_at TEXT,
    review_status TEXT NOT NULL DEFAULT 'approved',
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_scope_owner ON memory_items(scope, owner_id);
CREATE INDEX IF NOT EXISTS idx_memory_workspace ON memory_items(workspace_id);
CREATE INDEX IF NOT EXISTS idx_memory_org ON memory_items(org_id);
CREATE INDEX IF NOT EXISTS idx_memory_expiry ON memory_items(expires_at);

CREATE TABLE IF NOT EXISTS memory_revisions (
    revision_id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    content TEXT NOT NULL,
    changed_by TEXT NOT NULL,
    change_reason TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL,
    UNIQUE (memory_id, version)
);
CREATE INDEX IF NOT EXISTS idx_memory_revisions ON memory_revisions(memory_id);

CREATE TABLE IF NOT EXISTS memory_audit (
    audit_id TEXT PRIMARY KEY,
    memory_id TEXT,
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_audit_item ON memory_audit(memory_id);
"""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _new_id() -> str:
    return uuid.uuid4().hex


class MemoryAccessError(PermissionError):
    """Raised when an actor may not perform the requested memory operation."""


class MemoryNotFoundError(LookupError):
    """Raised when a memory item does not exist (or is invisible to actor)."""


class ScopedMemoryService:
    """SQLite-backed scoped memory store with lifecycle + audit trail."""

    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self.connect() as conn:
            conn.executescript(_SCHEMA)
            dbutil.stamp_schema_version(conn, "v4.memory", 1)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = dbutil.connect(self.path, timeout=10, wal=True,
                              row_factory=sqlite3.Row)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------ rows
    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        for key in ("permissions",):
            try:
                item[key] = json.loads(item.get(key) or "{}")
            except (TypeError, json.JSONDecodeError):
                item[key] = {}
        item["version"] = int(item.get("version") or 1)
        return item

    @staticmethod
    def _validate_scope_source(scope: str, source: str) -> None:
        if scope not in SCOPES:
            raise ValueError(f"scope must be one of {sorted(SCOPES)}")
        if source not in SOURCES:
            raise ValueError(f"source must be one of {sorted(SOURCES)}")

    @staticmethod
    def _actor_id(actor: Mapping[str, Any]) -> str:
        uid = (actor or {}).get("user_id")
        if not isinstance(uid, str) or not uid.strip():
            raise ValueError("actor.user_id is required.")
        return uid.strip()

    # ------------------------------------------------------------ authorization
    def _can_read(self, item: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        uid = self._actor_id(actor)
        scope = item["scope"]
        if scope == "personal" or scope == "session":
            return item["owner_id"] == uid
        if scope == "project":
            ws = item.get("workspace_id")
            return item["owner_id"] == uid or (
                ws is not None and ws == actor.get("project_id")
            )
        if scope == "org":
            org = item.get("org_id")
            return org is not None and org == actor.get("org_id")
        return False

    def _can_write(self, item: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        uid = self._actor_id(actor)
        scope = item["scope"]
        if scope in ("personal", "session"):
            return item["owner_id"] == uid
        if item["owner_id"] == uid:
            return True
        role = (actor or {}).get("role") or "viewer"
        if role not in WRITER_ROLES:
            return False
        if scope == "project":
            return item.get("workspace_id") is not None and item.get(
                "workspace_id"
            ) == actor.get("project_id")
        if scope == "org":
            return item.get("org_id") is not None and item.get("org_id") == actor.get(
                "org_id"
            )
        return False

    def _visible(self, item: Mapping[str, Any], actor: Mapping[str, Any],
                 include_pending: bool) -> bool:
        if not self._can_read(item, actor):
            return False
        if item.get("review_status") == "pending" and not include_pending:
            return False
        if item.get("review_status") == "expired":
            return False
        return True

    def _get_row(self, conn: sqlite3.Connection, memory_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM memory_items WHERE memory_id=?", (memory_id,)
        ).fetchone()
        if row is None:
            raise MemoryNotFoundError(f"Memory item {memory_id} was not found.")
        return row

    def _audit(self, conn: sqlite3.Connection, memory_id: str | None,
               actor: Mapping[str, Any], action: str,
               detail: Mapping[str, Any] | None = None) -> None:
        conn.execute(
            "INSERT INTO memory_audit (audit_id, memory_id, actor_id, action, detail, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (_new_id(), memory_id, self._actor_id(actor), action,
             json.dumps(detail or {}, ensure_ascii=False), _utc_now()),
        )

    # ------------------------------------------------------------------ writes
    def create(self, actor: Mapping[str, Any], content: str, *,
               scope: str = "personal", source: str = "user_stated",
               provenance: str = "", workspace_id: str | None = None,
               org_id: str | None = None, session_id: str | None = None,
               permissions: Mapping[str, Any] | None = None,
               expires_at: str | None = None,
               review_status: str | None = None,
               memory_id: str | None = None) -> dict[str, Any]:
        """Create a memory item. ``inferred``/``imported`` sources are forced
        to ``review_status='pending'`` unless explicitly approved."""
        uid = self._actor_id(actor)
        self._validate_scope_source(scope, source)
        if not isinstance(content, str) or not content.strip() or len(content) > 100_000:
            raise ValueError("Memory content must be non-empty text (<=100k chars).")

        # scope/workspace binding rules
        if scope == "project":
            workspace_id = workspace_id or actor.get("project_id")
            if not workspace_id:
                raise ValueError("project-scope memory requires a workspace_id.")
        elif scope == "org":
            org_id = org_id or actor.get("org_id")
            if not org_id:
                raise ValueError("org-scope memory requires an org_id.")
        elif scope == "session":
            session_id = session_id or actor.get("session_id")
        elif scope == "personal" and workspace_id:
            # personal items may optionally note a project context
            pass

        if review_status is None:
            # untrusted model output must not silently become durable memory
            review_status = "approved" if source == "user_stated" else "pending"
        if review_status not in REVIEW_STATUSES:
            raise ValueError(f"review_status must be one of {sorted(REVIEW_STATUSES)}")

        now = _utc_now()
        mid = memory_id or _new_id()
        item = {
            "memory_id": mid,
            "scope": scope,
            "content": content.strip(),
            "source": source,
            "provenance": (provenance or "")[:500],
            "owner_id": uid,
            "workspace_id": workspace_id,
            "org_id": org_id,
            "session_id": session_id,
            "permissions": dict(permissions or {}),
            "expires_at": expires_at,
            "review_status": review_status,
            "version": 1,
            "created_at": now,
            "updated_at": now,
        }
        with self._lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO memory_items (memory_id, scope, content, source, provenance,"
                " owner_id, workspace_id, org_id, session_id, permissions, expires_at,"
                " review_status, version, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (mid, scope, item["content"], source, item["provenance"], uid,
                 workspace_id, org_id, session_id,
                 json.dumps(item["permissions"], ensure_ascii=False),
                 expires_at, review_status, 1, now, now),
            )
            self._audit(conn, mid, actor, "create",
                        {"scope": scope, "source": source,
                         "review_status": review_status})
        return item

    def update(self, actor: Mapping[str, Any], memory_id: str, *,
               content: str | None = None, expires_at: str | None = None,
               permissions: Mapping[str, Any] | None = None,
               reason: str = "") -> dict[str, Any]:
        """Correct/update an item. Bumps ``version`` and records a revision."""
        uid = self._actor_id(actor)
        with self._lock, self.connect() as conn:
            row = self._get_row(conn, memory_id)
            item = self._row_to_item(row)
            if not self._can_write(item, actor):
                raise MemoryAccessError("Actor may not modify this memory item.")
            new_content = content.strip() if isinstance(content, str) else item["content"]
            if not new_content or len(new_content) > 100_000:
                raise ValueError("Memory content must be non-empty text (<=100k chars).")
            new_version = int(item["version"]) + 1
            now = _utc_now()
            new_expires = expires_at if expires_at is not None else item.get("expires_at")
            new_perms = (
                json.dumps(dict(permissions), ensure_ascii=False)
                if permissions is not None else row["permissions"]
            )
            conn.execute(
                "UPDATE memory_items SET content=?, expires_at=?, permissions=?,"
                " version=?, updated_at=? WHERE memory_id=?",
                (new_content, new_expires, new_perms, new_version, now, memory_id),
            )
            conn.execute(
                "INSERT INTO memory_revisions (revision_id, memory_id, version, content,"
                " changed_by, change_reason, changed_at) VALUES (?,?,?,?,?,?,?)",
                (_new_id(), memory_id, new_version, new_content, uid,
                 (reason or "")[:500], now),
            )
            self._audit(conn, memory_id, actor, "update",
                        {"version": new_version, "reason": reason})
        item.update({"content": new_content, "version": new_version,
                     "expires_at": new_expires, "updated_at": now})
        if permissions is not None:
            item["permissions"] = dict(permissions)
        return item

    # ------------------------------------------------------------- review ops
    def approve(self, actor: Mapping[str, Any], memory_id: str) -> dict[str, Any]:
        """Approve a pending item (makes it durable/visible)."""
        return self._set_review(actor, memory_id, "approved", "approve")

    def reject(self, actor: Mapping[str, Any], memory_id: str) -> dict[str, Any]:
        return self._set_review(actor, memory_id, "rejected", "reject")

    def _set_review(self, actor: Mapping[str, Any], memory_id: str,
                    status: str, action: str) -> dict[str, Any]:
        with self._lock, self.connect() as conn:
            row = self._get_row(conn, memory_id)
            item = self._row_to_item(row)
            if not self._can_write(item, actor):
                raise MemoryAccessError("Actor may not review this memory item.")
            now = _utc_now()
            conn.execute(
                "UPDATE memory_items SET review_status=?, updated_at=? WHERE memory_id=?",
                (status, now, memory_id),
            )
            self._audit(conn, memory_id, actor, action, {})
        item["review_status"] = status
        item["updated_at"] = now
        return item

    # ------------------------------------------------------------------ reads
    def get(self, actor: Mapping[str, Any], memory_id: str, *,
            include_pending: bool = False, include_expired: bool = False) -> dict[str, Any]:
        """Inspect a single item (scope-checked)."""
        self._actor_id(actor)
        with self.connect() as conn:
            row = self._get_row(conn, memory_id)
            item = self._row_to_item(row)
        if not self._can_read(item, actor):
            raise MemoryNotFoundError(f"Memory item {memory_id} was not found.")
        if item.get("review_status") == "pending" and not include_pending:
            raise MemoryNotFoundError(f"Memory item {memory_id} was not found.")
        if item.get("review_status") == "expired" and not include_expired:
            raise MemoryNotFoundError(f"Memory item {memory_id} was not found.")
        return item

    def list(self, actor: Mapping[str, Any], *, scope: str | None = None,
             include_pending: bool = False, include_expired: bool = False,
             query: str | None = None, limit: int = 200,
             offset: int = 0) -> list[dict[str, Any]]:
        """List memory items visible to ``actor``, optionally filtered by scope."""
        uid = self._actor_id(actor)
        if scope is not None and scope not in SCOPES:
            raise ValueError(f"scope must be one of {sorted(SCOPES)}")
        clauses: list[str] = []
        params: list[Any] = []
        # Pull candidate rows per scope rather than one giant OR.
        scopes = [scope] if scope else sorted(SCOPES)
        rows: list[sqlite3.Row] = []
        with self.connect() as conn:
            for sc in scopes:
                if sc in ("personal", "session"):
                    cur = conn.execute(
                        "SELECT * FROM memory_items WHERE scope=? AND owner_id=?",
                        (sc, uid),
                    )
                elif sc == "project":
                    cur = conn.execute(
                        "SELECT * FROM memory_items WHERE scope='project' AND"
                        " (owner_id=? OR workspace_id=?)",
                        (uid, actor.get("project_id")),
                    )
                else:  # org
                    cur = conn.execute(
                        "SELECT * FROM memory_items WHERE scope='org' AND org_id=?",
                        (actor.get("org_id"),),
                    )
                rows.extend(cur.fetchall())
            if query:
                q = f"%{query.strip()}%"
                rows = [r for r in rows
                        if q.strip("%").lower() in (r["content"] or "").lower()]
            rows.sort(key=lambda r: r["updated_at"], reverse=True)
            rows = rows[offset:offset + max(1, min(limit, 1000))]
            items = [self._row_to_item(r) for r in rows]
        return [
            it for it in items
            if (include_pending or it.get("review_status") != "pending")
            and (include_expired or it.get("review_status") != "expired")
            and self._can_read(it, actor)
        ]

    def search(self, actor: Mapping[str, Any], query: str, *,
               scope: str | None = None, include_pending: bool = False,
               limit: int = 20) -> list[dict[str, Any]]:
        """Rank visible memories with deterministic BM25 text search.

        Search reuses the service's scope and review-state filters: inferred
        and imported memories remain excluded until approved, and callers
        cannot search across scopes they cannot read. Results include a
        search_score for transparent ranking; no external service is needed.
        """
        if not isinstance(query, str):
            raise ValueError("Memory search query must be text.")
        if scope is not None and scope not in SCOPES:
            raise ValueError(f"scope must be one of {sorted(SCOPES)}")
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError("Memory search limit must be a positive integer.")
        limit = min(limit, 100)
        terms = list(dict.fromkeys(re.findall(r"[\w]+", query.casefold(), flags=re.UNICODE)))
        if not terms:
            return []
        documents = self.list(
            actor, scope=scope, include_pending=include_pending,
            include_expired=False, limit=1000, offset=0,
        )
        if not documents:
            return []
        tokenized = [re.findall(r"[\w]+", str(item.get("content") or "").casefold(),
                                flags=re.UNICODE) for item in documents]
        lengths = [len(tokens) for tokens in tokenized]
        average_length = sum(lengths) / max(1, len(lengths))
        document_frequency = {
            term: sum(term in set(tokens) for tokens in tokenized)
            for term in terms
        }
        ranked: list[tuple[float, str, str, dict[str, Any]]] = []
        k1, b = 1.5, 0.75
        for item, tokens, length in zip(documents, tokenized, lengths):
            frequencies = {term: tokens.count(term) for term in terms}
            score = 0.0
            for term, frequency in frequencies.items():
                if not frequency:
                    continue
                df = document_frequency[term]
                inverse = math.log(1.0 + (len(documents) - df + 0.5) / (df + 0.5))
                denominator = frequency + k1 * (1.0 - b + b * length / max(average_length, 1.0))
                score += inverse * frequency * (k1 + 1.0) / denominator
            if score > 0:
                ranked.append((score, str(item.get("updated_at") or ""),
                               str(item.get("memory_id") or ""), item))
        ranked.sort(key=lambda row: (-row[0], row[1], row[2]))
        return [{**item, "search_score": score}
                for score, _updated, _memory_id, item in ranked[:limit]]

    def revisions(self, actor: Mapping[str, Any], memory_id: str) -> list[dict[str, Any]]:
        """Version history for an item (inspect)."""
        with self.connect() as conn:
            row = self._get_row(conn, memory_id)
            item = self._row_to_item(row)
            if not self._can_read(item, actor):
                raise MemoryAccessError("Actor may not inspect this memory item.")
            cur = conn.execute(
                "SELECT * FROM memory_revisions WHERE memory_id=? ORDER BY version",
                (memory_id,),
            )
            return [dict(r) for r in cur.fetchall()]

    # -------------------------------------------------------------- lifecycle
    def expire(self, actor: Mapping[str, Any], memory_id: str,
               expires_at: str | None = None) -> dict[str, Any]:
        """Set/refresh an expiry timestamp; past timestamps mark expired."""
        target = expires_at or _utc_now()
        item = self.update(actor, memory_id, expires_at=target,
                           reason="expire")
        return item

    def sweep_expired(self, actor: Mapping[str, Any] | None = None) -> int:
        """Mark items past ``expires_at`` as expired. System-level sweep;
        returns count. When ``actor`` is given, only their visible scope."""
        now = _utc_now()
        count = 0
        with self._lock, self.connect() as conn:
            if actor is None:
                cur = conn.execute(
                    "UPDATE memory_items SET review_status='expired', updated_at=?"
                    " WHERE expires_at IS NOT NULL AND expires_at < ?"
                    " AND review_status != 'expired'",
                    (now, now),
                )
            else:
                # scope-safe sweep: only rows the actor could see
                uid = self._actor_id(actor)
                rows = conn.execute(
                    "SELECT * FROM memory_items WHERE expires_at IS NOT NULL"
                    " AND expires_at < ? AND review_status != 'expired'",
                    (now,),
                ).fetchall()
                for row in rows:
                    it = self._row_to_item(row)
                    if self._can_read(it, actor):
                        conn.execute(
                            "UPDATE memory_items SET review_status='expired',"
                            " updated_at=? WHERE memory_id=?",
                            (now, row["memory_id"]),
                        )
                        self._audit(conn, row["memory_id"], actor,
                                    "expire_sweep", {})
                        count += 1
                cur = None
            count = cur.rowcount if cur is not None else count
        return count

    def delete(self, actor: Mapping[str, Any], memory_id: str,
               *, reason: str = "") -> None:
        """Hard-delete an item and its revisions (audit row retained)."""
        with self._lock, self.connect() as conn:
            row = self._get_row(conn, memory_id)
            item = self._row_to_item(row)
            if not self._can_write(item, actor):
                raise MemoryAccessError("Actor may not delete this memory item.")
            conn.execute(
                "DELETE FROM memory_revisions WHERE memory_id=?", (memory_id,)
            )
            conn.execute("DELETE FROM memory_items WHERE memory_id=?", (memory_id,))
            self._audit(conn, memory_id, actor, "delete",
                        {"reason": reason, "scope": item["scope"]})

    # ---------------------------------------------------------------- export
    def export(self, actor: Mapping[str, Any], *, scope: str | None = None,
               include_pending: bool = False, include_expired: bool = True,
               format: str = "json") -> dict[str, Any]:
        """Export all memory visible to actor (per PORTABILITY_SYNC_LIFECYCLE:
        stable IDs, provenance, timestamps, version history preserved)."""
        items = self.list(actor, scope=scope, include_pending=include_pending,
                          include_expired=include_expired, limit=10000)
        for it in items:
            it["revisions"] = self.revisions(actor, it["memory_id"])
        if format not in ("json", "markdown"):
            raise ValueError("format must be 'json' or 'markdown'")
        payload: dict[str, Any] = {
            "exported_at": _utc_now(),
            "actor": self._actor_id(actor),
            "format": format,
            "count": len(items),
            "items": items,
        }
        if format == "markdown":
            lines = ["# Memory export", "",
                     f"- exported_at: {payload['exported_at']}",
                     f"- actor: {payload['actor']}", ""]
            for it in items:
                lines += [
                    f"## [{it['scope']}] {it['memory_id']}",
                    f"- content: {it['content']}",
                    f"- source: {it['source']} / provenance: {it['provenance']}",
                    f"- owner: {it['owner_id']}  workspace: {it.get('workspace_id')}"
                    f"  org: {it.get('org_id')}  session: {it.get('session_id')}",
                    f"- review_status: {it['review_status']}  version: {it['version']}",
                    f"- expires_at: {it.get('expires_at')}"
                    f"  created_at: {it['created_at']}  updated_at: {it['updated_at']}",
                    "",
                ]
            payload["markdown"] = "\n".join(lines)
        return payload


class LegacyMemoryBridge:
    """Read-through bridge to the legacy account-store personal memory.

    The legacy store keeps ``user_data/<role>/<uid>/memory/memory.jsonl``
    entries ``{memory_id, content, provenance, created_at}``. This bridge
    wraps them as ``scope='personal'`` items *without* copying data: the
    ``list``/``get`` paths are pure reads; ``migrate`` performs an idempotent
    copy into the v4 store (keyed ``legacy:<memory_id>``) leaving the jsonl
    untouched, so the legacy endpoints keep working during transition.
    """

    _SOURCE_MAP = {
        "user_entry": "user_stated",
        "user": "user_stated",
        "import": "imported",
        "imported": "imported",
        "model": "inferred",
        "inferred": "inferred",
        "agent": "inferred",
    }

    def __init__(self, service: ScopedMemoryService):
        self.service = service

    @staticmethod
    def _legacy_id(memory_id: str) -> str:
        return f"legacy:{memory_id}"

    @classmethod
    def _wrap(cls, entry: Mapping[str, Any], actor: Mapping[str, Any]) -> dict[str, Any]:
        prov = str(entry.get("provenance") or "")
        source = cls._SOURCE_MAP.get(prov.strip().lower(), "user_stated")
        return {
            "memory_id": cls._legacy_id(str(entry.get("memory_id", ""))),
            "scope": "personal",
            "content": entry.get("content", ""),
            "source": source,
            "provenance": prov,
            "owner_id": actor.get("user_id"),
            "workspace_id": None,
            "org_id": actor.get("org_id"),
            "session_id": None,
            "permissions": {},
            "expires_at": None,
            "review_status": "approved" if source == "user_stated" else "pending",
            "version": 1,
            "created_at": entry.get("created_at"),
            "updated_at": entry.get("created_at"),
            "legacy": True,
        }

    def _legacy_entries(self, accounts_store: Any, user_id: str) -> list[dict[str, Any]]:
        """Read legacy entries via the accounts store (list_memory) — read only."""
        try:
            entries = accounts_store.list_memory(user_id)
        except Exception:
            return []
        return [e for e in entries if isinstance(e, dict)]

    def list(self, actor: Mapping[str, Any],
             accounts_store: Any) -> list[dict[str, Any]]:
        """Legacy personal memories wrapped as scope=personal (read-only)."""
        uid = ScopedMemoryService._actor_id(actor)
        return [self._wrap(e, actor) for e in self._legacy_entries(accounts_store, uid)]

    def get(self, actor: Mapping[str, Any], memory_id: str,
            accounts_store: Any) -> dict[str, Any] | None:
        """Fetch one legacy entry by its ``legacy:<id>`` wrapper id."""
        raw = memory_id[len("legacy:"):] if memory_id.startswith("legacy:") else memory_id
        for entry in self._legacy_entries(accounts_store, ScopedMemoryService._actor_id(actor)):
            if str(entry.get("memory_id")) == raw:
                return self._wrap(entry, actor)
        return None

    def migrate(self, actor: Mapping[str, Any], accounts_store: Any,
                *, dry_run: bool = False) -> dict[str, Any]:
        """Idempotently copy legacy personal memories into the v4 store.

        Non-destructive: the legacy ``memory.jsonl`` is never modified, and
        re-running is safe (existing ``legacy:<id>`` rows are skipped).
        """
        uid = ScopedMemoryService._actor_id(actor)
        existing = {
            it["memory_id"]
            for it in self.service.list(actor, scope="personal",
                                       include_pending=True, include_expired=True,
                                       limit=10000)
        }
        copied, skipped = 0, 0
        for entry in self._legacy_entries(accounts_store, uid):
            wid = self._legacy_id(str(entry.get("memory_id", "")))
            if wid in existing:
                skipped += 1
                continue
            if dry_run:
                copied += 1
                continue
            self.service.create(
                actor,
                str(entry.get("content", "")),
                scope="personal",
                source=self._SOURCE_MAP.get(
                    str(entry.get("provenance") or "").strip().lower(),
                    "user_stated"),
                provenance=str(entry.get("provenance") or "legacy account store"),
                memory_id=wid,
            )
            copied += 1
        return {"user_id": uid, "copied": copied, "skipped": skipped,
                "dry_run": dry_run}
