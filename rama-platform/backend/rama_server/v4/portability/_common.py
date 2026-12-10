"""Shared internals for ``rama_server.v4.portability``.

The v4 surface is persisted across several sqlite stores with *divergent*
column sets (``v4.sqlite3`` service tables, ``v4_memory.sqlite3``, the OWIS
``web_sources``/``evidence`` stores, and the canonical ``platform_db`` v4
tables). Every helper here is therefore column-tolerant: tables are probed
with ``PRAGMA table_info`` and only columns present in *both* the bundle row
and the target table are read/written.

DbSpec accepted everywhere a store is referenced::

    str | Path            -> sqlite file path (opened per call)
    sqlite3.Connection    -> used as-is (caller-managed transaction)
    PlatformDB-like       -> object with ``.connect()`` context manager
    zero-arg callable     -> called; result handled recursively
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from ... import dbutil

FORMAT = "rama.v4.workspace_bundle"
FORMAT_VERSION = 1

#: Logical store names used in bundles/jobs. ``platform`` is the canonical
#: ``platform_db`` store (``app.state.platform`` / PlatformDB).
DEFAULT_STORES: tuple[str, ...] = (
    "v4", "memory", "web", "evidence", "platform",
)


class PortabilityError(Exception):
    """Base error for the portability package."""


class BundleError(PortabilityError):
    """Malformed bundle, checksum mismatch or schema violation."""


class ImportError_(PortabilityError):
    """Import-time failure (kept distinct from the builtin)."""


ImportFailure = ImportError_  # friendlier alias


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------

def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(value: Any) -> str:
    """Deterministic JSON encoding used for checksums and bundle files."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def new_event_id() -> str:
    return f"evt_{uuid.uuid4().hex[:24]}"


def _jsonable(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"__bytes__": value.hex()}
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    return str(value)


def _dejsonable(value: Any) -> Any:
    if isinstance(value, dict) and set(value.keys()) == {"__bytes__"}:
        try:
            return bytes.fromhex(str(value["__bytes__"]))
        except ValueError:
            return value
    if isinstance(value, list):
        return [_dejsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _dejsonable(v) for k, v in value.items()}
    return value


