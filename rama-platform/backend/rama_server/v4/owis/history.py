"""Search history + saved searches for the OWIS web-search surface.

Backs the OW-019 requirement ("search history, saved searches and reusable
research plans") on top of the additive platform schema table
``v4_web_searches`` (see ``rama_server.platform_db._V4_SCHEMA``)::

    v4_web_searches(id, tenant_id, workspace_id, owner_id, query, provider,
                    status, result_count, error, created_at, completed_at)

This module owns two pieces of *additional* state, created lazily and
idempotently on first use (never alters shared tables):

``v4_search_history_meta``
    Per-search redaction metadata. Queries matching sensitive patterns
    (credentials, tokens, card/ID numbers, contact PII beyond an email
    handle, etc.) are flagged ``sensitive=1`` and a ``redacted_query``
    display copy is stored here. GOV-002: ``v4_web_searches.query`` itself
    stores only the redacted form for sensitive queries — the raw text is
    never persisted. Reads return the stored (redacted) query plus the
    redaction view; ``sensitive`` tells callers the original was masked.

``v4_saved_searches``
    Named, reusable saved searches scoped by ``(tenant_id, workspace_id,
    owner_id)`` with an optional provider and JSON filter blob.

Scoping rules
-------------
- History reads are always filtered by ``workspace_id`` + ``owner_id``
  (user). ``workspace_id=None`` rows are visible only to callers that
  explicitly pass ``workspace_id=None`` (platform-global history).
- Deletes are owner-scoped: a user can only delete their own rows.
- Saved searches are fully CRUD-scoped per workspace+user.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, UTC
from typing import Any
from collections.abc import Mapping

# ---------------------------------------------------------------------------
# Sensitive-pattern detection
# ---------------------------------------------------------------------------
# Ordered (name, compiled-regex) pairs. A query matching ANY pattern is
# flagged sensitive; the *display* copy masks the matched span(s) while
# preserving enough context to recognise the query.
_SENSITIVE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{8,}")),
    ("api_key_assignment", re.compile(
        r"(?i)\b(?:api[_-]?key|apikey|access[_-]?token|secret|password|"
        r"passwd|pwd)\b\s*[:=]\s*\S+")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."
                       r"[A-Za-z0-9_-]{5,}\b")),
    ("credit_card", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
)

# Whole-query redaction for the most severe classes: never echo even a
# masked fragment for credential material.
_FULL_REDACT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:api[_-]?key|apikey|access[_-]?token|secret|"
               r"password|passwd|pwd)\b\s*[:=]\s*\S+"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."
               r"[A-Za-z0-9_-]{5,}\b"),
)

REDACTED = "[redacted]"
MAX_QUERY_LEN = 2000
MAX_NAME_LEN = 200
DEFAULT_LIMIT = 50
MAX_LIMIT = 200

_OWN_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_search_history_meta (
    search_id TEXT PRIMARY KEY,
    sensitive INTEGER NOT NULL DEFAULT 0,
    sensitive_kinds TEXT NOT NULL DEFAULT '[]',
    redacted_query TEXT
);
CREATE TABLE IF NOT EXISTS v4_saved_searches (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    owner_id TEXT NOT NULL,
    name TEXT NOT NULL,
    query TEXT NOT NULL,
    provider TEXT,
    filters_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_saved_searches_scope
    ON v4_saved_searches(tenant_id, workspace_id, owner_id);
CREATE INDEX IF NOT EXISTS idx_v4_saved_searches_updated
    ON v4_saved_searches(updated_at);
"""


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def classify_query(query: str) -> dict[str, Any]:
    """Return ``{"sensitive": bool, "kinds": [...], "redacted": str}``.

    ``redacted`` masks each sensitive span; queries containing credential
    material are replaced wholesale with ``[redacted]``.
    """
    text = str(query or "")
    kinds: list[str] = []
    for name, pattern in _SENSITIVE_PATTERNS:
        if pattern.search(text):
            kinds.append(name)
    if not kinds:
        return {"sensitive": False, "kinds": [], "redacted": text}
    # Private-key material is never echoed back in any form — wholesale
    # redaction (a BEGIN marker alone proves key material is present).
    if "private_key" in kinds:
        return {"sensitive": True, "kinds": kinds, "redacted": REDACTED}
    redacted = text
    for pattern in _FULL_REDACT_PATTERNS:
        redacted = pattern.sub(REDACTED, redacted)
    # Mask remaining sensitive spans (emails, card/ID numbers, bearer
    # tokens) without touching ordinary query words.
    for name, pattern in _SENSITIVE_PATTERNS:
        if name in {"api_key_assignment", "private_key", "jwt"}:
            continue  # already handled (possibly wholesale) above
        redacted = pattern.sub(REDACTED, redacted)
    return {"sensitive": True, "kinds": kinds, "redacted": redacted}


