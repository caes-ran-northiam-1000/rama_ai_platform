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
from typing import Any
from collections.abc import Mapping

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
    error TEXT,
    stage TEXT,
    progress REAL,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    claim_token TEXT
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
    stage: str | None = None
    progress: float | None = None
    cancel_requested: bool = False
    claim_token: str | None = None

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
            "stage": self.stage,
            "progress": self.progress,
            "cancel_requested": self.cancel_requested,
        }


class JobStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        import threading
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
        self._connection.execute("PRAGMA busy_timeout=10000")
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(_SCHEMA)
        self._migrate()
        self._connection.commit()

    def _migrate(self) -> None:
        """Additive columns for pre-existing job databases (idempotent)."""
        cols = {r[1] for r in self._connection.execute("PRAGMA table_info(sydney_jobs)")}
        if "stage" not in cols:
            self._connection.execute("ALTER TABLE sydney_jobs ADD COLUMN stage TEXT")
        if "progress" not in cols:
            self._connection.execute("ALTER TABLE sydney_jobs ADD COLUMN progress REAL")
        if "cancel_requested" not in cols:
            self._connection.execute(
                "ALTER TABLE sydney_jobs ADD COLUMN cancel_requested "
                "INTEGER NOT NULL DEFAULT 0")
        if "claim_token" not in cols:
            self._connection.execute(
                "ALTER TABLE sydney_jobs ADD COLUMN claim_token TEXT")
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
        # the shared sqlite connection is used from API + worker threads;
        # every public method serializes through self._lock (RLock).
        with self._lock:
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
        # fencing token: uniquely identifies this claim. A stale worker that
        # lost its lease to a reclaim must not be able to heartbeat/complete/
        # fail the job — every token-aware mutation below rejects mismatches.
        claim_token = uuid.uuid4().hex
        with self._lock, self._connection:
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
                    updated_at = ?,
                    claim_token = ?
                WHERE job_id = ? AND (
                    status = 'queued'
                    OR (status = 'running' AND (lease_until IS NULL OR lease_until < ?))
                )
                """,
                (now + lease_seconds, now, now, claim_token,
                 row["job_id"], now),
            )
            if updated.rowcount != 1:
                return None
        return self.get(row["job_id"])

    @staticmethod
    def _fence_clause() -> str:
        """SQL fragment enforcing the claim-token fence.

        ``claim_token`` semantics (additive, backward compatible):
        - caller passes ``None`` -> legacy behaviour, any running row matches;
        - caller passes a token -> the row must carry that token, OR carry
          ``NULL`` (a job claimed before fencing tokens existed keeps the old
          behaviour until it is reclaimed, at which point a fresh token is
          minted). A mismatched non-NULL token means the caller is a stale
          worker whose lease was reclaimed -> the UPDATE affects 0 rows.
        """
        return ("AND (? IS NULL OR claim_token IS NULL OR claim_token = ?)"
                )

    def heartbeat(self, job_id: str, lease_seconds: int = 300,
                  claim_token: str | None = None) -> bool:
        now = time.time()
        with self._lock:
            cursor = self._connection.execute(
                """
                UPDATE sydney_jobs
                SET lease_until = ?, heartbeat_at = ?, updated_at = ?
                WHERE job_id = ? AND status = 'running'
                """ + self._fence_clause(),
                (now + lease_seconds, now, now, job_id,
                 claim_token, claim_token),
            )
            self._connection.commit()
        return cursor.rowcount == 1

    def complete(self, job_id: str, result: Mapping[str, Any] | None = None,
                 claim_token: str | None = None) -> bool:
        now = time.time()
        with self._lock:
            cursor = self._connection.execute(
                """
                UPDATE sydney_jobs
                SET status = 'succeeded', result = ?, lease_until = NULL,
                    claim_token = NULL, updated_at = ?
                WHERE job_id = ? AND status = 'running'
                """ + self._fence_clause(),
                (json.dumps(dict(result or {}), ensure_ascii=False), now,
                 job_id, claim_token, claim_token),
            )
            self._connection.commit()
        return cursor.rowcount == 1

    def fail(self, job_id: str, error: str,
             claim_token: str | None = None) -> bool:
        now = time.time()
        with self._lock:
            row = self.get(job_id)
            if row is None:
                return False
            status = "failed" if row.attempts >= row.max_attempts else "queued"
            cursor = self._connection.execute(
                """
                UPDATE sydney_jobs
                SET status = ?, error = ?, lease_until = NULL,
                    claim_token = NULL, updated_at = ?
                WHERE job_id = ? AND status = 'running'
                """ + self._fence_clause(),
                (status, error, now, job_id, claim_token, claim_token),
            )
            self._connection.commit()
        return cursor.rowcount == 1

    def cancel(self, job_id: str) -> Job:
        """Cancel a job.

        QUEUED jobs transition to ``cancelled`` immediately. RUNNING jobs get a
        cooperative ``cancel_requested`` flag; the worker notices it between
        work units (via :class:`JobContext`) and marks the job ``cancelled``
        through :meth:`mark_cancelled`. Terminal jobs raise ``ValueError``.
        """
        row = self.get(job_id)
        if row is None:
            raise KeyError("job not found")
        if row.status == "cancelled":
            return row
        if row.status == "queued":
            with self._lock:
                cursor = self._connection.execute(
                    "UPDATE sydney_jobs SET status='cancelled', updated_at=? "
                    "WHERE job_id=? AND status='queued'",
                    (time.time(), job_id))
                self._connection.commit()
            if cursor.rowcount != 1:
                raise ValueError("job changed state before it could be cancelled")
            return self.get(job_id)
        if row.status == "running":
            with self._lock:
                self._connection.execute(
                    "UPDATE sydney_jobs SET cancel_requested=1, updated_at=? "
                    "WHERE job_id=? AND status='running'",
                    (time.time(), job_id))
                self._connection.commit()
            return self.get(job_id)
        raise ValueError(f"job is {row.status}; only queued or running jobs can be cancelled")

    def is_cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            row = self._connection.execute(
                "SELECT cancel_requested FROM sydney_jobs WHERE job_id=?",
                (job_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    def mark_cancelled(self, job_id: str, error: str | None = None,
                       claim_token: str | None = None) -> bool:
        """Transition a RUNNING job to ``cancelled`` (never ``failed``)."""
        now = time.time()
        with self._lock:
            cursor = self._connection.execute(
                "UPDATE sydney_jobs SET status='cancelled', "
                "error=COALESCE(?, error), lease_until=NULL, claim_token=NULL, "
                "updated_at=? WHERE job_id=? AND status='running' "
                + self._fence_clause(),
                (error, now, job_id, claim_token, claim_token))
            self._connection.commit()
        return cursor.rowcount == 1

    def set_progress(self, job_id: str, stage: str | None = None,
                     progress: float | None = None) -> bool:
        """Record coarse stage/progress on a job (best-effort observability)."""
        with self._lock:
            cursor = self._connection.execute(
                "UPDATE sydney_jobs SET stage = COALESCE(?, stage), "
                "progress = COALESCE(?, progress), updated_at = ? WHERE job_id = ?",
                (stage, progress, time.time(), job_id))
            self._connection.commit()
        return cursor.rowcount == 1

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM sydney_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return self._row_to_job(row) if row else None

    def get_by_idempotency(self, idempotency_key: str) -> Job | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM sydney_jobs WHERE idempotency_key = ?",
                (idempotency_key,)).fetchone()
        return self._row_to_job(row) if row else None

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        """Full public row — superset of ``Job.as_dict``.

        Adds ``created_at``/``updated_at``/``result``/``error`` which the
        typed ``Job`` dataclass intentionally drops. Used by read surfaces
        (V5 task runtime) that need terminal-state detail for UIs.
        """
        keys = set(row.keys())
        payload = json.loads(row["payload"] or "{}")
        return {
            "job_id": row["job_id"],
            "kind": row["kind"],
            "payload": payload,
            "status": row["status"],
            "attempts": row["attempts"],
            "max_attempts": row["max_attempts"],
            "priority": row["priority"],
            "idempotency_key": row["idempotency_key"],
            "stage": row["stage"] if "stage" in keys else None,
            "progress": row["progress"] if "progress" in keys else None,
            "cancel_requested": bool(
                row["cancel_requested"]) if "cancel_requested" in keys else False,
            "created_at": row["created_at"] if "created_at" in keys else None,
            "updated_at": row["updated_at"] if "updated_at" in keys else None,
            "result": (json.loads(row["result"])
                       if "result" in keys and row["result"] else None),
            "error": row["error"] if "error" in keys else None,
            "claim_token": (row["claim_token"]
                            if "claim_token" in keys else None),
            # Additive (Extra Prompt 06): mission trace id lifted out of
            # the payload for job -> agent -> tool correlation queries.
            # ``None`` for jobs whose payload carries no trace_id.
            "trace_id": (payload.get("trace_id")
                         if isinstance(payload, dict) else None),
        }

    def detail(self, job_id: str) -> dict[str, Any] | None:
        """Full job row as a dict (incl. result/error/timestamps), or None."""
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM sydney_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def list_details(self, status: str | None = None, limit: int = 100,
                     kind: str | None = None) -> list[dict[str, Any]]:
        """Like :meth:`list_jobs` but returns full row dicts (result/error/
        timestamps included) for read-only status surfaces."""
        limit = max(1, min(limit, 1000))
        clauses: list[str] = []
        args: list[Any] = []
        if status:
            clauses.append("status = ?")
            args.append(status)
        if kind:
            clauses.append("kind = ?")
            args.append(kind)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM sydney_jobs {where} ORDER BY created_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def list_jobs(self, status: str | None = None, limit: int = 100,
                  kind: str | None = None) -> list[Job]:
        limit = max(1, min(limit, 1000))
        clauses: list[str] = []
        args: list[Any] = []
        if status:
            clauses.append("status = ?")
            args.append(status)
        if kind:
            clauses.append("kind = ?")
            args.append(kind)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM sydney_jobs {where} ORDER BY created_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def status_counts(self) -> dict[str, int]:
        """``{status: count}`` across all jobs — cheap GROUP BY probe."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT status, COUNT(*) AS n FROM sydney_jobs "
                "GROUP BY status").fetchall()
        return {str(r["status"]): int(r["n"]) for r in rows}

    def close(self) -> None:
        self._connection.close()

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> Job:
        keys = set(row.keys())
        return Job(
            job_id=row["job_id"],
            kind=row["kind"],
            payload=json.loads(row["payload"] or "{}"),
            status=row["status"],
            attempts=row["attempts"],
            max_attempts=row["max_attempts"],
            priority=row["priority"],
            idempotency_key=row["idempotency_key"],
            stage=row["stage"] if "stage" in keys else None,
            progress=row["progress"] if "progress" in keys else None,
            cancel_requested=bool(
                row["cancel_requested"]) if "cancel_requested" in keys else False,
            claim_token=(row["claim_token"]
                         if "claim_token" in keys else None),
        )
