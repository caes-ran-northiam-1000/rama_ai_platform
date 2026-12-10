"""EvidenceLedgerService — append-only, tamper-evident evidence ledger.

Implements the master-v4 evidence-ledger direction
(``docs/v4/packages/master_v4/05_DATA_AND_KNOWLEDGE/
EVIDENCE_LEDGER_AND_SOURCE_INTELLIGENCE.md``): every evidence entry points at
a stable object (claim, source_version, mission or run), carries a precise
locator plus content hash, records how the evidence was extracted, and is
chained to its predecessor by hash so later edits are detectable.

Storage is a dedicated SQLite file (default ``data/v4_evidence.sqlite3``,
overridable via ``RAMA_DATA_ROOT`` or an explicit path) — separate from
``platform.sqlite3`` so the ledger can be backed up/audited on its own.
One shared connection guarded by an ``RLock`` (same convention as
``v4.owis.evidence.EvidenceService``).

Append-only contract: rows are never updated or deleted through the public
API. ``review_status`` transitions are recorded as *new* entries (e.g. a
``supersedes`` entry or a re-review note) rather than rewriting history;
``verify_chain`` recomputes every ``entry_hash`` from ``prev_hash`` forward.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from ... import dbutil
from ._common import canonical_json, default_db_path, dumps, loads, sha256_hex, utcnow_iso

# Object vocabulary from the task spec / canonical object model.
OBJECT_TYPES = frozenset({"claim", "source_version", "mission", "run"})

# Relation vocabulary from master_v4 contracts.EvidenceLink, extended with
# lineage relations required by the evidence-ledger spec (derives_from /
# supersedes for source lineage and retraction handling).
ENTRY_TYPES = frozenset({
    "supports", "refutes", "qualifies", "mentions", "derives_from", "supersedes",
})

REVIEW_STATUSES = frozenset({"unreviewed", "accepted", "rejected", "needs_review"})

GENESIS_HASH = "0" * 64

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_evidence_entries (
    entry_id TEXT PRIMARY KEY,
    object_type TEXT NOT NULL,
    object_id TEXT NOT NULL,
    entry_type TEXT NOT NULL,
    locator_json TEXT NOT NULL DEFAULT '{}',
    content_hash TEXT,
    extraction_method TEXT NOT NULL,
    extraction_version TEXT,
    actor_json TEXT NOT NULL DEFAULT '{}',
    detail_json TEXT NOT NULL DEFAULT '{}',
    review_status TEXT NOT NULL DEFAULT 'unreviewed',
    created_at TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL,
    tenant_id TEXT,
    workspace_id TEXT,
    owner_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4ev_object
    ON v4_evidence_entries(object_type, object_id, created_at);
CREATE INDEX IF NOT EXISTS idx_v4ev_type
    ON v4_evidence_entries(entry_type);
CREATE INDEX IF NOT EXISTS idx_v4ev_review
    ON v4_evidence_entries(review_status);
CREATE INDEX IF NOT EXISTS idx_v4ev_created
    ON v4_evidence_entries(created_at);
CREATE INDEX IF NOT EXISTS idx_v4ev_scope
    ON v4_evidence_entries(tenant_id, workspace_id, owner_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_v4ev_hash
    ON v4_evidence_entries(entry_hash);
"""

# Access-scope columns added after the first release (EVD-002). They are
# deliberately NOT part of ``_HASH_FIELDS``: they are authorization
# metadata resolved at request time, not evidence content — and keeping
# them out of the hash preserves verifiability of entries written before
# the columns existed (their stored ``entry_hash`` must still recompute).
_SCOPE_COLUMNS = ("tenant_id", "workspace_id", "owner_id")

# Columns that feed the entry hash, in canonical order. ``entry_hash`` itself
# is excluded; everything else (including ``prev_hash``) is covered.
_HASH_FIELDS = (
    "entry_id", "object_type", "object_id", "entry_type", "locator",
    "content_hash", "extraction_method", "extraction_version", "actor",
    "detail", "review_status", "created_at", "prev_hash",
)


def _entry_hash_fields(row: Mapping[str, Any]) -> dict[str, Any]:
    return {field: row.get(field) for field in _HASH_FIELDS}


def compute_entry_hash(fields: Mapping[str, Any]) -> str:
    """SHA-256 over the canonical JSON of an entry's hashed fields.

    Only :data:`_HASH_FIELDS` participate — extra keys (e.g. ``entry_hash``
    on a decoded row) are ignored so append-time and verify-time hashing
    agree.
    """
    return sha256_hex(canonical_json(_entry_hash_fields(fields)))


