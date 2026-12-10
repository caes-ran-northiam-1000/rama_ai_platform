"""Local event, job, health, and catalog snapshot services."""
from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .discovery import DiscoveryService


_STATUSES = {"queued", "running", "succeeded", "failed", "cancelled"}
_TRANSITIONS = {
    "queued": {"running", "failed", "cancelled"},
    "running": {"succeeded", "failed", "cancelled"},
    "succeeded": set(),
    "failed": set(),
    "cancelled": set(),
}


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ObservabilityStore:
    """Persist operational history locally without recording model/chat content."""

    def __init__(self, project_root: str | Path, database_path: str | Path | None = None):
        self.project_root = Path(project_root).expanduser().resolve()
        self.database_path = Path(database_path or self.project_root / ".rama" / "observability.sqlite3")
        if not self.database_path.is_absolute():
            self.database_path = self.project_root / self.database_path
        self.database_path = self.database_path.expanduser().resolve()
        if not self.database_path.is_relative_to(self.project_root):
            raise PermissionError("Observability storage must remain inside the project root.")
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.database_path.parent.chmod(0o700)
        except OSError:
            pass
        self._initialize()
        try:
            self.database_path.chmod(0o600)
        except OSError:
            pass

    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS operational_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    correlation_id TEXT,
                    message TEXT NOT NULL,
                    details_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_operational_events_timestamp
                    ON operational_events(timestamp DESC);
                CREATE TABLE IF NOT EXISTS operational_jobs (
                    job_id TEXT PRIMARY KEY,
                    job_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT,
                    progress INTEGER NOT NULL,
                    message TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    error_message TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_operational_jobs_created
                    ON operational_jobs(created_at DESC);
                CREATE TABLE IF NOT EXISTS health_snapshots (
                    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    status TEXT NOT NULL,
                    results_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS catalog_snapshots (
                    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    dataset_count INTEGER NOT NULL,
                    healthy_count INTEGER NOT NULL,
                    warning_count INTEGER NOT NULL,
                    unhealthy_count INTEGER NOT NULL,
                    unknown_count INTEGER NOT NULL,
                    snapshot_json TEXT NOT NULL
                );
                """
            )

    def record_event(
        self,
        event_type: str,
        message: str,
        *,
        severity: str = "info",
        actor: str = "local-system",
        correlation_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict:
        if not event_type.strip() or not message.strip():
            raise ValueError("event_type and message are required.")
        if severity not in {"debug", "info", "warning", "error", "critical"}:
            raise ValueError("Unsupported event severity.")
        payload = _json_object(details or {}, "event details")
        timestamp = _timestamp()
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO operational_events "
                "(timestamp, event_type, severity, actor, correlation_id, message, details_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    timestamp, event_type.strip(), severity, actor.strip() or "local-system",
                    correlation_id, message.strip(), json.dumps(payload, ensure_ascii=False),
                ),
            )
            event_id = cursor.lastrowid
        logging.getLogger("rama.observability").log(
            getattr(logging, severity.upper()), json.dumps({
                "event_id": event_id,
                "event_type": event_type.strip(),
                "severity": severity,
                "actor": actor.strip() or "local-system",
                "correlation_id": correlation_id,
                "message": message.strip(),
                "details": payload,
            }, ensure_ascii=False),
        )
        return {
            "event_id": event_id,
            "timestamp": timestamp,
            "event_type": event_type.strip(),
            "severity": severity,
            "actor": actor.strip() or "local-system",
            "correlation_id": correlation_id,
            "message": message.strip(),
            "details": payload,
        }

    def list_events(self, *, limit: int = 100, severity: str | None = None) -> list[dict]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000.")
        if severity is not None and severity not in {"debug", "info", "warning", "error", "critical"}:
            raise ValueError("Unsupported event severity.")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM operational_events "
                + ("WHERE severity = ? " if severity else "")
                + "ORDER BY event_id DESC LIMIT ?",
                (severity, limit) if severity else (limit,),
            ).fetchall()
        return [_event_dict(row) for row in rows]

    def create_job(
        self,
        job_type: str,
        *,
        message: str = "Queued",
        metadata: dict[str, Any] | None = None,
        job_id: str | None = None,
    ) -> dict:
        if not job_type.strip():
            raise ValueError("job_type is required.")
        identifier = job_id or uuid.uuid4().hex
        now = _timestamp()
        details = _json_object(metadata or {}, "job metadata")
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO operational_jobs "
                "(job_id, job_type, status, created_at, progress, message, metadata_json) "
                "VALUES (?, ?, 'queued', ?, 0, ?, ?)",
                (identifier, job_type.strip(), now, message.strip(), json.dumps(details, ensure_ascii=False)),
            )
        return self.get_job(identifier)

    def update_job(
        self,
        job_id: str,
        status: str,
        *,
        progress: int | None = None,
        message: str | None = None,
        error_message: str | None = None,
    ) -> dict:
        if status not in _STATUSES:
            raise ValueError("Unsupported job status.")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT status, progress, message FROM operational_jobs WHERE job_id = ?", (job_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown job ID: {job_id}")
            previous, old_progress, old_message = row["status"], row["progress"], row["message"]
            if previous in {"succeeded", "failed", "cancelled"}:
                raise ValueError(f"Job is already terminal: {previous}.")
            if status != previous and status not in _TRANSITIONS[previous]:
                raise ValueError(f"Invalid job transition: {previous} -> {status}.")
            next_progress = old_progress if progress is None else progress
            if isinstance(next_progress, bool) or not isinstance(next_progress, int) or not 0 <= next_progress <= 100:
                raise ValueError("Job progress must be an integer from 0 to 100.")
            if next_progress < old_progress:
                raise ValueError("Job progress cannot decrease.")
            if status == "succeeded":
                next_progress = 100
            started_at = _timestamp() if status == "running" and previous == "queued" else None
            completed_at = _timestamp() if status in {"succeeded", "failed", "cancelled"} else None
            connection.execute(
                "UPDATE operational_jobs SET status = ?, progress = ?, message = ?, "
                "error_message = ?, started_at = COALESCE(started_at, ?), "
                "completed_at = COALESCE(?, completed_at) WHERE job_id = ?",
                (
                    status, next_progress, message if message is not None else old_message,
                    error_message, started_at, completed_at, job_id,
                ),
            )
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> dict:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM operational_jobs WHERE job_id = ?", (job_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown job ID: {job_id}")
        return _job_dict(row)

    def list_jobs(self, *, limit: int = 100, status: str | None = None) -> list[dict]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000.")
        if status is not None and status not in _STATUSES:
            raise ValueError("Unsupported job status.")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM operational_jobs "
                + ("WHERE status = ? " if status else "")
                + "ORDER BY created_at DESC LIMIT ?",
                (status, limit) if status else (limit,),
            ).fetchall()
        return [_job_dict(row) for row in rows]

    def record_health(self, status: str, results: dict[str, Any]) -> dict:
        if status not in {"healthy", "warning", "unhealthy"}:
            raise ValueError("Health status must be healthy, warning, or unhealthy.")
        payload = _json_object(results, "health results")
        timestamp = _timestamp()
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO health_snapshots (timestamp, status, results_json) VALUES (?, ?, ?)",
                (timestamp, status, json.dumps(payload, ensure_ascii=False)),
            )
            snapshot_id = cursor.lastrowid
        return {"snapshot_id": snapshot_id, "timestamp": timestamp, "status": status, "results": payload}

    def latest_health(self) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM health_snapshots ORDER BY snapshot_id DESC LIMIT 1",
            ).fetchone()
        if row is None:
            return None
        return {
            "snapshot_id": row["snapshot_id"],
            "timestamp": row["timestamp"],
            "status": row["status"],
            "results": json.loads(row["results_json"]),
        }

    def run_health_check(self) -> dict:
        discovery = DiscoveryService(self.project_root)
        catalog = discovery.list_datasets()
        resources = discovery.list_resources()
        datasets = catalog["datasets"]
        counts = {
            status: sum(dataset["health_status"] == status for dataset in datasets)
            for status in ("healthy", "warning", "unhealthy", "unknown")
        }
        issues = []
        if catalog["scan_errors"]:
            issues.extend(catalog["scan_errors"])
        if counts["unhealthy"]:
            issues.append({
                "component": "datasets",
                "severity": "error",
                "message": f"{counts['unhealthy']} dataset(s) failed validation or inspection.",
            })
        if counts["unknown"]:
            issues.append({
                "component": "datasets",
                "severity": "warning",
                "message": f"{counts['unknown']} dataset(s) have unknown health or schema.",
            })
        result_status = "unhealthy" if any(
            issue.get("severity") == "error" for issue in issues
        ) else "warning" if issues else "healthy"
        result = {
            "status": result_status,
            "checked_at": _timestamp(),
            "project_root": str(self.project_root),
            "dataset_counts": counts,
            "dataset_count": len(datasets),
            "resource_count": len(resources["resources"]),
            "catalog_scan_errors": catalog["scan_errors"],
            "issues": issues,
        }
        snapshot = self.record_health(result_status, result)
        self.record_event(
            "health.checked",
            f"Local health check completed: {result_status}",
            severity="error" if result_status == "unhealthy" else "warning" if result_status == "warning" else "info",
            details={
                "dataset_count": result["dataset_count"],
                "resource_count": result["resource_count"],
                "issue_count": len(issues),
            },
        )
        return snapshot

    def snapshot_catalog(self) -> dict:
        catalog = DiscoveryService(self.project_root).list_datasets()
        datasets = catalog["datasets"]
        counts = {
            status: sum(dataset["health_status"] == status for dataset in datasets)
            for status in ("healthy", "warning", "unhealthy", "unknown")
        }
        timestamp = _timestamp()
        payload = {
            "scan_started_at": catalog["scan_started_at"],
            "scan_completed_at": catalog["scan_completed_at"],
            "dataset_ids": [dataset["dataset_id"] for dataset in datasets],
            "counts": counts,
            "scan_errors": catalog["scan_errors"],
        }
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO catalog_snapshots "
                "(timestamp, dataset_count, healthy_count, warning_count, unhealthy_count, unknown_count, snapshot_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    timestamp, len(datasets), counts["healthy"], counts["warning"],
                    counts["unhealthy"], counts["unknown"],
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
            snapshot_id = cursor.lastrowid
        return {"snapshot_id": snapshot_id, "timestamp": timestamp, **payload}

    def latest_catalog_snapshot(self) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM catalog_snapshots ORDER BY snapshot_id DESC LIMIT 1",
            ).fetchone()
        if row is None:
            return None
        return {
            "snapshot_id": row["snapshot_id"],
            "timestamp": row["timestamp"],
            **json.loads(row["snapshot_json"]),
        }


def _json_object(value: object, label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object.")
    try:
        serialized = json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must contain JSON-serializable values.") from exc
    return json.loads(serialized)


def _event_dict(row: sqlite3.Row) -> dict:
    return {
        "event_id": row["event_id"],
        "timestamp": row["timestamp"],
        "event_type": row["event_type"],
        "severity": row["severity"],
        "actor": row["actor"],
        "correlation_id": row["correlation_id"],
        "message": row["message"],
        "details": json.loads(row["details_json"]),
    }


def _job_dict(row: sqlite3.Row) -> dict:
    return {
        "job_id": row["job_id"],
        "job_type": row["job_type"],
        "status": row["status"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "progress": row["progress"],
        "message": row["message"],
        "metadata": json.loads(row["metadata_json"]),
        "error_message": row["error_message"],
    }