def _row_to_dict(row: sqlite3.Row,
                 meta: Mapping[str, Any] | None = None) -> dict[str, Any]:
    sensitive = bool(meta.get("sensitive")) if meta else False
    redacted = (meta.get("redacted_query") if meta else None) or row["query"]
    return {
        "id": row["id"],
        "tenant_id": row["tenant_id"],
        "workspace_id": row["workspace_id"],
        "owner_id": row["owner_id"],
        "query": row["query"],
        "provider": row["provider"],
        "status": row["status"],
        "result_count": row["result_count"],
        "error": row["error"],
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
        # redaction view — render this instead of ``query`` when flagged
        "sensitive": sensitive,
        "sensitive_kinds": (json.loads(meta["sensitive_kinds"])
                            if meta and meta.get("sensitive_kinds") else []),
        "redacted_query": redacted,
    }


def _saved_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    try:
        filters = json.loads(row["filters_json"] or "{}")
    except (TypeError, ValueError):
        filters = {}
    sensitive = classify_query(row["query"])
    return {
        "id": row["id"],
        "tenant_id": row["tenant_id"],
        "workspace_id": row["workspace_id"],
        "owner_id": row["owner_id"],
        "name": row["name"],
        "query": row["query"],
        "provider": row["provider"],
        "filters": filters,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "sensitive": sensitive["sensitive"],
        "redacted_query": sensitive["redacted"],
    }


