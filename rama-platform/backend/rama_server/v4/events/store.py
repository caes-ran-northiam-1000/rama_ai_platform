"""SQLite-backed store for v4 domain events.

Canonical table ``v4_domain_events`` is owned by ``platform_db._SCHEMA``
(columns: event_id, tenant_id, event_type, event_version, occurred_at,
actor_json, object_type, object_id, correlation_id, idempotency_key,
payload_json, published_at — see
``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/schema_v4_direction.sql``).

This store is additive-only: on first use it runs ``CREATE TABLE/INDEX IF NOT
EXISTS`` matching the canonical shape, then PRAGMA-guarded ``ALTER TABLE``
migrations add the v4 envelope extras the canonical schema predates:
``causation_id``, ``workspace_id`` and ``scope_json`` (all nullable). If the
canonical table already exists these ALTERs are no-ops beyond the missing
columns; if this store creates the table first the extras are inline and the
canonical ``CREATE TABLE IF NOT EXISTS`` elsewhere simply no-ops.

Idempotency: a partial UNIQUE index on ``(tenant_id, idempotency_key)``
(enforced here; the canonical non-unique ``idx_v4_events_idempotency`` index
is left untouched) makes ``append`` idempotent — a duplicate append returns
the originally stored row with ``deduplicated=True``.

Accepted targets: ``PlatformDB`` (uses ``.connect()``), FastAPI
``app.state`` (``.platform``), a sqlite file path, a raw
``sqlite3.Connection`` (caller-managed transaction — no auto-commit), or a
zero-arg callable returning a connect context manager.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from ... import dbutil

# Canonical columns — must stay a subset-compatible superset of
# platform_db._SCHEMA's v4_domain_events definition.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_domain_events (
  event_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  event_version INTEGER NOT NULL,
  occurred_at TEXT NOT NULL,
  actor_json TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  correlation_id TEXT NOT NULL,
  causation_id TEXT,
  idempotency_key TEXT,
  payload_json TEXT NOT NULL,
  published_at TEXT,
  workspace_id TEXT,
  scope_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_events_object
  ON v4_domain_events(tenant_id, object_type, object_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_v4_events_tenant_type
  ON v4_domain_events(tenant_id, event_type, occurred_at);
CREATE INDEX IF NOT EXISTS idx_v4_events_correlation
  ON v4_domain_events(correlation_id);
CREATE INDEX IF NOT EXISTS idx_v4_events_occurred
  ON v4_domain_events(occurred_at);
-- unique (partial) idempotency enforcement; distinct name from the canonical
-- non-unique idx_v4_events_idempotency so both can coexist.
CREATE UNIQUE INDEX IF NOT EXISTS idx_v4_events_idem_unique
  ON v4_domain_events(tenant_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL;
"""

# Columns added on top of the canonical direction schema (additive, nullable).
_EXTRA_COLUMNS = {
    "causation_id": "TEXT",
    "workspace_id": "TEXT",
    "scope_json": "TEXT",
}

ConnectFactory = Callable[[], Any]


class EventStoreError(RuntimeError):
    """Raised for invalid events or storage failures."""


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_since(since: Any) -> str | None:
    """Accept datetime / ISO-8601 str / epoch seconds -> ISO-8601 str."""
    if since is None:
        return None
    if isinstance(since, datetime):
        dt = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    if isinstance(since, (int, float)):
        return datetime.fromtimestamp(float(since), tz=timezone.utc).isoformat()
    text = str(since).strip()
    if not text:
        return None
    try:
        return datetime.fromtimestamp(float(text), tz=timezone.utc).isoformat()
    except ValueError:
        pass
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise EventStoreError(f"invalid 'since' value: {since!r}") from exc
    return text


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    # pydantic v2 models (v4 contracts.DomainEvent/Actor/EventScope/...)
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="json")
        except TypeError:
            return dump()
    if hasattr(value, "dict") and callable(getattr(value, "dict")):
        try:
            return value.dict()
        except Exception:  # noqa: BLE001
            pass
    if hasattr(value, "__dataclass_fields__"):
        import dataclasses
        return dataclasses.asdict(value)
    if hasattr(value, "_asdict"):
        return dict(value._asdict())
    try:
        return {k: getattr(value, k) for k in dir(value) if not k.startswith("_")}
    except Exception as exc:  # noqa: BLE001
        raise EventStoreError(f"cannot serialize {type(value).__name__} to dict") from exc


