"""Durable store for V5 research missions.

Owns a dedicated SQLite file — ``data/v5_research.sqlite3`` by default —
following the same single-connection + ``RLock`` convention as
``v4/research/store.py`` (``ResearchRunStore``) and
``sydney/platform_hardening/sydney_jobs.JobStore``.

Two tables:

- ``v5_research_missions`` — the mission record: question, scope, evidence
  requirements, lifecycle status, linked v4 research run id and the stored
  synthesis artifact.
- ``v5_research_steps`` — one row per pipeline step
  (``plan -> retrieve -> extract -> synthesize -> verify``) with its own
  status/timestamps, so step progress survives restarts and is auditable.

The same connection also hosts the V4 missions schema
(``v4_approvals`` / ``v4_domain_events`` via
``rama_server.v4.missions._common.ensure_schema``) so the mission service can
reuse ``ApprovalService`` and ``emit_event`` without a second database.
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

from ...data_paths import canonical_data_root, store_path

from ... import dbutil

__all__ = [
    "ResearchMissionStore",
    "DEFAULT_DB_NAME",
    "MISSION_STATUSES",
    "TERMINAL_STATUSES",
    "STEP_NAMES",
    "STEP_STATUSES",
]

DEFAULT_DB_NAME = "v5_research.sqlite3"
SCHEMA_VERSION = 1

_UNSET = object()  # sentinel: distinguish "leave current_step alone" from NULL

# Mission-level lifecycle. ``evidence_ready`` means the synthesis artifact
# (structured answer + claim/evidence links) exists and passed verification;
# ``completed`` is only reached after any required consequential action
# (publish/export) has cleared the approval gate — or when the caller closes
# the mission without one.
MISSION_STATUSES = frozenset({
    "draft", "planned", "running", "evidence_ready", "completed",
    "failed", "cancelled",
})
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})

# The five durable research steps (Phase-3/5 spec): plan -> retrieve ->
# extract -> synthesize -> verify.
STEP_NAMES = ("plan", "retrieve", "extract", "synthesize", "verify")
STEP_STATUSES = frozenset({
    "pending", "running", "completed", "failed", "skipped",
})

# Allowed mission-status transitions. Approval-gated actions do not add
# states; they are recorded as action intents + approval rows.
TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"planned", "failed", "cancelled"}),
    "planned": frozenset({"running", "failed", "cancelled"}),
    "running": frozenset({"evidence_ready", "failed", "cancelled"}),
    "evidence_ready": frozenset({"completed", "failed", "cancelled"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v5_research_missions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT '',
    workspace_id TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL DEFAULT '',
    project_id TEXT,
    title TEXT NOT NULL DEFAULT '',
    question TEXT NOT NULL,
    scope_json TEXT NOT NULL DEFAULT '{}',
    evidence_requirements_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'draft',
    current_step TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    plan_json TEXT,
    request_json TEXT,
    run_id TEXT,
    result_json TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    completed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_v5_research_missions_scope
    ON v5_research_missions(tenant_id, workspace_id, owner_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_v5_research_missions_status
    ON v5_research_missions(status, updated_at DESC);

CREATE TABLE IF NOT EXISTS v5_research_steps (
    mission_id TEXT NOT NULL,
    step TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    detail_json TEXT NOT NULL DEFAULT '{}',
    started_at REAL,
    finished_at REAL,
    elapsed_ms REAL,
    error TEXT,
    PRIMARY KEY (mission_id, step)
);
CREATE INDEX IF NOT EXISTS idx_v5_research_steps_mission
    ON v5_research_steps(mission_id);
"""


