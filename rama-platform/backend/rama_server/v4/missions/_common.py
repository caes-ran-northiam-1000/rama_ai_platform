"""Shared plumbing for the v4 missions vertical slice.

Provides:
- additive sqlite schema for ``v4_missions``, ``v4_approvals`` and
  ``v4_domain_events`` (extends the direction schema in
  ``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/schema_v4_direction.sql``
  with the mission-template fields and approval-inbox fields required by
  ``07_INTELLIGENCE_AND_AGENTS/APPROVAL_AND_EVALUATION.md``);
- the ``Principal`` scope type used for workspace+owner visibility checks;
- a small exception hierarchy;
- ``emit_event`` which delegates to ``rama_server.v4.events`` when that module
  exists and otherwise falls back to a durable stub that writes a row into
  ``v4_domain_events``.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ... import dbutil

SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS v4_missions (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  workspace_id TEXT,
  project_id TEXT,
  owner_id TEXT NOT NULL,
  title TEXT NOT NULL,
  goal TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft',
  version INTEGER NOT NULL DEFAULT 1,
  scope_json TEXT,
  evidence_standard TEXT,
  subquestions_json TEXT NOT NULL DEFAULT '[]',
  deliverables_json TEXT NOT NULL DEFAULT '[]',
  budget_json TEXT,
  stop_conditions_json TEXT NOT NULL DEFAULT '[]',
  open_questions_json TEXT NOT NULL DEFAULT '[]',
  plan_json TEXT,
  plan_version INTEGER NOT NULL DEFAULT 0,
  plan_hash TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_missions_tenant_updated
  ON v4_missions(tenant_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_missions_workspace
  ON v4_missions(tenant_id, workspace_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_missions_owner
  ON v4_missions(tenant_id, owner_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS v4_approvals (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  mission_id TEXT,
  requested_by TEXT NOT NULL,
  approver_id TEXT,
  action_type TEXT NOT NULL,
  action_payload_hash TEXT NOT NULL,
  action_payload_json TEXT,
  purpose TEXT,
  data_scope_json TEXT,
  permissions_json TEXT,
  consequence TEXT NOT NULL,
  cost_json TEXT,
  evidence_json TEXT,
  reversible INTEGER NOT NULL DEFAULT 0,
  choices_json TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  expires_at TEXT,
  decided_by TEXT,
  decided_at TEXT,
  decision_note TEXT,
  revoked_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_approvals_tenant_status
  ON v4_approvals(tenant_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_approvals_mission
  ON v4_approvals(tenant_id, mission_id);

CREATE TABLE IF NOT EXISTS v4_domain_events (
  event_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  event_version INTEGER NOT NULL,
  occurred_at TEXT NOT NULL,
  actor_json TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  correlation_id TEXT NOT NULL,
  causation_id TEXT,
  idempotency_key TEXT,
  payload_json TEXT NOT NULL,
  published_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_events_object
  ON v4_domain_events(tenant_id, object_type, object_id, occurred_at);
"""


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class MissionError(Exception):
    """Base error for the missions slice."""


class NotFoundError(MissionError):
    """Object does not exist or is not visible to the principal."""


class ForbiddenError(MissionError):
    """Principal may see the object but may not perform the mutation."""


class VersionConflictError(MissionError):
    """Optimistic-concurrency precondition failed (If-Match / version)."""


class InvalidTransitionError(MissionError):
    """Requested lifecycle transition is not allowed."""


class ApprovalError(MissionError):
    """Base error for the approvals slice."""


class ApprovalNotFoundError(ApprovalError):
    pass


class ApprovalStateError(ApprovalError):
    """Approval is not pending / expired / revoked / hash mismatch."""


# ---------------------------------------------------------------------------
# Principal + db helpers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Principal:
    """Authenticated caller scope.

    ``workspace_ids`` are the workspaces the principal can see; ``is_admin``
    grants tenant-wide visibility (still tenant-scoped).
    """

    tenant_id: str
    user_id: str
    workspace_ids: tuple[str, ...] = ()
    is_admin: bool = False

    def actor_json(self) -> dict[str, Any]:
        return {
            "kind": "user",
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
            "is_admin": self.is_admin,
        }


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def connect(db: "sqlite3.Connection | str | Path", *,
            check_same_thread: bool = True) -> sqlite3.Connection:
    """Accept an existing connection or a filesystem path; return a Connection."""
    if isinstance(db, sqlite3.Connection):
        conn = db
    else:
        conn = dbutil.connect(str(db), timeout=10, wal=True,
                              check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    dbutil.stamp_schema_version(conn, "v4.missions", SCHEMA_VERSION)
    conn.commit()
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)
    conn.commit()


def dumps(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def loads(raw: str | None, default: Any) -> Any:
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def row_to_dict(row: sqlite3.Row, json_fields: tuple[str, ...] = ()) -> dict[str, Any]:
    data = dict(row)
    for name in json_fields:
        if name.endswith("_json"):
            key = name[:-5]
            data[key] = loads(data.pop(name, None), [] if key.endswith("s") else {})
    return data


# ---------------------------------------------------------------------------
# Domain events
# ---------------------------------------------------------------------------

def emit_event(
    conn: sqlite3.Connection,
    *,
    tenant_id: str,
    event_type: str,
    object_type: str,
    object_id: str,
    actor: dict[str, Any],
    payload: dict[str, Any] | None = None,
    correlation_id: str | None = None,
    causation_id: str | None = None,
    idempotency_key: str | None = None,
    event_version: int = 1,
) -> str:
    """Emit a v4 domain event.

    Delegates to ``rama_server.v4.events.emit`` when that module is importable;
    otherwise writes a durable row into ``v4_domain_events`` (stub emit).
    """
    v4_events = None
    try:  # pragma: no cover - exercised only when the package lands
        from rama_server.v4 import events as v4_events  # type: ignore
    except Exception:
        v4_events = None

    if v4_events is not None and hasattr(v4_events, "emit"):
        try:
            return v4_events.emit(
                conn,
                tenant_id=tenant_id,
                event_type=event_type,
                object_type=object_type,
                object_id=object_id,
                actor=actor,
                payload=payload or {},
                correlation_id=correlation_id,
                causation_id=causation_id,
                idempotency_key=idempotency_key,
            )
        except TypeError:
            # Signature drift in the real module — fall through to stub.
            pass

    event_id = new_id("evt")
    conn.execute(
        """
        INSERT INTO v4_domain_events (
            event_id, tenant_id, event_type, event_version, occurred_at,
            actor_json, object_type, object_id, correlation_id, causation_id,
            idempotency_key, payload_json, published_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            tenant_id,
            event_type,
            event_version,
            utcnow(),
            json.dumps(actor, ensure_ascii=False, sort_keys=True),
            object_type,
            object_id,
            correlation_id or uuid.uuid4().hex,
            causation_id,
            idempotency_key,
            json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
            None,
        ),
    )
    return event_id


def decode_cursor(cursor: str | None) -> tuple[str, str] | None:
    """Cursor = base64url('updated_at|id') for keyset pagination."""
    import base64

    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        updated_at, sep, object_id = raw.partition("|")
        if not sep or not updated_at or not object_id:
            return None
        return updated_at, object_id
    except Exception:
        return None


def encode_cursor(updated_at: str, object_id: str) -> str:
    import base64

    return base64.urlsafe_b64encode(f"{updated_at}|{object_id}".encode("utf-8")).decode("ascii")
