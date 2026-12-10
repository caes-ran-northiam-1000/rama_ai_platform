"""Server-side remote-data approvals for OWIS (SEC-002).

Replaces caller-asserted ``private_excerpt_approved`` /
``restricted_approved`` request flags with a durable, server-verified
approval record. An approval binds:

- ``approval_id`` — unguessable reference the client may present;
- ``actor_id`` — the principal allowed to *use* the approval;
- ``approver_id`` — the principal that granted it (server-side issuer);
- ``tenant_id`` / ``workspace_id`` — scope bindings;
- ``categories`` — which data categories it covers
  (``"private_excerpt"``, ``"restricted"``);
- ``provider_names`` — provider allowlist the approval covers
  (``"*"`` wildcard permitted explicitly);
- ``payload_hash`` — hash of the exact outbound payload; a modified query
  invalidates the approval;
- ``purpose`` — recorded justification;
- ``expires_at`` / ``max_uses`` / ``uses`` — bounded-use policy;
- ``revoked`` — revocation state.

The service is the only authority: :meth:`RemoteDataApprovalService.verify`
checks every binding and consumes one use atomically. There is deliberately
no HTTP route that lets a caller mint approvals for themselves — issuance
is an administrative/server-side operation (see ``routers/v4_owis.py``
admin endpoints which require ``is_admin``).

Storage
-------
``SqliteRemoteDataApprovalStore`` persists approvals in their own sqlite
file (``<data_root>/owis/remote_data_approvals.sqlite3``) so they survive
restarts. ``InMemoryRemoteDataApprovalStore`` is the test/default fallback.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Protocol

from ... import dbutil

#: Data categories an approval can cover (``contracts.DataCategory`` values).
CATEGORY_PRIVATE_EXCERPT = "private_excerpt"
CATEGORY_RESTRICTED = "restricted"
VALID_CATEGORIES = frozenset({CATEGORY_PRIVATE_EXCERPT, CATEGORY_RESTRICTED})

#: Provider wildcard — an approval may explicitly cover every provider.
PROVIDER_WILDCARD = "*"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def payload_hash_for_plan(original_query: str,
                          rewritten_queries: Iterable[str] = ()) -> str:
    """Hash the exact outbound payload an approval is bound to.

    Covers the original query plus every rewritten variant the planner may
    dispatch — any material change to the payload yields a different hash
    and invalidates the approval.
    """
    blob = json.dumps(
        {"q": str(original_query or ""),
         "r": [str(q) for q in (rewritten_queries or [])]},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass
class RemoteDataApproval:
    """One server-issued remote-data approval record."""

    approval_id: str
    tenant_id: str
    workspace_id: str
    actor_id: str            # principal permitted to use this approval
    approver_id: str         # principal that issued it
    categories: tuple[str, ...]
    provider_names: tuple[str, ...]
    payload_hash: str
    purpose: str = ""
    max_uses: int = 1
    uses: int = 0
    expires_at: datetime | None = None
    revoked: bool = False
    created_at: datetime = field(default_factory=utcnow)

    def expired(self, now: datetime | None = None) -> bool:
        if self.expires_at is None:
            return False
        now = now or utcnow()
        exp = self.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return exp <= now

    def exhausted(self) -> bool:
        return self.uses >= max(1, int(self.max_uses))

    def as_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "tenant_id": self.tenant_id,
            "workspace_id": self.workspace_id,
            "actor_id": self.actor_id,
            "approver_id": self.approver_id,
            "categories": list(self.categories),
            "provider_names": list(self.provider_names),
            "payload_hash": self.payload_hash,
            "purpose": self.purpose,
            "max_uses": self.max_uses,
            "uses": self.uses,
            "expires_at": _iso(self.expires_at),
            "revoked": self.revoked,
            "created_at": _iso(self.created_at),
        }


class RemoteDataApprovalStore(Protocol):
    """Persistence contract for approval records."""

    def put(self, approval: RemoteDataApproval) -> None: ...
    def get(self, approval_id: str) -> RemoteDataApproval | None: ...
    def try_consume(self, approval_id: str) -> bool:
        """Atomically increment ``uses`` iff not revoked/exhausted."""
        ...
    def revoke(self, approval_id: str) -> bool: ...


class InMemoryRemoteDataApprovalStore:
    """Default store — tests and ephemeral deployments."""

    def __init__(self) -> None:
        self._items: dict[str, RemoteDataApproval] = {}
        self._lock = threading.RLock()

    def put(self, approval: RemoteDataApproval) -> None:
        with self._lock:
            self._items[approval.approval_id] = approval

    def get(self, approval_id: str) -> RemoteDataApproval | None:
        with self._lock:
            return self._items.get(str(approval_id))

    def try_consume(self, approval_id: str) -> bool:
        with self._lock:
            ap = self._items.get(str(approval_id))
            if ap is None or ap.revoked or ap.exhausted() or ap.expired():
                return False
            ap.uses += 1
            return True

    def revoke(self, approval_id: str) -> bool:
        with self._lock:
            ap = self._items.get(str(approval_id))
            if ap is None:
                return False
            ap.revoked = True
            return True


_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_remote_data_approvals (
    approval_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    approver_id TEXT NOT NULL,
    categories_json TEXT NOT NULL,
    provider_names_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT '',
    max_uses INTEGER NOT NULL DEFAULT 1,
    uses INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT,
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_rda_scope
    ON v4_remote_data_approvals(tenant_id, workspace_id, actor_id);
"""


