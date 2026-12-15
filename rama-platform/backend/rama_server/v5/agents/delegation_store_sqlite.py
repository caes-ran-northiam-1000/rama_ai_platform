"""SQLite-backed ``DelegationStore`` — durable delegation graph state.

Plan 14 WP-02: ``DelegationEngine``'s default ``InMemoryDelegationStore``
loses the parent/child delegation graph, remaining-authority accounting
and fan-out/budget consumption on restart. This adapter persists the
same JSON-safe node records the engine already writes, keyed by
``task_id`` — delegation relationships and authority snapshots ONLY.
Task execution state stays in ``v5_mission_tasks``/``JobStore``; this
store never duplicates it.

Additive/idempotent: ``CREATE TABLE IF NOT EXISTS`` + ``INSERT OR
REPLACE`` upsert (nodes are immutable once written; parent fan-out lists
are rewritten via ``put`` — same contract as the in-memory store).
Rehydration safety: ``all()``/``get()`` return raw records; the engine's
``DelegationNode.from_record`` validates shape on read — corrupt rows
raise there (fail closed), they are never silently trusted.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping
from datetime import UTC


class SqliteDelegationStore:
    """``DelegationStore`` protocol over sqlite (``v5_delegation_nodes``)."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS v5_delegation_nodes (
                    task_id TEXT PRIMARY KEY,
                    record_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    # ------------------------------------------------------------ protocol

    def get(self, task_id: str) -> Mapping[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM v5_delegation_nodes WHERE task_id=?",
                (str(task_id),),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["record_json"])

    def put(self, record: Mapping[str, Any]) -> None:
        self.put_many((record,))

    def put_many(self, records: Iterable[Mapping[str, Any]]) -> None:
        """Atomically persist a related set of delegation graph records.

        A child node and its updated parent edge form one logical graph
        mutation. Preparing and committing the batch together prevents a
        process crash or serialization failure from leaving an orphan
        child or a parent edge pointing at a missing child.
        """
        prepared: list[tuple[str, str, str]] = []
        now = _utcnow()
        for record in records:
            if not isinstance(record, Mapping):
                raise TypeError("delegation records must be mappings")
            task_id = record.get("task_id")
            if not isinstance(task_id, str) or not task_id.strip():
                raise ValueError("delegation record task_id must be a non-empty string")
            prepared.append((
                task_id.strip(),
                json.dumps(dict(record), sort_keys=True, default=str),
                now,
            ))
        if not prepared:
            return
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.executemany(
                    "INSERT OR REPLACE INTO v5_delegation_nodes"
                    " (task_id, record_json, updated_at) VALUES (?,?,?)",
                    prepared,
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def all(self) -> Iterable[Mapping[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT record_json FROM v5_delegation_nodes"
            ).fetchall()
        return [json.loads(r["record_json"]) for r in rows]

    # ------------------------------------------------------------ lifecycle

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @property
    def closed(self) -> bool:
        try:
            with self._lock:
                self._conn.execute("SELECT 1")
            return False
        except sqlite3.ProgrammingError:
            return True


def _utcnow() -> str:
    from datetime import datetime
    return datetime.now(UTC).isoformat()