class ResearchMissionStore:
    """SQLite-backed mission/step registry. Thread-safe via a single RLock."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = dbutil.open_store(
            self.path, store="v5.research", schema_version=SCHEMA_VERSION,
            check_same_thread=False, row_factory=sqlite3.Row, wal=True)
        self._conn.executescript(_SCHEMA)
        # Reuse the V4 missions schema on the same connection so
        # ApprovalService + emit_event work without a second database file.
        try:
            from ...v4.missions import _common as v4_common
            v4_common.ensure_schema(self._conn)
        except Exception:  # noqa: BLE001 - v4 schema is additive/reused
            pass
        self._conn.commit()

    # -- writes ---------------------------------------------------------------
    def create_mission(
        self,
        *,
        question: str,
        tenant_id: str = "",
        workspace_id: str = "",
        owner_id: str = "",
        project_id: str | None = None,
        title: str = "",
        scope: Mapping[str, Any] | None = None,
        evidence_requirements: Mapping[str, Any] | None = None,
        mission_id: str | None = None,
    ) -> str:
        mid = mission_id or f"rm_{uuid.uuid4().hex[:20]}"
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO v5_research_missions
                (id, tenant_id, workspace_id, owner_id, project_id, title,
                 question, scope_json, evidence_requirements_json, status,
                 current_step, version, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', NULL, 1, ?, ?)
                """,
                (
                    mid, tenant_id, workspace_id, owner_id, project_id,
                    title or question[:120], question,
                    _dumps(dict(scope or {})),
                    _dumps(dict(evidence_requirements or {})),
                    now, now,
                ),
            )
            for step in STEP_NAMES:
                self._conn.execute(
                    """
                    INSERT INTO v5_research_steps
                    (mission_id, step, status, detail_json)
                    VALUES (?, ?, 'pending', '{}')
                    """,
                    (mid, step),
                )
            self._conn.commit()
        return mid

    def update_mission(self, mission_id: str, *, status: str | None = None,
                       current_step: Any = _UNSET,
                       plan: Mapping[str, Any] | None = None,
                       request: Mapping[str, Any] | None = None,
                       run_id: str | None = None,
                       result: Mapping[str, Any] | None = None,
                       error: str | None = None,
                       project_id: Any = _UNSET,
                       bump_version: bool = True) -> None:
        sets: list[str] = []
        args: list[Any] = []
        if status is not None:
            sets.append("status = ?")
            args.append(status)
            if status in TERMINAL_STATUSES:
                sets.append("completed_at = ?")
                args.append(time.time())
        if current_step is not _UNSET:
            sets.append("current_step = ?")
            args.append(current_step)
        if plan is not None:
            sets.append("plan_json = ?")
            args.append(_dumps(dict(plan)))
        if request is not None:
            sets.append("request_json = ?")
            args.append(_dumps(dict(request)))
        if run_id is not None:
            sets.append("run_id = ?")
            args.append(run_id)
        if result is not None:
            sets.append("result_json = ?")
            args.append(_dumps(dict(result)))
        if error is not None:
            sets.append("error = ?")
            args.append(str(error)[:2000])
        if project_id is not _UNSET:
            sets.append("project_id = ?")
            args.append(project_id)
        if not sets:
            return
        if bump_version:
            sets.append("version = version + 1")
        sets.append("updated_at = ?")
        args.append(time.time())
        args.append(mission_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE v5_research_missions SET {', '.join(sets)} "
                "WHERE id = ?",
                args,
            )
            self._conn.commit()

    def transition(self, mission_id: str, to_status: str,
                   *, note: str | None = None) -> dict[str, Any] | None:
        """Guarded status transition; returns the updated row or None."""
        row = self.get(mission_id)
        if row is None:
            return None
        allowed = TRANSITIONS.get(row["status"], frozenset())
        if to_status not in allowed:
            raise ValueError(
                f"invalid mission transition: {row['status']} -> {to_status}")
        self.update_mission(mission_id, status=to_status)
        return self.get(mission_id)

    # -- steps -----------------------------------------------------------------
    def begin_step(self, mission_id: str, step: str,
                   detail: Mapping[str, Any] | None = None) -> None:
        if step not in STEP_NAMES:
            raise ValueError(f"unknown research step: {step!r}")
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                UPDATE v5_research_steps
                   SET status = 'running', started_at = ?, finished_at = NULL,
                       elapsed_ms = NULL, error = NULL, detail_json = ?
                 WHERE mission_id = ? AND step = ?
                """,
                (now, _dumps(dict(detail or {})), mission_id, step),
            )
            self._conn.execute(
                "UPDATE v5_research_missions SET current_step = ?, "
                "updated_at = ? WHERE id = ?",
                (step, now, mission_id),
            )
            self._conn.commit()

    def finish_step(self, mission_id: str, step: str, *,
                    status: str = "completed",
                    detail: Mapping[str, Any] | None = None,
                    error: str | None = None) -> None:
        if status not in STEP_STATUSES:
            raise ValueError(f"unknown step status: {status!r}")
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT started_at FROM v5_research_steps "
                "WHERE mission_id = ? AND step = ?",
                (mission_id, step),
            ).fetchone()
            started = row["started_at"] if row else None
            elapsed = ((now - started) * 1000.0) if started else None
            self._conn.execute(
                """
                UPDATE v5_research_steps
                   SET status = ?, finished_at = ?, elapsed_ms = ?,
                       error = ?, detail_json = ?
                 WHERE mission_id = ? AND step = ?
                """,
                (status, now, elapsed,
                 (str(error)[:1000] if error else None),
                 _dumps(dict(detail or {})), mission_id, step),
            )
            self._conn.execute(
                "UPDATE v5_research_missions SET updated_at = ? WHERE id = ?",
                (now, mission_id),
            )
            self._conn.commit()

    # -- reads ------------------------------------------------------------------
    def get(self, mission_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM v5_research_missions WHERE id = ?",
                (mission_id,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_dict(row)

    def get_steps(self, mission_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM v5_research_steps WHERE mission_id = ? "
                "ORDER BY rowid",
                (mission_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = _loads(d.pop("detail_json", None), {})
            d["started_at"] = _iso(d.get("started_at"))
            d["finished_at"] = _iso(d.get("finished_at"))
            out.append(d)
        return out

    def list_missions(self, *, tenant_id: str | None = None,
                      workspace_id: str | None = None,
                      owner_id: str | None = None,
                      status: str | None = None, limit: int = 50
                      ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        for col, val in (("tenant_id", tenant_id),
                         ("workspace_id", workspace_id),
                         ("owner_id", owner_id),
                         ("status", status)):
            if val is not None:
                clauses.append(f"{col} = ?")
                args.append(val)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(int(limit), 500))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM v5_research_missions {where} "
                "ORDER BY created_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    # -- internals -----------------------------------------------------------------
    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["scope"] = _loads(data.pop("scope_json", None), {})
        data["evidence_requirements"] = _loads(
            data.pop("evidence_requirements_json", None), {})
        data["plan"] = _loads(data.pop("plan_json", None), None)
        data["request"] = _loads(data.pop("request_json", None), {})
        data["result"] = _loads(data.pop("result_json", None), None)
        data["created_at"] = _iso(data.get("created_at"))
        data["updated_at"] = _iso(data.get("updated_at"))
        data["completed_at"] = _iso(data.get("completed_at"))
        return data

    @property
    def connection(self) -> sqlite3.Connection:
        """Raw connection (shared with v4 approvals/events on this store)."""
        return self._conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _dumps(value: Any) -> str:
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


def _iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def default_store_path(data_root: str | Path | None = None) -> Path:
    """Canonical location under the active grouped or legacy data layout."""
    root = Path(data_root) if data_root else canonical_data_root()
    return store_path(root, "v5", DEFAULT_DB_NAME)
