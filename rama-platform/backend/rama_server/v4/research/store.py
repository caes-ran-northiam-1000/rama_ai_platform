"""Durable store for v4 deep-research runs.

Owns a dedicated SQLite file — ``data/v4_research.sqlite3`` by default —
following the same single-connection + ``RLock`` convention as
``sydney/platform_hardening/sydney_jobs.JobStore`` and
``v4/owis/evidence.EvidenceService``.

Table ``v4_research_runs`` persists the full serializable
:class:`~.stages.ResearchState` after each stage transition so a run can be
resumed by a later job (``resume_run_id``).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from collections.abc import Mapping

from ... import dbutil

__all__ = ["ResearchRunStore", "DEFAULT_DB_NAME"]

DEFAULT_DB_NAME = "v4_research.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_research_runs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT '',
    workspace_id TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL DEFAULT '',
    job_id TEXT,
    mode TEXT NOT NULL,
    query TEXT NOT NULL,
    request_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',
    state_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    completed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_v4_research_runs_scope
    ON v4_research_runs(tenant_id, workspace_id, owner_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_research_runs_job
    ON v4_research_runs(job_id);
"""

RUN_STATUSES = frozenset({
    "queued", "running", "completed", "failed", "cancelled",
    "denied", "insufficient_evidence",
})


class ResearchRunStore:
    """SQLite-backed run registry. Thread-safe via a single RLock."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = dbutil.open_store(
            self.path, store="v4.research", schema_version=1,
            check_same_thread=False, row_factory=sqlite3.Row, wal=True)
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # -- writes ---------------------------------------------------------------
    def create_run(
        self,
        *,
        mode: str,
        query: str,
        request: Mapping[str, Any] | None = None,
        workspace_id: str = "",
        owner_id: str = "",
        tenant_id: str = "",
        job_id: str | None = None,
        run_id: str | None = None,
    ) -> str:
        rid = run_id or uuid.uuid4().hex
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO v4_research_runs
                (id, tenant_id, workspace_id, owner_id, job_id, mode, query,
                 request_json, status, state_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'running', '{}', ?, ?)
                """,
                (
                    rid, tenant_id, workspace_id, owner_id, job_id, mode,
                    query, json.dumps(dict(request or {}), ensure_ascii=False,
                                      sort_keys=True),
                    now, now,
                ),
            )
            self._conn.commit()
        return rid

    def save_state(self, run_id: str, state: Mapping[str, Any],
                   *, status: str = "running") -> None:
        """Persist the serializable ResearchState (resume checkpoint)."""
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                UPDATE v4_research_runs
                SET state_json = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(dict(state), ensure_ascii=False, sort_keys=True),
                 status, now, run_id),
            )
            self._conn.commit()

    def set_job_id(self, run_id: str, job_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE v4_research_runs SET job_id = ?, updated_at = ? "
                "WHERE id = ?",
                (job_id, time.time(), run_id),
            )
            self._conn.commit()

    def complete(self, run_id: str, result: Mapping[str, Any] | None = None,
                 *, status: str = "completed",
                 error: str | None = None) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                UPDATE v4_research_runs
                SET status = ?, result_json = ?, error = ?, updated_at = ?,
                    completed_at = ?
                WHERE id = ?
                """,
                (status,
                 json.dumps(dict(result or {}), ensure_ascii=False,
                            sort_keys=True, default=str)
                 if result is not None else None,
                 error, now, now, run_id),
            )
            self._conn.commit()

    def fail(self, run_id: str, error: str) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                UPDATE v4_research_runs
                SET status = 'failed', error = ?, updated_at = ?,
                    completed_at = ?
                WHERE id = ?
                """,
                (str(error)[:2000], now, now, run_id),
            )
            self._conn.commit()

    # -- reads ------------------------------------------------------------------
    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM v4_research_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def get_state(self, run_id: str) -> dict[str, Any] | None:
        row = self.get(run_id)
        if not row:
            return None
        state = row.get("state")
        return state if isinstance(state, dict) else {}

    def list_runs(self, *, workspace_id: str | None = None,
                  owner_id: str | None = None, tenant_id: str | None = None,
                  status: str | None = None, limit: int = 50
                  ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        for col, val in (("workspace_id", workspace_id),
                         ("owner_id", owner_id),
                         ("tenant_id", tenant_id),
                         ("status", status)):
            if val is not None:
                clauses.append(f"{col} = ?")
                args.append(val)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(int(limit), 500))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM v4_research_runs {where} "
                "ORDER BY created_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    # -- internals -----------------------------------------------------------------
    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        # Parse JSON columns into friendly keys; keep raw columns too.
        for raw_key, friendly in (("request_json", "request"),
                                  ("state_json", "state"),
                                  ("result_json", "result")):
            raw = data.get(raw_key)
            try:
                data[friendly] = json.loads(raw) if raw else None
            except (TypeError, ValueError):
                data[friendly] = raw
        data["request"] = data.get("request") or {}
        data["state"] = data.get("state") or {}
        data["created_at"] = _iso(data.get("created_at"))
        data["updated_at"] = _iso(data.get("updated_at"))
        data["completed_at"] = _iso(data.get("completed_at"))
        return data

    @property
    def connection(self) -> sqlite3.Connection:
        """Raw connection (for event emission into shared stores)."""
        return self._conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))