class EventStore:
    """Append/query facade over ``v4_domain_events``.

    Parameters
    ----------
    connect:
        Zero-arg callable returning a context manager that yields a
        ``sqlite3.Connection`` — same shape as ``PlatformDB.connect``.
    """

    _PATH_KWARGS = ("db_path", "path", "sqlite_path", "database",
                    "db_file", "filename", "db", "connection")

    def __init__(self, connect: ConnectFactory | Any = None, **kwargs: Any):
        source = connect
        if source is None:
            for key in self._PATH_KWARGS:
                if kwargs.get(key) is not None:
                    source = kwargs[key]
                    break
        self._connect = self._resolve_connect(source)
        self._ensure_schema()

    @staticmethod
    def _resolve_connect(source: Any) -> ConnectFactory:
        """Normalize any supported target into a connect callable."""
        if source is None:
            raise TypeError("EventStore requires a connect/path/db source")
        if isinstance(source, EventStore):
            return source._connect
        if isinstance(source, (str, Path)):
            return EventStore.for_path(source)._connect
        if isinstance(source, sqlite3.Connection):
            return EventStore.for_connection(source)._connect
        if hasattr(source, "connect"):
            return source.connect
        if callable(source):
            return source
        raise TypeError(
            f"EventStore cannot use source of type {type(source).__name__}")

    # ---- construction helpers -------------------------------------------------
    @classmethod
    def for_platform_db(cls, db: Any) -> "EventStore":
        """Wrap an existing ``PlatformDB`` (uses its ``.connect()``)."""
        if db is None or not hasattr(db, "connect"):
            raise EventStoreError("expected a PlatformDB-like object with .connect()")
        return cls(db.connect)

    @classmethod
    def for_path(cls, path: str | Path) -> "EventStore":
        """Open (creating if needed) a standalone sqlite file."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        @contextmanager
        def _connect() -> Iterator[sqlite3.Connection]:
            conn = dbutil.connect(path, timeout=10, wal=True,
                                  row_factory=sqlite3.Row)
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

        store = cls(_connect)
        with store._connect() as c:  # noqa: SLF001 - same-module stamp
            dbutil.stamp_schema_version(c, "v4.events", 1)
            c.commit()
        return store

    @classmethod
    def for_connection(cls, conn: sqlite3.Connection) -> "EventStore":
        """Wrap an already-open ``sqlite3.Connection``.

        The caller owns the transaction: the connection is yielded as-is and
        NOT committed by the store (matches how ``missions/_common.py``
        manages ``self.conn`` and commits around ``emit``).
        """
        if not isinstance(conn, sqlite3.Connection):
            raise EventStoreError("expected a sqlite3.Connection")

        @contextmanager
        def _connect() -> Iterator[sqlite3.Connection]:
            yield conn

        return cls(_connect)

    @classmethod
    def for_state(cls, state: Any) -> "EventStore":
        """Resolve ``app.state`` (FastAPI) -> ``state.platform`` PlatformDB."""
        db = getattr(state, "platform", None)
        if db is None:
            raise EventStoreError("app state has no .platform PlatformDB")
        return cls.for_platform_db(db)

    # ---- schema ---------------------------------------------------------------
    def _ensure_schema(self) -> None:
        with self._connect() as c:
            c.executescript(_SCHEMA)
            cols = {r[1] for r in c.execute("PRAGMA table_info(v4_domain_events)")}
            for name, decl in _EXTRA_COLUMNS.items():
                if name not in cols:
                    c.execute(f"ALTER TABLE v4_domain_events ADD COLUMN {name} {decl}")  # noqa: S608 - fixed names

    # ---- writes ------------------------------------------------------------------
    def append(self, event: Any) -> dict[str, Any]:
        """Persist an event envelope (DomainEvent dataclass or dict).

        Returns the stored row as a dict. When ``(tenant_id,
        idempotency_key)`` — or the ``event_id`` PK — already exists, the
        original row is returned with ``"deduplicated": True``.
        """
        data = _as_dict(event)
        actor = _as_dict(data.get("actor"))
        scope = data.get("scope")
        scope_dict = _as_dict(scope) if scope is not None else {}

        tenant_id = str(actor.get("tenant_id") or scope_dict.get("tenant_id") or "").strip()
        if not tenant_id:
            raise EventStoreError("event actor.tenant_id is required")

        event_type = str(data.get("event_type") or "").strip()
        # flat keys win; fall back to nested DomainObject dump ({object: {...}})
        obj = _as_dict(data.get("object")) if data.get("object") is not None else {}
        object_type = str(data.get("object_type") or obj.get("object_type")
                          or obj.get("type") or "").strip()
        object_id = str(data.get("object_id") or obj.get("object_id")
                        or obj.get("id") or "").strip()
        correlation_id = str(data.get("correlation_id") or "").strip()
        if not event_type or not object_type or not object_id:
            raise EventStoreError("event_type, object_type and object_id are required")
        if not correlation_id:
            raise EventStoreError("correlation_id is required")

        try:
            version = int(data.get("event_version") or data.get("version") or 1)
        except (TypeError, ValueError) as exc:
            raise EventStoreError("event_version must be an int") from exc

        occurred = data.get("occurred_at")
        if isinstance(occurred, datetime):
            occurred_at = occurred.astimezone(timezone.utc).isoformat() \
                if occurred.tzinfo else occurred.replace(tzinfo=timezone.utc).isoformat()
        elif occurred:
            occurred_at = str(occurred)
        else:
            occurred_at = _utcnow_iso()

        payload = data.get("payload")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise EventStoreError("event payload must be a dict")

        idem = data.get("idempotency_key")
        idem = str(idem)[:200] if idem else None
        causation = data.get("causation_id")
        causation = str(causation)[:200] if causation else None
        workspace_id = data.get("workspace_id") or actor.get("workspace_id") \
            or scope_dict.get("workspace_id") or scope_dict.get("workspaceId")
        scope_json = json.dumps(scope if scope is not None else (scope_dict or None),
                                default=str, sort_keys=True) \
            if (scope is not None or scope_dict) else None

        event_id = str(data.get("event_id") or "").strip() or uuid.uuid4().hex

        row = {
            "event_id": event_id,
            "tenant_id": tenant_id,
            "event_type": event_type,
            "event_version": version,
            "occurred_at": occurred_at,
            "actor_json": json.dumps(actor, default=str, sort_keys=True),
            "object_type": object_type,
            "object_id": object_id,
            "correlation_id": correlation_id[:200],
            "causation_id": causation,
            "idempotency_key": idem,
            "payload_json": json.dumps(payload, default=str, sort_keys=True),
            "published_at": None,
            "workspace_id": str(workspace_id)[:200] if workspace_id else None,
            "scope_json": scope_json,
        }

        cols = tuple(row.keys())
        placeholders = ",".join("?" * len(cols))
        with self._connect() as c:
            cur = c.execute(
                f"INSERT OR IGNORE INTO v4_domain_events({','.join(cols)}) "  # noqa: S608 - fixed columns
                f"VALUES ({placeholders})",
                [row[k] for k in cols])
            if cur.rowcount == 0:
                existing = None
                if idem:
                    existing = c.execute(
                        "SELECT * FROM v4_domain_events WHERE tenant_id=? AND idempotency_key=?",
                        (tenant_id, idem)).fetchone()
                if existing is None:
                    existing = c.execute(
                        "SELECT * FROM v4_domain_events WHERE event_id=?",
                        (event_id,)).fetchone()
                if existing is not None:
                    return {**self._decode(existing), "deduplicated": True}
                raise EventStoreError(f"event {event_id} insert ignored with no matching row")

        out = dict(row)
        for src, dst in (("actor_json", "actor"), ("payload_json", "payload"),
                         ("scope_json", "scope")):
            raw = out.pop(src)
            value = _safe_json(raw)
            out[dst] = value if value is not None else ({} if dst != "scope" else None)
        out["deduplicated"] = False
        return out

    # ---- reads -------------------------------------------------------------------
    @staticmethod
    def _decode(row: sqlite3.Row | dict) -> dict[str, Any]:
        d = dict(row)
        for src, dst in (("actor_json", "actor"), ("payload_json", "payload"),
                         ("scope_json", "scope")):
            if src not in d:
                continue
            raw = d.pop(src)
            value = _safe_json(raw)
            d[dst] = value if value is not None else ({} if dst != "scope" else None)
        return d

    def get(self, event_id: str) -> dict[str, Any] | None:
        with self._connect() as c:
            row = c.execute("SELECT * FROM v4_domain_events WHERE event_id=?",
                            (event_id,)).fetchone()
        return self._decode(row) if row else None

    def query(self, *, event_type: str | None = None,
              object_type: str | None = None, object_id: str | None = None,
              tenant_id: str | None = None, correlation_id: str | None = None,
              since: Any = None, until: Any = None,
              limit: int = 200, ascending: bool = False) -> list[dict[str, Any]]:
        """Filter events by type/object/tenant/correlation/time window."""
        where, args = [], []
        if event_type:
            where.append("event_type=?")
            args.append(str(event_type))
        if object_type:
            where.append("object_type=?")
            args.append(str(object_type))
        if object_id:
            where.append("object_id=?")
            args.append(str(object_id))
        if tenant_id:
            where.append("tenant_id=?")
            args.append(str(tenant_id))
        if correlation_id:
            where.append("correlation_id=?")
            args.append(str(correlation_id))
        since_iso = _normalize_since(since)
        if since_iso:
            where.append("occurred_at >= ?")
            args.append(since_iso)
        until_iso = _normalize_since(until)
        if until_iso:
            where.append("occurred_at <= ?")
            args.append(until_iso)
        sql = "SELECT * FROM v4_domain_events"
        if where:
            sql += " WHERE " + " AND ".join(where)  # noqa: S608 - fixed fragments
        sql += " ORDER BY occurred_at " + ("ASC" if ascending else "DESC") + ", rowid DESC"
        sql += " LIMIT ?"
        args.append(max(1, min(int(limit), 1000)))
        with self._connect() as c:
            rows = c.execute(sql, args).fetchall()
        return [self._decode(r) for r in rows]

    def count(self, *, event_type: str | None = None,
              tenant_id: str | None = None) -> int:
        where, args = [], []
        if event_type:
            where.append("event_type=?")
            args.append(str(event_type))
        if tenant_id:
            where.append("tenant_id=?")
            args.append(str(tenant_id))
        sql = "SELECT COUNT(*) FROM v4_domain_events"
        if where:
            sql += " WHERE " + " AND ".join(where)  # noqa: S608
        with self._connect() as c:
            return int(c.execute(sql, args).fetchone()[0])


def _safe_json(raw: Any) -> Any:
    if raw is None or isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return raw
