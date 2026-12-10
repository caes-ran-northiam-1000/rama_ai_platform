"""Shared SQLite open policy + schema-version stamps for Rama stores.

Audit DB-002: every store used to pick its own pragmas (some WAL, some not,
inconsistent busy timeouts, no foreign-key policy). This module is the single
place that decides how a SQLite file is opened.

Policy
------
- ``busy_timeout``: 10s on every connection (matches the previous de-facto
  value used across ``v4/*`` and ``platform_db``).
- ``journal_mode=WAL``: applied by :func:`open_store` on writable store
  connections. WAL is skipped for ``mode=ro`` connections and for stores
  that explicitly opt out (``wal=False``).
- ``foreign_keys=ON``: opt-in per store via ``foreign_keys=True``. Most v4
  stores are single-table-per-domain and intentionally have no FK
  declarations yet (audit DB-001), so the default stays OFF to avoid
  implying integrity that isn't declared. Stores that declare FKs should
  pass ``foreign_keys=True``.
- ``check_same_thread``: pass-through; long-lived service connections keep
  ``False`` + their own ``RLock``/``Lock`` as before.

Audit DB-001: :func:`open_store` accepts ``schema_version``; when given it
stamps the database — ``PRAGMA user_version`` plus a row in the
``v4_schema_migrations`` table — so every v4 store records which schema
revision created it. See ``docs/v4/DB_SCHEMA.md`` for the migration
registry. Existing databases keep working: the stamp is additive and
idempotent.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

BUSY_TIMEOUT_MS = 10_000

MIGRATIONS_TABLE = "v4_schema_migrations"


def connect(
    path: str | Path,
    *,
    timeout: float = 10,
    uri: bool = False,
    check_same_thread: bool = True,
    row_factory: Any = None,
    wal: bool = False,
    foreign_keys: bool = False,
    busy_timeout_ms: int = BUSY_TIMEOUT_MS,
) -> sqlite3.Connection:
    """Open a SQLite connection with the shared Rama pragma policy.

    ``wal=True`` sets ``journal_mode=WAL`` (only meaningful on writable
    connections; harmless on ``mode=ro`` URIs where it is ignored).
    ``foreign_keys=True`` enables ``PRAGMA foreign_keys=ON``.
    """
    conn = sqlite3.connect(str(path), timeout=timeout, uri=uri,
                           check_same_thread=check_same_thread)
    if row_factory is not None:
        conn.row_factory = row_factory
    conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    if foreign_keys:
        conn.execute("PRAGMA foreign_keys=ON")
    if wal:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            # read-only connections cannot switch journal mode — ignore.
            pass
    return conn


def stamp_schema_version(
    conn: sqlite3.Connection,
    store: str,
    version: int,
) -> None:
    """Record ``version`` as the schema revision of ``store``.

    Writes both ``PRAGMA user_version`` (single-int, per-database) and a row
    in ``v4_schema_migrations`` (per-store audit trail, survives re-stamps).
    Idempotent: safe to call on every open.
    """
    existing = schema_version(conn, store)
    if existing == int(version):
        # Already stamped at this revision — avoid a write on every connect.
        conn.execute(f"PRAGMA user_version={int(version)}")
        return
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {MIGRATIONS_TABLE} ("
        " store TEXT PRIMARY KEY,"
        " version INTEGER NOT NULL,"
        " applied_at TEXT NOT NULL"
        ")")
    conn.execute(
        f"INSERT INTO {MIGRATIONS_TABLE} (store, version, applied_at) "
        "VALUES (?, ?, ?) "
        "ON CONFLICT(store) DO UPDATE SET version=excluded.version, "
        "applied_at=excluded.applied_at",
        (store, int(version), time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
    )
    conn.execute(f"PRAGMA user_version={int(version)}")


def schema_version(conn: sqlite3.Connection, store: str) -> int | None:
    """Return the recorded schema version for ``store``, or None."""
    try:
        row = conn.execute(
            f"SELECT version FROM {MIGRATIONS_TABLE} WHERE store=?",
            (store,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return int(row[0]) if row else None


def open_store(
    path: str | Path,
    *,
    store: str,
    schema_version: int = 1,
    timeout: float = 10,
    uri: bool = False,
    check_same_thread: bool = True,
    row_factory: Any = None,
    foreign_keys: bool = False,
    wal: bool = True,
    busy_timeout_ms: int = BUSY_TIMEOUT_MS,
) -> sqlite3.Connection:
    """Open a v4 store connection and stamp its schema version.

    Convenience wrapper over :func:`connect` + :func:`stamp_schema_version`
    for writable store handles. For read-only handles use :func:`connect`
    directly (no stamp).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path, timeout=timeout, uri=uri,
                   check_same_thread=check_same_thread, row_factory=row_factory,
                   wal=wal, foreign_keys=foreign_keys,
                   busy_timeout_ms=busy_timeout_ms)
    stamp_schema_version(conn, store, schema_version)
    return conn