class EvidenceLedgerService:
    """Append-only evidence ledger with a SHA-256 hash chain.

    Parameters
    ----------
    path:
        SQLite file path. ``None`` resolves via
        :func:`_common.default_db_path` (``data/v4_evidence.sqlite3``).
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = dbutil.open_store(
            self.path, store="v4.evidence.ledger", schema_version=1,
            check_same_thread=False, row_factory=sqlite3.Row, wal=True)
        self._connection.executescript(_SCHEMA)
        self._migrate()
        self._connection.commit()

    def _migrate(self) -> None:
        """Additive column migration for pre-scope ledger databases.

        ``CREATE TABLE IF NOT EXISTS`` cannot add columns to an existing
        table, so scope columns are ``ALTER TABLE``-ed in when missing.
        """
        existing = {
            row[1] for row in self._connection.execute(
                "PRAGMA table_info(v4_evidence_entries)").fetchall()
        }
        for column in _SCOPE_COLUMNS:
            if column not in existing:
                self._connection.execute(
                    f"ALTER TABLE v4_evidence_entries ADD COLUMN {column} TEXT")
        self._connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_v4ev_scope "
            "ON v4_evidence_entries(tenant_id, workspace_id, owner_id)")

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    # -- hashing ---------------------------------------------------------------

    def _head_hash(self) -> str:
        row = self._connection.execute(
            "SELECT entry_hash FROM v4_evidence_entries "
            "ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        return row["entry_hash"] if row else GENESIS_HASH

    # -- writes ------------------------------------------------------------------

    def append(
        self,
        object_type: str,
        object_id: str,
        entry_type: str,
        *,
        locator: Mapping[str, Any] | None = None,
        content_hash: str | None = None,
        extraction_method: str,
        extraction_version: str | None = None,
        actor: Any = None,
        detail: Mapping[str, Any] | None = None,
        review_status: str = "unreviewed",
        tenant_id: str | None = None,
        workspace_id: str | None = None,
        owner_id: str | None = None,
        entry_id: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        """Append one evidence entry to the chain.

        ``object_type`` ∈ :data:`OBJECT_TYPES`; ``entry_type`` ∈
        :data:`ENTRY_TYPES`. ``locator`` should identify the precise span
        (page, section, char offsets, timestamp, table/figure ref — see
        EVIDENCE_LEDGER_AND_SOURCE_INTELLIGENCE.md "Evidence links").
        """
        if object_type not in OBJECT_TYPES:
            raise ValueError(
                f"object_type must be one of {sorted(OBJECT_TYPES)}")
        if entry_type not in ENTRY_TYPES:
            raise ValueError(
                f"entry_type must be one of {sorted(ENTRY_TYPES)}")
        if review_status not in REVIEW_STATUSES:
            raise ValueError(
                f"review_status must be one of {sorted(REVIEW_STATUSES)}")
        if not object_id:
            raise ValueError("object_id is required")
        if not extraction_method:
            raise ValueError("extraction_method is required")

        entry = {
            "entry_id": entry_id or uuid.uuid4().hex,
            "object_type": object_type,
            "object_id": str(object_id),
            "entry_type": entry_type,
            "locator": dict(locator or {}),
            "content_hash": content_hash,
            "extraction_method": extraction_method,
            "extraction_version": extraction_version,
            "actor": actor if isinstance(actor, dict) else (
                {"id": str(actor)} if actor else {}),
            "detail": dict(detail or {}),
            "review_status": review_status,
            "created_at": timestamp or utcnow_iso(),
            # Access scope — stored for filtering, excluded from the hash
            # (see _SCOPE_COLUMNS note above).
            "tenant_id": tenant_id or None,
            "workspace_id": workspace_id or None,
            "owner_id": owner_id or None,
        }
        with self._lock:
            entry["prev_hash"] = self._head_hash()
            entry["entry_hash"] = compute_entry_hash(entry)
            self._connection.execute(
                """
                INSERT INTO v4_evidence_entries
                (entry_id, object_type, object_id, entry_type, locator_json,
                 content_hash, extraction_method, extraction_version,
                 actor_json, detail_json, review_status, created_at,
                 prev_hash, entry_hash, tenant_id, workspace_id, owner_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry["entry_id"], entry["object_type"], entry["object_id"],
                    entry["entry_type"], dumps(entry["locator"]),
                    entry["content_hash"], entry["extraction_method"],
                    entry["extraction_version"], dumps(entry["actor"]),
                    dumps(entry["detail"]), entry["review_status"],
                    entry["created_at"], entry["prev_hash"], entry["entry_hash"],
                    entry["tenant_id"], entry["workspace_id"], entry["owner_id"],
                ),
            )
            self._connection.commit()
        return dict(entry)

    # -- reads -------------------------------------------------------------------

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["locator"] = loads(d.pop("locator_json"), {})
        d["actor"] = loads(d.pop("actor_json"), {})
        d["detail"] = loads(d.pop("detail_json"), {})
        return d

    def get(self, entry_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM v4_evidence_entries WHERE entry_id = ?",
                (entry_id,),
            ).fetchone()
        return self._decode(row) if row else None

    def head(self) -> str:
        """Current chain head hash (genesis hash when the ledger is empty)."""
        with self._lock:
            return self._head_hash()

    def count(self) -> int:
        with self._lock:
            return int(self._connection.execute(
                "SELECT COUNT(*) FROM v4_evidence_entries").fetchone()[0])

    def list_entries(
        self,
        *,
        object_type: str | None = None,
        object_id: str | None = None,
        entry_type: str | None = None,
        review_status: str | None = None,
        since: str | None = None,
        limit: int = 500,
        tenant_id: str | None = None,
        include_legacy_tenant: bool = False,
        owner_id: str | None = None,
        workspace_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        """List entries, optionally access-scoped.

        Scope parameters (EVD-002):

        - ``tenant_id`` restricts to one tenant; ``include_legacy_tenant``
          also admits rows written before scope columns existed
          (``tenant_id IS NULL``).
        - ``owner_id`` + ``workspace_ids`` together form the member-visible
          clause ``(owner_id = ? OR workspace_id IN (...))`` — pass
          ``workspace_ids=()`` for owner-only visibility. When both are
          ``None`` no ownership clause is applied (admin/tenant-wide reads
          should still pass ``tenant_id``).
        """
        clauses: list[str] = []
        args: list[Any] = []
        for column, value in (
            ("object_type", object_type),
            ("object_id", object_id),
            ("entry_type", entry_type),
            ("review_status", review_status),
        ):
            if value:
                clauses.append(f"{column} = ?")
                args.append(value)
        if since:
            clauses.append("created_at >= ?")
            args.append(since)
        if tenant_id is not None:
            if include_legacy_tenant:
                clauses.append("(tenant_id = ? OR tenant_id IS NULL)")
            else:
                clauses.append("tenant_id = ?")
            args.append(tenant_id)
        if owner_id is not None or workspace_ids is not None:
            inner: list[str] = []
            if owner_id is not None:
                inner.append("owner_id = ?")
                args.append(owner_id)
            ws = list(workspace_ids or [])
            if ws:
                marks = ",".join("?" for _ in ws)
                inner.append(f"workspace_id IN ({marks})")
                args.extend(ws)
            if inner:
                clauses.append("(" + " OR ".join(inner) + ")")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(int(limit), 5000))
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM v4_evidence_entries {where} "  # noqa: S608
                "ORDER BY rowid ASC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def entries_for_object(
        self, object_type: str, object_id: str
    ) -> list[dict[str, Any]]:
        return self.list_entries(object_type=object_type, object_id=object_id)

    # -- integrity -----------------------------------------------------------------

    def verify_chain(self) -> dict[str, Any]:
        """Recompute the hash chain from genesis to head.

        Returns ``{"ok", "checked", "head", "first_bad_entry_id",
        "expected_hash", "actual_hash"}``. ``ok`` is True only when every
        stored ``entry_hash`` matches the recomputed value and every
        ``prev_hash`` links to the preceding row.
        """
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM v4_evidence_entries ORDER BY rowid ASC"
            ).fetchall()
        expected_prev = GENESIS_HASH
        checked = 0
        for row in rows:
            entry = self._decode(row)
            if entry["prev_hash"] != expected_prev:
                return {
                    "ok": False,
                    "checked": checked,
                    "head": expected_prev,
                    "first_bad_entry_id": entry["entry_id"],
                    "expected_hash": expected_prev,
                    "actual_hash": entry["prev_hash"],
                    "reason": "prev_hash_mismatch",
                }
            recomputed = compute_entry_hash(entry)
            if recomputed != entry["entry_hash"]:
                return {
                    "ok": False,
                    "checked": checked,
                    "head": expected_prev,
                    "first_bad_entry_id": entry["entry_id"],
                    "expected_hash": recomputed,
                    "actual_hash": entry["entry_hash"],
                    "reason": "entry_hash_mismatch",
                }
            expected_prev = entry["entry_hash"]
            checked += 1
        return {
            "ok": True,
            "checked": checked,
            "head": expected_prev,
            "first_bad_entry_id": None,
            "expected_hash": expected_prev,
            "actual_hash": expected_prev,
            "reason": None,
        }
