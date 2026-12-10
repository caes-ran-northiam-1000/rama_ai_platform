"""Shared helpers for the v4 governance package.

Governance-owned state (policy decisions, retention policies, sweep audit,
DLP findings) lives in one dedicated sqlite file — conventionally
``data/v4_gov.sqlite3`` next to the other v4 stores. Sweeps and audits read
*other* stores (``platform.sqlite3``, ``v4.sqlite3``, ``v4_memory.sqlite3``,
``sydney_projects.sqlite3``) read-mostly; deletes happen only inside
``RetentionService`` sweeps.
"""
from __future__ import annotations

from ...data_paths import store_path
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ... import dbutil

#: Conventional file name under ``settings.data_root``.
GOV_DB_NAME = "v4_gov.sqlite3"

#: Conventional data_root layout used by ``for_data_root`` helpers.
DEFAULT_STORE_FILES = {
    "platform": "platform.sqlite3",
    "v4": "v4.sqlite3",
    "v4_memory": "v4_memory.sqlite3",
    "sydney_projects": "sydney_projects.sqlite3",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utcnow_iso() -> str:
    return utcnow().isoformat()


def iso_to_epoch(value: Any) -> float | None:
    """Best-effort ISO-8601/epoch -> epoch seconds (for ts REAL columns)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def epoch_to_iso(value: Any) -> str | None:
    """Epoch seconds / ISO text -> normalized ISO-8601 UTC string."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromtimestamp(float(text), tz=timezone.utc).isoformat()
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def normalize_since(value: Any) -> str | None:
    """datetime / ISO str / epoch -> ISO-8601 str (lexicographically comparable)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
    text = str(value).strip()
    if not text:
        return None
    epoch = iso_to_epoch(text)
    if epoch is not None:
        # Pure-numeric strings were epoch; ISO strings keep their text form.
        try:
            float(text)
        except ValueError:
            return text
        return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
    return text


def dumps(value: Any) -> str:
    return json.dumps(value, default=str, sort_keys=True)


def loads(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:  # noqa: BLE001
        return default


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return row is not None


class GovernanceError(RuntimeError):
    """Raised for invalid governance operations."""


class _GovDB:
    """Thin per-file sqlite wrapper: one shared connection, WAL, RLock.

    Same access pattern as ``owis/evidence.py`` / ``memory/service.py`` so the
    governance store behaves identically under the FastAPI threadpool.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection: sqlite3.Connection | None = None

    @property
    def connection(self) -> sqlite3.Connection:
        if self._connection is None:
            conn = dbutil.connect(str(self.path), check_same_thread=False,
                                  timeout=10, wal=True)
            conn.row_factory = sqlite3.Row
            if self.path.stem.startswith("v4"):
                dbutil.stamp_schema_version(
                    conn, f"v4.governance.{self.path.stem}", 1)
            self._connection = conn
        return self._connection

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Yield the shared connection inside the instance lock; commit on exit."""
        with self._lock:
            conn = self.connection
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                try:
                    self._connection.close()
                finally:
                    self._connection = None

    def __enter__(self) -> "_GovDB":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def open_readonly(path: str | Path) -> sqlite3.Connection | None:
    """Open ``path`` read-only; return None when missing/unreadable.

    Used by audit/retention readers so a missing optional store degrades to
    an empty result instead of an error.
    """
    p = Path(path)
    if not p.is_file():
        return None
    try:
        conn = dbutil.connect(f"file:{p}?mode=ro", uri=True, timeout=5,
                              row_factory=sqlite3.Row)
        conn.execute("SELECT 1")
        return conn
    except sqlite3.Error:
        # WAL-mode DBs can reject pure read-only opens; fall back to a normal
        # connection (we never write through it).
        try:
            conn = dbutil.connect(str(p), timeout=5, row_factory=sqlite3.Row)
            return conn
        except sqlite3.Error:
            return None


def open_rw(path: str | Path) -> sqlite3.Connection | None:
    """Open ``path`` read-write (no schema changes); None if unavailable.

    Used by :class:`RetentionService` sweepers, which legitimately DELETE /
    UPDATE rows in other stores during a sweep.
    """
    p = Path(path)
    if not p.is_file():
        return None
    try:
        conn = dbutil.connect(str(p), timeout=10, row_factory=sqlite3.Row)
        return conn
    except sqlite3.Error:
        return None


def resolve_data_root(data_root: Any) -> Path:
    """Accept settings-like object, Path, or str -> data root Path."""
    if data_root is None:
        raise GovernanceError("data_root is required")
    root = getattr(data_root, "data_root", data_root)
    return Path(root)


def default_store_paths(data_root: Any) -> dict[str, Path]:
    """Map logical store names to conventional sqlite paths under data_root."""
    root = resolve_data_root(data_root)
    groups = {
        "platform": "platform",
        "v4": "v4",
        "v4_memory": "v4",
        "sydney_projects": "sydney",
    }
    paths = {
        name: store_path(root, groups[name], fname)
        for name, fname in DEFAULT_STORE_FILES.items()
    }
    paths["gov"] = store_path(root, "v4", GOV_DB_NAME)
    return paths


__all__ = [
    "GOV_DB_NAME",
    "DEFAULT_STORE_FILES",
    "GovernanceError",
    "utcnow",
    "utcnow_iso",
    "iso_to_epoch",
    "epoch_to_iso",
    "normalize_since",
    "dumps",
    "loads",
    "table_exists",
    "default_store_paths",
    "open_readonly",
    "open_rw",
    "resolve_data_root",
]