def _ap_from_row(row: sqlite3.Row) -> RemoteDataApproval:
    return RemoteDataApproval(
        approval_id=row["approval_id"],
        tenant_id=row["tenant_id"],
        workspace_id=row["workspace_id"],
        actor_id=row["actor_id"],
        approver_id=row["approver_id"],
        categories=tuple(json.loads(row["categories_json"] or "[]")),
        provider_names=tuple(json.loads(row["provider_names_json"] or "[]")),
        payload_hash=row["payload_hash"],
        purpose=row["purpose"] or "",
        max_uses=int(row["max_uses"] or 1),
        uses=int(row["uses"] or 0),
        expires_at=_parse_iso(row["expires_at"]),
        revoked=bool(row["revoked"]),
        created_at=_parse_iso(row["created_at"]) or utcnow(),
    )


class SqliteRemoteDataApprovalStore:
    """Durable approval store — survives process restarts."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = dbutil.open_store(
            self._path, store="owis.approvals", schema_version=1,
            check_same_thread=False, row_factory=sqlite3.Row, wal=True)
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def put(self, approval: RemoteDataApproval) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO v4_remote_data_approvals("
                "approval_id,tenant_id,workspace_id,actor_id,approver_id,"
                "categories_json,provider_names_json,payload_hash,purpose,"
                "max_uses,uses,expires_at,revoked,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (approval.approval_id, approval.tenant_id,
                 approval.workspace_id, approval.actor_id,
                 approval.approver_id,
                 json.dumps(list(approval.categories)),
                 json.dumps(list(approval.provider_names)),
                 approval.payload_hash, approval.purpose,
                 int(approval.max_uses), int(approval.uses),
                 _iso(approval.expires_at), int(approval.revoked),
                 _iso(approval.created_at)))
            self._conn.commit()

    def get(self, approval_id: str) -> RemoteDataApproval | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM v4_remote_data_approvals WHERE approval_id=?",
                (str(approval_id),)).fetchone()
        return _ap_from_row(row) if row is not None else None

    def try_consume(self, approval_id: str) -> bool:
        """Atomic bounded-use consume: single guarded UPDATE."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE v4_remote_data_approvals SET uses=uses+1 "
                "WHERE approval_id=? AND revoked=0 AND uses<max_uses "
                "AND (expires_at IS NULL OR expires_at > ?)",
                (str(approval_id), utcnow().isoformat()))
            self._conn.commit()
            return cur.rowcount == 1

    def revoke(self, approval_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE v4_remote_data_approvals SET revoked=1 "
                "WHERE approval_id=?", (str(approval_id),))
            self._conn.commit()
            return cur.rowcount == 1

    def list(self, *, tenant_id: str | None = None,
             workspace_id: str | None = None,
             actor_id: str | None = None,
             limit: int = 200) -> list[RemoteDataApproval]:
        where, args = [], []
        if tenant_id:
            where.append("tenant_id=?")
            args.append(str(tenant_id))
        if workspace_id:
            where.append("workspace_id=?")
            args.append(str(workspace_id))
        if actor_id:
            where.append("actor_id=?")
            args.append(str(actor_id))
        sql = "SELECT * FROM v4_remote_data_approvals"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 1000)))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [_ap_from_row(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # noqa: BLE001
                pass


class RemoteDataApprovalService:
    """Issue/verify/revoke remote-data approvals.

    ``verify`` is the ONLY path that can authorize a sensitive outbound
    call; it enforces every binding and consumes one bounded use.
    """

    def __init__(self, store: RemoteDataApprovalStore | None = None,
                 clock=utcnow) -> None:
        self.store = store or InMemoryRemoteDataApprovalStore()
        self._clock = clock

    # -- issuance (server-side only) -------------------------------------
    def issue(self, *, tenant_id: str, workspace_id: str, actor_id: str,
              approver_id: str, categories: Iterable[str],
              provider_names: Iterable[str], payload_hash: str,
              purpose: str = "", max_uses: int = 1,
              expires_at: datetime | None = None,
              approval_id: str | None = None) -> RemoteDataApproval:
        cats = tuple(sorted({str(c) for c in categories}))
        bad = [c for c in cats if c not in VALID_CATEGORIES]
        if bad:
            raise ValueError(f"unknown approval categories: {bad}")
        if not cats:
            raise ValueError("at least one category is required")
        providers = tuple(sorted({str(p) for p in provider_names}))
        if not providers:
            raise ValueError("at least one provider (or '*') is required")
        if not str(payload_hash or "").strip():
            raise ValueError("payload_hash is required")
        approval = RemoteDataApproval(
            approval_id=approval_id or f"rda_{uuid.uuid4().hex[:20]}",
            tenant_id=str(tenant_id or ""),
            workspace_id=str(workspace_id or ""),
            actor_id=str(actor_id or ""),
            approver_id=str(approver_id or ""),
            categories=cats,
            provider_names=providers,
            payload_hash=str(payload_hash),
            purpose=str(purpose or "")[:500],
            max_uses=max(1, int(max_uses)),
            expires_at=expires_at,
        )
        self.store.put(approval)
        return approval

    # -- verification ------------------------------------------------------
    def verify(self, approval_id: str | None, *, actor_id: str,
               workspace_id: str, tenant_id: str = "",
               providers: Iterable[str] = (),
               payload_hash: str, category: str,
               consume: bool = True) -> RemoteDataApproval | None:
        """Return the approval iff EVERY binding holds; else ``None``.

        ``consume=True`` atomically spends one use on success — call once
        per authorized outbound dispatch.
        """
        if not approval_id:
            return None
        ap = self.store.get(str(approval_id))
        if ap is None:
            return None
        # --- bindings -----------------------------------------------------
        if ap.revoked or ap.expired(self._clock()):
            return None
        if ap.exhausted():
            return None
        if ap.actor_id and ap.actor_id != str(actor_id):
            return None
        if ap.workspace_id and ap.workspace_id != str(workspace_id):
            return None
        # Tenant binding is enforced whenever the approval records one; a
        # caller presenting no tenant can never satisfy a tenant-scoped
        # approval (fail closed).
        if ap.tenant_id and ap.tenant_id != str(tenant_id or ""):
            return None
        if category not in ap.categories:
            return None
        if ap.payload_hash != str(payload_hash):
            return None
        wanted = {str(p) for p in (providers or ())}
        allowed = set(ap.provider_names)
        if PROVIDER_WILDCARD not in allowed and not wanted.issubset(allowed):
            return None
        if consume and not self.store.try_consume(ap.approval_id):
            return None
        if not consume:
            # Peek path still must not race past exhaustion.
            fresh = self.store.get(ap.approval_id)
            if fresh is None or fresh.exhausted() or fresh.revoked \
                    or fresh.expired(self._clock()):
                return None
        return ap

    # -- administration ------------------------------------------------------
    def get(self, approval_id: str) -> RemoteDataApproval | None:
        return self.store.get(str(approval_id))

    def revoke(self, approval_id: str) -> bool:
        return self.store.revoke(str(approval_id))

    def list(self, **filters: Any) -> list[RemoteDataApproval]:
        if hasattr(self.store, "list"):
            return list(self.store.list(**filters))  # type: ignore[attr-defined]
        return []


__all__ = [
    "RemoteDataApproval",
    "RemoteDataApprovalService",
    "RemoteDataApprovalStore",
    "InMemoryRemoteDataApprovalStore",
    "SqliteRemoteDataApprovalStore",
    "payload_hash_for_plan",
    "CATEGORY_PRIVATE_EXCERPT",
    "CATEGORY_RESTRICTED",
    "VALID_CATEGORIES",
    "PROVIDER_WILDCARD",
]