def row_to_dict(row: sqlite3.Row | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(row, sqlite3.Row):
        return {k: _jsonable(row[k]) for k in row.keys()}
    return {str(k): _jsonable(v) for k, v in row.items()}


# ---------------------------------------------------------------------------
# sqlite store access
# ---------------------------------------------------------------------------

class Store:
    """One logical store: lazily-opened sqlite connection + schema cache."""

    def __init__(self, name: str, spec: Any):
        self.name = name
        self.spec = spec
        self._conn: sqlite3.Connection | None = None
        self._owned = False
        self._cols_cache: dict[str, dict[str, int]] = {}

    # -- connection lifecycle -------------------------------------------------
    def _resolve(self) -> sqlite3.Connection | None:
        """Return a usable connection or None when the spec cannot connect."""
        if self._conn is not None:
            return self._conn
        spec = self.spec
        if spec is None:
            return None
        if isinstance(spec, sqlite3.Connection):
            self._conn = spec
            return spec
        if callable(spec) and not isinstance(spec, (str, Path)):
            try:
                spec = spec()
            except Exception:  # noqa: BLE001
                return None
            return self._resolve_with(spec)
        return self._resolve_with(spec)

    def _resolve_with(self, spec: Any) -> sqlite3.Connection | None:
        # PlatformDB-like: .connect() context manager yielding a connection.
        connect = getattr(spec, "connect", None)
        if connect is not None and not isinstance(spec, (str, Path)):
            try:
                cm = connect()
                # Enter the context manager; keep it open for the Store's life.
                conn = cm.__enter__()
            except Exception:  # noqa: BLE001
                return None
            self._cm = cm
            self._conn = conn
            self._owned = False
            if getattr(conn, "row_factory", None) is None:
                conn.row_factory = sqlite3.Row
            return conn
        if isinstance(spec, (str, Path)):
            path = Path(spec)
            if not path.exists():
                return None
            try:
                # Cross-store reader (export): shared busy-timeout policy, no
                # WAL flip and no schema stamp — this file is owned elsewhere.
                conn = dbutil.connect(str(path), timeout=10,
                                      row_factory=sqlite3.Row)
            except sqlite3.Error:
                return None
            self._conn = conn
            self._owned = True
            return conn
        if isinstance(spec, sqlite3.Connection):
            self._conn = spec
            return spec
        return None

    @property
    def conn(self) -> sqlite3.Connection | None:
        return self._resolve()

    def close(self) -> None:
        cm = getattr(self, "_cm", None)
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
            self._cm = None
        if self._owned and self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
        self._conn = None

    # -- schema ---------------------------------------------------------------
    def has_table(self, table: str) -> bool:
        conn = self.conn
        if conn is None:
            return False
        try:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
            return row is not None
        except sqlite3.Error:
            return False

    def columns(self, table: str) -> dict[str, int]:
        """column name -> pk ordinal (0 = not a pk column)."""
        if table in self._cols_cache:
            return self._cols_cache[table]
        cols: dict[str, int] = {}
        conn = self.conn
        if conn is not None and self.has_table(table):
            try:
                # PRAGMA table_info columns: cid, name, type, notnull,
                # dflt_value, pk — index access is row_factory agnostic.
                for row in conn.execute(f"PRAGMA table_info({table})"):
                    cols[str(row[1])] = int(row[5] or 0)
            except (sqlite3.Error, IndexError, TypeError):
                cols = {}
        self._cols_cache[table] = cols
        return cols

    def pk_columns(self, table: str) -> tuple[str, ...]:
        cols = self.columns(table)
        pks = sorted(((ord_, name) for name, ord_ in cols.items() if ord_ > 0))
        if pks:
            return tuple(name for _, name in pks)
        # No declared PK — fall back to common id column names.
        for candidate in ("id", "memory_id", "run_id", "event_id", "audit_id",
                          "revision_id", "search_id", "agent_id"):
            if candidate in cols:
                return (candidate,)
        return ()

    def select_rows(self, table: str, where: str = "",
                    params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        conn = self.conn
        if conn is None or not self.has_table(table):
            return []
        cols = self.columns(table)
        if not cols:
            return []
        col_list = ", ".join(f'"{c}"' for c in cols)
        sql = f"SELECT {col_list} FROM {table}"
        if where:
            sql += f" WHERE {where}"
        try:
            cur = conn.execute(sql, params)
            names = [d[0] for d in (cur.description or [])]
            out: list[dict[str, Any]] = []
            for raw in cur.fetchall():
                if isinstance(raw, sqlite3.Row):
                    out.append(row_to_dict(raw))
                else:
                    out.append({n: _jsonable(v)
                                for n, v in zip(names, raw)})
            return out
        except sqlite3.Error:
            return []

    def count(self, table: str, where: str = "",
              params: tuple[Any, ...] = ()) -> int:
        return len(self.select_rows(table, where, params))


class StoreSet(Mapping[str, Store]):
    """Ordered mapping of logical store name -> :class:`Store`."""

    def __init__(self, specs: Mapping[str, Any] | None = None):
        self._stores: dict[str, Store] = {}
        for name in DEFAULT_STORES:
            spec = (specs or {}).get(name)
            if spec is not None:
                self._stores[name] = Store(name, spec)
        # Allow extra/unknown store names too.
        for name, spec in (specs or {}).items():
            if name not in self._stores and spec is not None:
                self._stores[name] = Store(name, spec)

    def __getitem__(self, key: str) -> Store:
        return self._stores[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._stores)

    def __len__(self) -> int:
        return len(self._stores)

    def close_all(self) -> None:
        for store in self._stores.values():
            store.close()


def open_stores(dbs: Mapping[str, Any] | None) -> StoreSet:
    return StoreSet(dbs or {})


# ---------------------------------------------------------------------------
# scope / dependency helpers
# ---------------------------------------------------------------------------

def scope_where(cols: Mapping[str, int], *, tenant_id: str | None = None,
                workspace_id: str | None = None,
                extra: tuple[tuple[str, Any], ...] = (),
                include_deleted: bool = False) -> tuple[str, list[Any]]:
    """Build a tolerant WHERE clause from the columns a table actually has."""
    clauses: list[str] = []
    params: list[Any] = []
    if tenant_id is not None and "tenant_id" in cols:
        clauses.append('"tenant_id" = ?')
        params.append(tenant_id)
    if workspace_id is not None and "workspace_id" in cols:
        clauses.append('"workspace_id" = ?')
        params.append(workspace_id)
    for col, val in extra:
        if col in cols:
            clauses.append(f'"{col}" = ?')
            params.append(val)
    if not include_deleted and "deleted_at" in cols:
        clauses.append('"deleted_at" IS NULL')
    return (" AND ".join(clauses), params)


def in_where(col: str, values: list[Any], cols: Mapping[str, int],
             *, negate: bool = False) -> tuple[str, list[Any]]:
    """``col IN (...)`` clause, empty when the column is absent or no values."""
    if col not in cols or not values:
        return ("", [])
    uniq = sorted({str(v) for v in values}, key=str)
    marks = ",".join("?" for _ in uniq)
    op = "NOT IN" if negate else "IN"
    return (f'"{col}" {op} ({marks})', uniq)


def find_rows(stores: StoreSet, table: str, *,
              where: str = "", params: tuple[Any, ...] = (),
              order_by: tuple[str, ...] | None = None,
              pk: tuple[str, ...] = (),
              where_builder: Any = None) -> tuple[list[dict[str, Any]],
                                           dict[str, int],
                                           tuple[str, ...],
                                           list[str]]:
    """Collect ``table`` rows across every store that has it (merged, deduped).

    ``where_builder`` (optional) is called per store as
    ``builder(columns) -> (sql, params) | None``; ``None`` skips that store.
    This lets divergent schemas (e.g. a ``tenant_id``-less OWIS
    ``v4_web_sources``) each get a WHERE matching their own columns.

    Returns ``(rows, merged_columns, pk_columns, source_stores)``. Rows are
    sorted deterministically by pk values.
    """
    merged_cols: dict[str, int] = {}
    pk_cols: tuple[str, ...] = ()
    sources: list[str] = []
    seen: set[tuple[Any, ...]] = set()
    rows: list[dict[str, Any]] = []

    for store in stores.values():
        if not store.has_table(table):
            continue
        cols = store.columns(table)
        if not cols:
            continue
        table_pk = store.pk_columns(table)
        if not pk_cols:
            pk_cols = table_pk or pk
        # Merge column sets (first store wins on conflicts — values are raw).
        for name, ord_ in cols.items():
            merged_cols.setdefault(name, ord_)
        if where_builder is not None:
            built = where_builder(dict(cols))
            if built is None:
                continue
            w, p = built
        else:
            w, p = where, params
        got = store.select_rows(table, w, p)
        if got:
            sources.append(store.name)
        for row in got:
            key = tuple(row.get(c) for c in (pk_cols or table_pk or ()))
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            # Keep only columns the merged schema knows about.
            rows.append({k: v for k, v in row.items() if k in merged_cols})

    if not pk_cols:
        pk_cols = pk or ("id",)

    def _sort_key(r: Mapping[str, Any]) -> tuple[str, ...]:
        return tuple(str(r.get(c)) for c in pk_cols)

    rows.sort(key=_sort_key)
    return rows, merged_cols, pk_cols, sources


def section_checksum(rows: list[dict[str, Any]]) -> str:
    return sha256_text(canonical_json(rows))


def bundle_content_hash(bundle: Mapping[str, Any]) -> str:
    """Hash of the whole bundle with ``content_hash`` excluded."""
    clone = {k: v for k, v in bundle.items() if k != "content_hash"}
    return sha256_text(canonical_json(clone))
