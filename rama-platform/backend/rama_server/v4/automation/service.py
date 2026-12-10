"""WorkflowService — CRUD + run history for v4 automation.

Owns a dedicated sqlite store (default ``data/v4_automation.sqlite3`` —
separate from ``v4.sqlite3`` so the automation slice can land independently
of the missions/events schema). Schema is additive-only
(``CREATE TABLE IF NOT EXISTS``), PRAGMA-guarded, and idempotent like the
other v4 slices.

Tables:
- ``v4_workflows``        — stored ``WorkflowDefinition`` JSON + enabled flag
                            + schedule cursor (``next_run_at``) + misc engine
                            state (``state_json``: event cursors, etc.)
- ``v4_workflow_runs``    — one row per execution attempt group
- ``v4_workflow_run_steps`` — per-action results inside a run
- ``v4_workflow_seen_events`` — event-trigger dedup (workflow_id, event_id)
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ... import dbutil
from .model import WorkflowDefinition, WorkflowDefinitionError

SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS v4_workflows (
  workflow_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  name TEXT NOT NULL DEFAULT '',
  version TEXT NOT NULL DEFAULT '1.0.0',
  definition_json TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0,
  next_run_at TEXT,
  last_run_at TEXT,
  state_json TEXT,
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_workflows_tenant
  ON v4_workflows(tenant_id, enabled, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_workflows_due
  ON v4_workflows(enabled, next_run_at);

CREATE TABLE IF NOT EXISTS v4_workflow_runs (
  run_id TEXT PRIMARY KEY,
  workflow_id TEXT NOT NULL,
  tenant_id TEXT NOT NULL,
  trigger_type TEXT NOT NULL,
  trigger_ref TEXT,
  status TEXT NOT NULL DEFAULT 'running',
  attempt INTEGER NOT NULL DEFAULT 1,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  duration_ms REAL,
  error TEXT,
  condition_failed TEXT,
  inputs_json TEXT,
  outputs_json TEXT,
  cost REAL NOT NULL DEFAULT 0,
  steps_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_v4_workflow_runs_wf
  ON v4_workflow_runs(workflow_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_workflow_runs_status
  ON v4_workflow_runs(status, started_at DESC);

CREATE TABLE IF NOT EXISTS v4_workflow_run_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  action_type TEXT NOT NULL,
  status TEXT NOT NULL,
  approval_id TEXT,
  policy_decision TEXT,
  result_json TEXT,
  error TEXT,
  duration_ms REAL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_workflow_steps_run
  ON v4_workflow_run_steps(run_id, seq);

CREATE TABLE IF NOT EXISTS v4_workflow_seen_events (
  workflow_id TEXT NOT NULL,
  event_id TEXT NOT NULL,
  run_id TEXT,
  seen_at TEXT NOT NULL,
  PRIMARY KEY (workflow_id, event_id)
);
"""

WORKFLOW_JSON_FIELDS = ("definition_json", "state_json")
RUN_JSON_FIELDS = ("inputs_json", "outputs_json", "steps_json")

RUN_STATUSES = frozenset({
    "pending", "running", "awaiting_approval", "succeeded",
    "failed", "cancelled", "skipped",
})
TERMINAL_RUN_STATUSES = frozenset({
    "succeeded", "failed", "cancelled", "skipped",
})


class WorkflowError(Exception):
    """Base error for the automation slice."""


class WorkflowNotFoundError(WorkflowError):
    pass