class SearchHistoryService:
    """Search history + saved searches over ``v4_web_searches``.

    ``db`` must provide ``connect()`` -> context manager yielding a
    ``sqlite3.Connection`` with ``row_factory = sqlite3.Row`` (the
    ``PlatformDB`` contract).
    """

    def __init__(self, db: Any) -> None:
        self._db = db
        self._lock = threading.RLock()
        self._ensure_schema()

    # -- schema ---------------------------------------------------------------

    def _ensure_schema(self) -> None:
        with self._lock, self._db.connect() as c:
            c.executescript(_OWN_SCHEMA)

    # -- history: record --------------------------------------------------------

    def record_search(self, *, tenant_id: str, owner_id: str, query: str,
                      provider: str, workspace_id: str | None = None,
                      search_id: str | None = None,
                      status: str = "pending",
                      result_count: int | None = None,
                      error: str | None = None,
                      created_at: str | None = None,
                      completed_at: str | None = None) -> dict[str, Any]:
        """Insert a ``v4_web_searches`` row + redaction metadata.

        GOV-002: the ``query`` column stores the REDACTED display copy —
        sensitive queries are never persisted verbatim in the primary row,
        backups or diagnostic exports. ``classify_query`` runs on the raw
        input so the ``sensitive`` flag and ``sensitive_kinds`` are still
        accurate; ``redacted_query`` in the meta row mirrors the stored
        value. Idempotent on ``search_id`` when supplied (INSERT OR REPLACE
        of the meta row; the search row itself uses INSERT OR IGNORE
        semantics via a pre-check so provider pipelines can safely
        re-record).
        """
        tenant_id = str(tenant_id or "").strip()
        owner_id = str(owner_id or "").strip()
        query = str(query or "").strip()[:MAX_QUERY_LEN]
        provider = str(provider or "").strip()
        if not tenant_id:
            raise ValueError("tenant_id is required")
        if not owner_id:
            raise ValueError("owner_id is required")
        if not query:
            raise ValueError("query is required")
        if not provider:
            raise ValueError("provider is required")
        sid = search_id or _new_id("wsearch")
        now = utc_now()
        flags = classify_query(query)
        # Store only the redacted form — the raw sensitive text must not
        # persist in v4_web_searches (GOV-002). For non-sensitive queries
        # ``flags["redacted"]`` equals the input.
        stored_query = flags["redacted"] if flags["sensitive"] else query
        with self._lock, self._db.connect() as c:
            existing = c.execute(
                "SELECT id FROM v4_web_searches WHERE id=?", (sid,)).fetchone()
            if existing is None:
                c.execute(
                    "INSERT INTO v4_web_searches(id,tenant_id,workspace_id,"
                    "owner_id,query,provider,status,result_count,error,"
                    "created_at,completed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, tenant_id, workspace_id, owner_id, stored_query,
                     provider,
                     str(status or "pending"), result_count,
                     (str(error)[:2000] if error else None),
                     created_at or now, completed_at))
            else:
                # allow the pipeline to update status/result_count on re-record
                c.execute(
                    "UPDATE v4_web_searches SET status=?, result_count=?, "
                    "error=?, completed_at=COALESCE(?, completed_at) "
                    "WHERE id=?",
                    (str(status or "pending"), result_count,
                     (str(error)[:2000] if error else None),
                     completed_at, sid))
            c.execute(
                "INSERT OR REPLACE INTO v4_search_history_meta"
                "(search_id,sensitive,sensitive_kinds,redacted_query) "
                "VALUES (?,?,?,?)",
                (sid, int(flags["sensitive"]), json.dumps(flags["kinds"]),
                 flags["redacted"]))
        return self.get(sid, owner_id=owner_id)

    # -- history: read -----------------------------------------------------------

    @staticmethod
    def _scope_clauses(workspace_id: str | None, owner_id: str | None,
                       tenant_id: str | None) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if workspace_id is not None:
            clauses.append("s.workspace_id IS ?")
            args.append(workspace_id)
        if owner_id is not None:
            clauses.append("s.owner_id = ?")
            args.append(owner_id)
        if tenant_id is not None:
            clauses.append("s.tenant_id = ?")
            args.append(tenant_id)
        return (" AND ".join(clauses), args) if clauses else ("1=1", args)

    def list_history(self, *, workspace_id: str | None = None,
                     owner_id: str | None = None,
                     tenant_id: str | None = None,
                     status: str | None = None,
                     query: str | None = None,
                     limit: int = DEFAULT_LIMIT,
                     offset: int = 0) -> list[dict[str, Any]]:
        """List search history, newest first.

        Pass ``workspace_id=None`` (default) to include all workspaces the
        caller can see *for the given owner*; pass an explicit id to scope.
        ``owner_id`` should always be supplied by the API layer.
        """
        limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
        offset = max(0, int(offset or 0))
        where, args = self._scope_clauses(workspace_id, owner_id, tenant_id)
        clauses = [where]
        if status:
            clauses.append("s.status = ?")
            args.append(str(status))
        if query:
            clauses.append("s.query = ?")
            args.append(str(query))
        sql_where = " AND ".join(clauses)
        with self._lock, self._db.connect() as c:
            rows = c.execute(
                "SELECT s.*, m.sensitive AS m_sensitive, "
                "m.sensitive_kinds AS m_kinds, m.redacted_query AS m_redacted "
                "FROM v4_web_searches s "
                "LEFT JOIN v4_search_history_meta m ON m.search_id = s.id "
                f"WHERE {sql_where} "
                "ORDER BY s.created_at DESC LIMIT ? OFFSET ?",
                (*args, limit, offset)).fetchall()
        out = []
        for r in rows:
            meta = ({"sensitive": r["m_sensitive"],
                     "sensitive_kinds": r["m_kinds"],
                     "redacted_query": r["m_redacted"]}
                    if r["m_sensitive"] is not None else None)
            out.append(_row_to_dict(r, meta))
        return out

    def get(self, search_id: str, *, owner_id: str | None = None,
            workspace_id: str | None = None,
            tenant_id: str | None = None) -> dict[str, Any]:
        with self._lock, self._db.connect() as c:
            row = c.execute(
                "SELECT s.*, m.sensitive AS m_sensitive, "
                "m.sensitive_kinds AS m_kinds, m.redacted_query AS m_redacted "
                "FROM v4_web_searches s "
                "LEFT JOIN v4_search_history_meta m ON m.search_id = s.id "
                "WHERE s.id=?", (search_id,)).fetchone()
            if row is None:
                raise KeyError("search not found")
            meta = ({"sensitive": row["m_sensitive"],
                     "sensitive_kinds": row["m_kinds"],
                     "redacted_query": row["m_redacted"]}
                    if row["m_sensitive"] is not None else None)
            # enforce scope even on direct fetch
            if owner_id is not None and row["owner_id"] != owner_id:
                raise KeyError("search not found")
            if workspace_id is not None and row["workspace_id"] != workspace_id:
                raise KeyError("search not found")
            if tenant_id is not None and row["tenant_id"] != tenant_id:
                raise KeyError("search not found")
        return _row_to_dict(row, meta)

    def delete(self, search_id: str, *, owner_id: str) -> bool:
        """Delete a history row. Owner-scoped: only the owner may delete."""
        with self._lock, self._db.connect() as c:
            cur = c.execute(
                "DELETE FROM v4_web_searches WHERE id=? AND owner_id=?",
                (search_id, owner_id))
            c.execute(
                "DELETE FROM v4_search_history_meta WHERE search_id=?",
                (search_id,))
            # claim links keep their own rows; web_search_id becomes dangling
            # but the FK is informational (no cascade in platform schema).
        return cur.rowcount == 1

    # -- saved searches ------------------------------------------------------------

    def save_search(self, *, tenant_id: str, owner_id: str, name: str,
                    query: str, workspace_id: str | None = None,
                    provider: str | None = None,
                    filters: Mapping[str, Any] | None = None,
                    saved_id: str | None = None) -> dict[str, Any]:
        tenant_id = str(tenant_id or "").strip()
        owner_id = str(owner_id or "").strip()
        name = str(name or "").strip()[:MAX_NAME_LEN]
        query = str(query or "").strip()[:MAX_QUERY_LEN]
        if not tenant_id or not owner_id:
            raise ValueError("tenant_id and owner_id are required")
        if not name:
            raise ValueError("name is required")
        if not query:
            raise ValueError("query is required")
        sid = saved_id or _new_id("wsaved")
        now = utc_now()
        filters_json = json.dumps(dict(filters or {}), ensure_ascii=False,
                                  default=str)
        with self._lock, self._db.connect() as c:
            c.execute(
                "INSERT INTO v4_saved_searches(id,tenant_id,workspace_id,"
                "owner_id,name,query,provider,filters_json,created_at,"
                "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
                "query=excluded.query, provider=excluded.provider, "
                "filters_json=excluded.filters_json, "
                "updated_at=excluded.updated_at",
                (sid, tenant_id, workspace_id, owner_id, name, query,
                 (str(provider)[:100] if provider else None), filters_json,
                 now, now))
        return self.get_saved(sid, owner_id=owner_id)

    def get_saved(self, saved_id: str, *, owner_id: str | None = None,
                  workspace_id: str | None = None,
                  tenant_id: str | None = None) -> dict[str, Any]:
        with self._lock, self._db.connect() as c:
            row = c.execute(
                "SELECT * FROM v4_saved_searches WHERE id=?",
                (saved_id,)).fetchone()
        if row is None:
            raise KeyError("saved search not found")
        if owner_id is not None and row["owner_id"] != owner_id:
            raise KeyError("saved search not found")
        if workspace_id is not None and row["workspace_id"] != workspace_id:
            raise KeyError("saved search not found")
        if tenant_id is not None and row["tenant_id"] != tenant_id:
            raise KeyError("saved search not found")
        return _saved_row_to_dict(row)

    def list_saved(self, *, tenant_id: str, owner_id: str,
                   workspace_id: str | None = None,
                   limit: int = DEFAULT_LIMIT,
                   offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
        offset = max(0, int(offset or 0))
        clauses = ["tenant_id=?", "owner_id=?"]
        args: list[Any] = [tenant_id, owner_id]
        if workspace_id is not None:
            clauses.append("workspace_id IS ?")
            args.append(workspace_id)
        with self._lock, self._db.connect() as c:
            rows = c.execute(
                f"SELECT * FROM v4_saved_searches WHERE {' AND '.join(clauses)} "
                "ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                (*args, limit, offset)).fetchall()
        return [_saved_row_to_dict(r) for r in rows]

    def update_saved(self, saved_id: str, *, owner_id: str,
                     name: str | None = None, query: str | None = None,
                     provider: str | None = None,
                     filters: Mapping[str, Any] | None = None,
                     workspace_id: str | None = None) -> dict[str, Any]:
        """Patch a saved search. Only owner may update."""
        current = self.get_saved(saved_id, owner_id=owner_id)
        fields: dict[str, Any] = {"updated_at": utc_now()}
        if name is not None:
            fields["name"] = str(name).strip()[:MAX_NAME_LEN] or current["name"]
        if query is not None:
            q = str(query).strip()[:MAX_QUERY_LEN]
            if not q:
                raise ValueError("query cannot be empty")
            fields["query"] = q
        if provider is not None:
            fields["provider"] = str(provider)[:100] or None
        if filters is not None:
            fields["filters_json"] = json.dumps(dict(filters),
                                                ensure_ascii=False, default=str)
        if workspace_id is not None:
            fields["workspace_id"] = workspace_id
        sets = ", ".join(f"{k}=?" for k in fields)
        with self._lock, self._db.connect() as c:
            cur = c.execute(
                f"UPDATE v4_saved_searches SET {sets} WHERE id=? AND owner_id=?",
                (*fields.values(), saved_id, owner_id))
        if cur.rowcount != 1:
            raise KeyError("saved search not found")
        return self.get_saved(saved_id, owner_id=owner_id)

    def delete_saved(self, saved_id: str, *, owner_id: str) -> bool:
        with self._lock, self._db.connect() as c:
            cur = c.execute(
                "DELETE FROM v4_saved_searches WHERE id=? AND owner_id=?",
                (saved_id, owner_id))
        return cur.rowcount == 1

    # -- helpers ------------------------------------------------------------------

    def searches_for_saved(self, saved: Mapping[str, Any],
                           limit: int = DEFAULT_LIMIT) -> list[dict[str, Any]]:
        """Recent history rows matching a saved search's query+scope."""
        return self.list_history(
            workspace_id=saved.get("workspace_id"),
            owner_id=saved.get("owner_id"),
            tenant_id=saved.get("tenant_id"),
            query=saved.get("query"),
            limit=limit)
