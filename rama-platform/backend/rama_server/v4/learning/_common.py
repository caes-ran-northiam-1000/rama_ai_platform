"""Shared plumbing for the v4 learning environments slice.

All three services (curriculum, domain packs, study/spaced-repetition) share
one additive sqlite file — ``data/v4_learning.sqlite3`` by default — with
disjoint table prefixes so the services can be instantiated independently.

Actor model (same convention as ``v4/memory/service.py``): every public
method takes an ``actor`` mapping produced by the router layer::

    {
        "user_id": str,            # required
        "org_id": str | None,      # tenant binding
        "project_id": str | None,
        "session_id": str | None,
        "role": str,               # owner|admin|manager|editor|viewer|guest
    }
"""
from __future__ import annotations

from ...data_paths import canonical_data_root, store_path
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Iterator, Mapping

from ... import dbutil

DEFAULT_DB_PATH = store_path(canonical_data_root(), "v4", "v4_learning.sqlite3")

WRITER_ROLES = frozenset({"owner", "admin", "manager", "editor"})


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def actor_id(actor: Mapping[str, Any]) -> str:
    """Extract + validate ``actor['user_id']``; raises ValueError otherwise."""
    uid = (actor or {}).get("user_id")
    if not isinstance(uid, str) or not uid.strip():
        raise ValueError("actor.user_id is required.")
    return uid.strip()


def dumps(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False,
                      sort_keys=True)


def loads(raw: str | None, default: Any) -> Any:
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


class LearningService:
    """Base class: path-based sqlite with WAL + RLock + auto-commit connect."""

    #: DDL executed once at construction (CREATE ... IF NOT EXISTS only).
    DDL: str = ""

    def __init__(self, db_path: str | Path | None = None):
        self.path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        if self.DDL:
            with self._lock, self.connect() as conn:
                conn.executescript(self.DDL)
                dbutil.stamp_schema_version(
                    conn, f"v4.learning.{type(self).__name__}", 1)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = dbutil.connect(self.path, timeout=10, wal=True,
                              row_factory=sqlite3.Row)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------- row utils
    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None


def is_writer(actor: Mapping[str, Any]) -> bool:
    return (actor or {}).get("role") in WRITER_ROLES
