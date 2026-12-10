"""Durable, idempotent job store for Sydney background work.

The default implementation uses SQLite and is appropriate for a single local
host. It provides at-most-once visible execution through atomic job claiming,
attempt limits, leases, heartbeats, and explicit completion/failure states.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sydney_jobs (
    job_id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    priority INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    lease_until REAL,
    heartbeat_at REAL,
    result TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_sydney_jobs_status ON sydney_jobs(status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_sydney_jobs_lease ON sydney_jobs(lease_until);
"""


@dataclass(frozen=True)
class Job:
    job_id: str
    kind: str
    payload: dict
    status: str
    attempts: int
    max_attempts: int
    priority: int
    idempotency_key: str | None

    def as_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "payload": self.payload,
            "status": self.status,
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "priority": self.priority,
            "idempotency_key": self.idempotency_key,
        }


class JobStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(_SCHEMA)
        self._connection.commit()

    def enqueue(
        self,
        kind: str,
        payload: Mapping[str, Any],
        idempotency_key: str | None = None,
        priority: int = 0,
        max_attempts: int = 3,
    ) -> Job:
        if not kind:
            raise ValueError("job kind is required")
        now = time.time()
        job_id = str(uuid.uuid4())
        try:
            self._connection.execute(
                """
                INSERT INTO sydney_jobs
                (job_id, idempotency_key, kind, payload, status, attempts,
                 max_attempts, priority, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'queued', 0, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    idempotency_key,
                    kind,
                    json.dumps(dict(payload), ensure_ascii=False),
                    max_attempts,
                    priority,
                    now,
                    now,
                ),
            )
            self._connection.commit()
        except sqlite3.IntegrityError:
            existing = self._connection.execute(
                "SELECT * FROM sydney_jobs WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is None:
                raise
            return self._row_to_job(existing)
        return self.get(job_id)

    def claim(self, worker_id: str, lease_seconds: int = 300) -> Job | None:
        now = time.time()
        with self._connection:
            row = self._connection.execute(
                """
                SELECT * FROM sydney_jobs
                WHERE status = 'queued'
                   OR (status = 'running' AND (lease_until IS NULL OR lease_until < ?))
                ORDER BY priority DESC, created_at ASC
                LIMIT 1
                """,
                (now,),
            ).fetchone()
            if row is None:
                return None
            updated = self._connection.execute(
                """
                UPDATE sydney_jobs
                SET status = 'running',
                    attempts = attempts + 1,
                    lease_until = ?,
                    heartbeat_at = ?,
                    updated_at = ?
                WHERE job_id = ? AND (
                    status = 'queued'
                    OR (status = 'running' AND (lease_until IS NULL OR lease_until < ?))
                )
                """,
                (now + lease_seconds, now, now, row["job_id"], now),
            )
            if updated.rowcount != 1:
                return None
        return self.get(row["job_id"])

    def heartbeat(self, job_id: str, lease_seconds: int = 300) -> bool:
        now = time.time()
        cursor = self._connection.execute(
            """
            UPDATE sydney_jobs
            SET lease_until = ?, heartbeat_at = ?, updated_at = ?
            WHERE job_id = ? AND status = 'running'
            """,
            (now + lease_seconds, now, now, job_id),
        )
        self._connection.commit()
        return cursor.rowcount == 1

    def complete(self, job_id: str, result: Mapping[str, Any] | None = None) -> bool:
        now = time.time()
        cursor = self._connection.execute(
            """
            UPDATE sydney_jobs
            SET status = 'succeeded', result = ?, lease_until = NULL, updated_at = ?
            WHERE job_id = ? AND status = 'running'
            """,
            (json.dumps(dict(result or {}), ensure_ascii=False), now, job_id),
        )
        self._connection.commit()
        return cursor.rowcount == 1

    def fail(self, job_id: str, error: str) -> bool:
        now = time.time()
        row = self.get(job_id)
        if row is None:
            return False
        status = "failed" if row.attempts >= row.max_attempts else "queued"
        cursor = self._connection.execute(
            """
            UPDATE sydney_jobs
            SET status = ?, error = ?, lease_until = NULL, updated_at = ?
            WHERE job_id = ? AND status = 'running'
            """,
            (status, error, now, job_id),
        )
        self._connection.commit()
        return cursor.rowcount == 1

    def get(self, job_id: str) -> Job | None:
        row = self._connection.execute(
            "SELECT * FROM sydney_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        return self._row_to_job(row) if row else None

    def list_jobs(self, status: str | None = None, limit: int = 100) -> list[Job]:
        limit = max(1, min(limit, 1000))
        if status:
            rows = self._connection.execute(
                "SELECT * FROM sydney_jobs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = self._connection.execute(
                "SELECT * FROM sydney_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def close(self) -> None:
        self._connection.close()

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> Job:
        return Job(
            job_id=row["job_id"],
            kind=row["kind"],
            payload=json.loads(row["payload"] or "{}"),
            status=row["status"],
            attempts=row["attempts"],
            max_attempts=row["max_attempts"],
            priority=row["priority"],
            idempotency_key=row["idempotency_key"],
        )