class WorkflowConflictError(WorkflowError):
    """Optimistic-concurrency / state conflict."""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def _dumps(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _loads(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _row_to_dict(row: sqlite3.Row, json_fields: tuple[str, ...] = ()) -> dict[str, Any]:
    data = dict(row)
    for name in json_fields:
        if name.endswith("_json"):
            key = name[:-5]
            data[key] = _loads(data.pop(name, None),
                               [] if key.endswith("s") else {})
    return data


class WorkflowService:
    """CRUD + run-history store. Accepts a sqlite path or live connection."""

    def __init__(self, db: "str | Path | sqlite3.Connection"):
        self._owns_conn = not isinstance(db, sqlite3.Connection)
        if isinstance(db, sqlite3.Connection):
            self.conn = db
        else:
            path = Path(db)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = dbutil.connect(str(path), timeout=10, wal=True)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._ensure_schema()

    @property
    def db_path(self) -> Path | None:
        try:
            return Path(self.conn.execute("PRAGMA database_list").fetchone()[2])
        except Exception:  # noqa: BLE001
            return None

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> "WorkflowService":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _ensure_schema(self) -> None:
        with self._lock:
            self.conn.executescript(DDL)
            if self._owns_conn:
                dbutil.stamp_schema_version(
                    self.conn, "v4.automation", SCHEMA_VERSION)
            self.conn.commit()

    # ------------------------------------------------------------------
    # workflow CRUD
    # ------------------------------------------------------------------

    def _definition_from_row(self, row: sqlite3.Row) -> WorkflowDefinition:
        raw = _loads(row["definition_json"], {})
        return WorkflowDefinition.from_dict(raw)

    def _workflow_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        data = _row_to_dict(row, WORKFLOW_JSON_FIELDS)
        try:
            data["definition"] = self._definition_from_row(row).to_dict()
        except Exception:  # noqa: BLE001 - corrupt row still listable
            data["definition"] = _loads(row["definition_json"], {})
        data["enabled"] = bool(data.get("enabled"))
        return data

    def create(self, definition: "WorkflowDefinition | dict[str, Any]",
               *, tenant_id: str = "default",
               created_by: str | None = None) -> dict[str, Any]:
        """Create a workflow. New workflows are always stored disabled-safe:
        ``enabled`` comes from the definition (default False)."""
        if isinstance(definition, dict):
            definition = WorkflowDefinition.from_dict(definition)
        elif not isinstance(definition, WorkflowDefinition):
            raise WorkflowDefinitionError(
                f"expected WorkflowDefinition or dict, got {type(definition).__name__}")
        now = _utcnow()
        with self._lock:
            existing = self.conn.execute(
                "SELECT workflow_id FROM v4_workflows WHERE workflow_id=?",
                (definition.workflow_id,)).fetchone()
            if existing is not None:
                raise WorkflowConflictError(
                    f"workflow {definition.workflow_id!r} already exists")
            self.conn.execute(
                """
                INSERT INTO v4_workflows (
                    workflow_id, tenant_id, name, version, definition_json,
                    enabled, next_run_at, last_run_at, state_json,
                    created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?, ?)
                """,
                (definition.workflow_id, tenant_id, definition.name,
                 definition.version, _dumps(definition.to_dict()),
                 1 if definition.enabled else 0, created_by, now, now))
            self.conn.commit()
        return self.get(tenant_id, definition.workflow_id)

    def get(self, tenant_id: str, workflow_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM v4_workflows WHERE workflow_id=? AND tenant_id=?",
            (workflow_id, tenant_id)).fetchone()
        if row is None:
            raise WorkflowNotFoundError(
                f"workflow {workflow_id!r} not found")
        return self._workflow_dict(row)

    def get_definition(self, tenant_id: str,
                       workflow_id: str) -> WorkflowDefinition:
        row = self.conn.execute(
            "SELECT * FROM v4_workflows WHERE workflow_id=? AND tenant_id=?",
            (workflow_id, tenant_id)).fetchone()
        if row is None:
            raise WorkflowNotFoundError(
                f"workflow {workflow_id!r} not found")
        return self._definition_from_row(row)

    def list(self, tenant_id: str | None = None, *,
             enabled: bool | None = None,
             limit: int = 200) -> list[dict[str, Any]]:
        sql = "SELECT * FROM v4_workflows WHERE 1=1"
        args: list[Any] = []
        if tenant_id is not None:
            sql += " AND tenant_id=?"
            args.append(tenant_id)
        if enabled is not None:
            sql += " AND enabled=?"
            args.append(1 if enabled else 0)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 1000)))
        rows = self.conn.execute(sql, args).fetchall()
        return [self._workflow_dict(r) for r in rows]

    def update(self, tenant_id: str, workflow_id: str,
               definition: "WorkflowDefinition | dict[str, Any] | None" = None,
               *, name: str | None = None,
               enabled: bool | None = None) -> dict[str, Any]:
        """Replace the stored definition (and/or name/enabled flag).

        ``definition`` may omit ``workflow_id`` — the stored id wins.
        Bumps nothing automatically; callers manage ``version`` inside the
        definition itself.
        """
        if isinstance(definition, dict):
            merged = dict(definition)
            merged.setdefault("workflow_id", workflow_id)
            definition = WorkflowDefinition.from_dict(merged)
        elif isinstance(definition, WorkflowDefinition):
            if definition.workflow_id != workflow_id:
                raise WorkflowConflictError(
                    "definition workflow_id does not match path id")
        elif definition is not None:
            raise WorkflowDefinitionError(
                f"expected WorkflowDefinition or dict, got {type(definition).__name__}")

        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM v4_workflows WHERE workflow_id=? AND tenant_id=?",
                (workflow_id, tenant_id)).fetchone()
            if row is None:
                raise WorkflowNotFoundError(
                    f"workflow {workflow_id!r} not found")
            if definition is not None:
                defn_dict = definition.to_dict()
                self.conn.execute(
                    """UPDATE v4_workflows
                       SET definition_json=?, name=?, version=?, enabled=?,
                           updated_at=?
                       WHERE workflow_id=? AND tenant_id=?""",
                    (_dumps(defn_dict), definition.name or row["name"],
                     definition.version, 1 if definition.enabled else 0,
                     _utcnow(), workflow_id, tenant_id))
            else:
                sets, args = ["updated_at=?"], [_utcnow()]
                if name is not None:
                    sets.append("name=?")
                    args.append(name)
                if enabled is not None:
                    sets.append("enabled=?")
                    args.append(1 if enabled else 0)
                args.extend([workflow_id, tenant_id])
                self.conn.execute(
                    f"UPDATE v4_workflows SET {', '.join(sets)} "  # noqa: S608
                    "WHERE workflow_id=? AND tenant_id=?", args)
            self.conn.commit()
        return self.get(tenant_id, workflow_id)

    def set_enabled(self, tenant_id: str, workflow_id: str,
                    enabled: bool) -> dict[str, Any]:
        return self.update(tenant_id, workflow_id, enabled=enabled)

    def delete(self, tenant_id: str, workflow_id: str) -> None:
        """Hard-delete the definition; run history is retained."""
        with self._lock:
            cur = self.conn.execute(
                "DELETE FROM v4_workflows WHERE workflow_id=? AND tenant_id=?",
                (workflow_id, tenant_id))
            self.conn.commit()
        if cur.rowcount == 0:
            raise WorkflowNotFoundError(
                f"workflow {workflow_id!r} not found")

    # ------------------------------------------------------------------
    # schedule cursor / engine state
    # ------------------------------------------------------------------

    def claim_schedule(self, workflow_id: str, *,
                       next_run_at: "str | None") -> None:
        """Advance the schedule cursor BEFORE running (crash-safe)."""
        with self._lock:
            self.conn.execute(
                "UPDATE v4_workflows SET next_run_at=?, updated_at=? "
                "WHERE workflow_id=?",
                (next_run_at, _utcnow(), workflow_id))
            self.conn.commit()

    def set_state(self, workflow_id: str, state: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE v4_workflows SET state_json=?, updated_at=? "
                "WHERE workflow_id=?",
                (_dumps(state), _utcnow(), workflow_id))
            self.conn.commit()

    def get_state(self, workflow_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT state_json FROM v4_workflows WHERE workflow_id=?",
            (workflow_id,)).fetchone()
        return _loads(row["state_json"], {}) if row else {}

    def due_schedules(self, now_iso: str) -> list[sqlite3.Row]:
        """Enabled schedule workflows whose ``next_run_at`` is due."""
        return self.conn.execute(
            """SELECT * FROM v4_workflows
               WHERE enabled=1 AND next_run_at IS NOT NULL
                 AND next_run_at <= ?
                 AND json_extract(definition_json, '$.trigger.type')='schedule'""",
            (now_iso,)).fetchall()

    def event_workflows(self, tenant_id: str | None = None) -> list[sqlite3.Row]:
        sql = ("SELECT * FROM v4_workflows WHERE enabled=1 "
               "AND json_extract(definition_json, '$.trigger.type')='event'")
        args: list[Any] = []
        if tenant_id is not None:
            sql += " AND tenant_id=?"
            args.append(tenant_id)
        return self.conn.execute(sql, args).fetchall()

    def mark_run_at(self, workflow_id: str, when_iso: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE v4_workflows SET last_run_at=?, updated_at=? "
                "WHERE workflow_id=?",
                (when_iso, _utcnow(), workflow_id))
            self.conn.commit()

    def count_runs(self, workflow_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM v4_workflow_runs WHERE workflow_id=?",
            (workflow_id,)).fetchone()
        return int(row["n"]) if row else 0

    # ------------------------------------------------------------------
    # run records
    # ------------------------------------------------------------------

    def begin_run(self, *, workflow_id: str, tenant_id: str,
                  trigger_type: str, trigger_ref: str | None = None,
                  inputs: dict[str, Any] | None = None,
                  attempt: int = 1) -> dict[str, Any]:
        run_id = _new_id("wfr")
        now = _utcnow()
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO v4_workflow_runs (
                    run_id, workflow_id, tenant_id, trigger_type,
                    trigger_ref, status, attempt, started_at,
                    inputs_json, steps_json
                ) VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?, '[]')
                """,
                (run_id, workflow_id, tenant_id, trigger_type,
                 trigger_ref, attempt, now, _dumps(inputs)))
            self.conn.commit()
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM v4_workflow_runs WHERE run_id=?",
            (run_id,)).fetchone()
        return _row_to_dict(row, RUN_JSON_FIELDS) if row else None

    def list_runs(self, workflow_id: str | None = None, *,
                  tenant_id: str | None = None,
                  status: str | None = None,
                  limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT * FROM v4_workflow_runs WHERE 1=1"
        args: list[Any] = []
        if workflow_id is not None:
            sql += " AND workflow_id=?"
            args.append(workflow_id)
        if tenant_id is not None:
            sql += " AND tenant_id=?"
            args.append(tenant_id)
        if status is not None:
            sql += " AND status=?"
            args.append(status)
        sql += " ORDER BY started_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 500)))
        return [_row_to_dict(r, RUN_JSON_FIELDS)
                for r in self.conn.execute(sql, args).fetchall()]

    def finish_run(self, run_id: str, *, status: str,
                   error: str | None = None,
                   condition_failed: str | None = None,
                   outputs: dict[str, Any] | None = None,
                   cost: float = 0.0,
                   steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        if status not in RUN_STATUSES:
            raise WorkflowError(f"unknown run status {status!r}")
        now = _utcnow()
        # awaiting_approval is non-terminal: leave finished_at NULL so the
        # row reads as still-open.
        finished_at = now if status in TERMINAL_RUN_STATUSES else None
        with self._lock:
            row = self.conn.execute(
                "SELECT started_at FROM v4_workflow_runs WHERE run_id=?",
                (run_id,)).fetchone()
            duration_ms = None
            if row is not None:
                try:
                    start = datetime.fromisoformat(row["started_at"])
                    duration_ms = (datetime.now(timezone.utc)
                                   - start).total_seconds() * 1000.0
                except (TypeError, ValueError):
                    duration_ms = None
            self.conn.execute(
                """
                UPDATE v4_workflow_runs
                   SET status=?, finished_at=?, duration_ms=?, error=?,
                       condition_failed=?, outputs_json=?, cost=?,
                       steps_json=?
                 WHERE run_id=?
                """,
                (status, finished_at, duration_ms, error, condition_failed,
                 _dumps(outputs), float(cost or 0.0),
                 _dumps(steps or []), run_id))
            self.conn.commit()
        run = self.get_run(run_id)
        if run is None:
            raise WorkflowNotFoundError(f"run {run_id!r} not found")
        return run

    def add_step(self, run_id: str, *, seq: int, action_type: str,
                 status: str, approval_id: str | None = None,
                 policy_decision: str | None = None,
                 result: dict[str, Any] | None = None,
                 error: str | None = None,
                 duration_ms: float | None = None) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO v4_workflow_run_steps (
                    run_id, seq, action_type, status, approval_id,
                    policy_decision, result_json, error, duration_ms,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, seq, action_type, status, approval_id,
                 policy_decision, _dumps(result), error, duration_ms,
                 _utcnow()))
            self.conn.commit()

    def list_steps(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM v4_workflow_run_steps WHERE run_id=? ORDER BY seq",
            (run_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["result"] = _loads(d.pop("result_json", None), {})
            out.append(d)
        return out

    # ------------------------------------------------------------------
    # event dedup
    # ------------------------------------------------------------------

    def seen_event(self, workflow_id: str, event_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM v4_workflow_seen_events "
            "WHERE workflow_id=? AND event_id=?",
            (workflow_id, event_id)).fetchone()
        return row is not None

    def mark_event_seen(self, workflow_id: str, event_id: str,
                        run_id: str | None = None) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO v4_workflow_seen_events "
                "(workflow_id, event_id, run_id, seen_at) VALUES (?,?,?,?)",
                (workflow_id, event_id, run_id, _utcnow()))
            self.conn.commit()


__all__ = [
    "DDL",
    "RUN_STATUSES",
    "TERMINAL_RUN_STATUSES",
    "WORKFLOW_JSON_FIELDS",
    "RUN_JSON_FIELDS",
    "WorkflowConflictError",
    "WorkflowError",
    "WorkflowNotFoundError",
    "WorkflowService",
]
