"""ApprovalService — approval inbox over ``v4_approvals``.

Implements the approval-request contract from
``docs/v4/packages/master_v4/07_INTELLIGENCE_AND_AGENTS/APPROVAL_AND_EVALUATION.md``:

- every request states requester, action, purpose, data scope, permissions,
  consequences/reversibility, cost, evidence and expiry/choices;
- decisions are scoped to ``action_payload_hash``, time-bound (``expires_at``)
  and revocable;
- **approval is not authorization**: ``validate_for_execution`` is the
  re-check the execution path must call — it never bypasses access control.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from functools import wraps
from datetime import datetime, timezone
from typing import Any

from ._common import (
    ApprovalError,
    ApprovalNotFoundError,
    ApprovalStateError,
    ForbiddenError,
    Principal,
    connect,
    decode_cursor,
    dumps,
    emit_event,
    encode_cursor,
    loads,
    new_id,
    row_to_dict,
    utcnow,
)

APPROVAL_JSON_FIELDS = (
    "action_payload_json",
    "data_scope_json",
    "permissions_json",
    "cost_json",
    "evidence_json",
    "choices_json",
)

# approval payload hash = sha256 over canonical JSON of the action payload.
def payload_hash(action_payload: dict[str, Any]) -> str:
    blob = json.dumps(
        action_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _serialized(method):
    """Guard operations on the service's single SQLite connection."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapped


class ApprovalService:
    """Approval request lifecycle: create -> decide -> (revoke)."""

    def __init__(self, db: sqlite3.Connection | str):
        from pathlib import Path as _P

        self._owns_conn = isinstance(db, (str, _P))
        # The V5 agent runtime can invoke this service from worker threads and
        # closes it during app shutdown. Serialize access to the shared SQLite
        # connection and permit its owner to close it from the lifespan thread.
        self._lock = threading.RLock()
        self.conn = connect(db, check_same_thread=False)

    def close(self) -> None:
        with self._lock:
            if self._owns_conn:
                self.conn.close()

    def __enter__(self) -> "ApprovalService":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- serialization -------------------------------------------------------

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return row_to_dict(row, APPROVAL_JSON_FIELDS)

    # -- visibility ------------------------------------------------------------

    @staticmethod
    def _visibility_clause(principal: Principal, params: list[Any]) -> str:
        """Approvals visible to: requester, designated approver, tenant admin."""
        scope = "(requested_by = ? OR approver_id = ?"
        params.extend([principal.user_id, principal.user_id])
        if principal.is_admin:
            scope += " OR ? = 1"
            params.append(1)
        scope += ")"
        clauses = ["tenant_id = ?", scope]
        params.insert(0, principal.tenant_id)
        return " AND ".join(clauses)

    def _fetch_visible(self, principal: Principal, approval_id: str) -> sqlite3.Row:
        params: list[Any] = []
        clause = self._visibility_clause(principal, params)
        sql = f"SELECT * FROM v4_approvals WHERE id = ? AND {clause}"
        row = self.conn.execute(sql, [approval_id] + params).fetchone()
        if row is None:
            raise ApprovalNotFoundError(f"approval {approval_id!r} not found")
        return row

    def _can_decide(self, principal: Principal, row: sqlite3.Row) -> bool:
        if principal.is_admin:
            return True
        if row["approver_id"]:
            return row["approver_id"] == principal.user_id
        # Unassigned approvals: any tenant member except the requester.
        return principal.tenant_id == row["tenant_id"] and (
            row["requested_by"] != principal.user_id
        )

    # -- create ------------------------------------------------------------------

    @_serialized
    def create(
        self,
        principal: Principal,
        *,
        action_type: str,
        action_payload: dict[str, Any],
        purpose: str,
        consequence: str,
        data_scope: dict[str, Any] | None = None,
        permissions: list[str] | None = None,
        reversible: bool = False,
        cost: dict[str, Any] | None = None,
        evidence: dict[str, Any] | None = None,
        choices: list[str] | None = None,
        approver_id: str | None = None,
        mission_id: str | None = None,
        expires_at: str | None = None,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        """Open an approval request bound to ``sha256(action_payload)``."""
        if not action_type or not action_type.strip():
            raise ApprovalError("action_type is required")
        if not isinstance(action_payload, dict):
            raise ApprovalError("action_payload must be a dict")
        if not purpose or not purpose.strip():
            raise ApprovalError("purpose is required")
        if not consequence or not consequence.strip():
            raise ApprovalError("consequence is required")

        now = utcnow()
        approval_id = new_id("apr")
        phash = payload_hash(action_payload)
        self.conn.execute(
            """
            INSERT INTO v4_approvals (
                id, tenant_id, mission_id, requested_by, approver_id,
                action_type, action_payload_hash, action_payload_json,
                purpose, data_scope_json, permissions_json, consequence,
                cost_json, evidence_json, reversible, choices_json,
                status, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                approval_id,
                principal.tenant_id,
                mission_id,
                principal.user_id,
                approver_id,
                action_type.strip(),
                phash,
                dumps(action_payload),
                purpose.strip(),
                dumps(data_scope),
                dumps(permissions or []),
                consequence.strip(),
                dumps(cost),
                dumps(evidence),
                1 if reversible else 0,
                dumps(choices or ["approve", "deny"]),
                expires_at,
                now,
            ),
        )
        self.conn.commit()
        emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type="approval.requested",
            object_type="approval",
            object_id=approval_id,
            actor=principal.actor_json(),
            payload={
                "action_type": action_type.strip(),
                "action_payload_hash": phash,
                "mission_id": mission_id,
                "expires_at": expires_at,
            },
            correlation_id=correlation_id,
        )
        self.conn.commit()
        return self.get(principal, approval_id)

    @_serialized
    def get(self, principal: Principal, approval_id: str) -> dict[str, Any]:
        return self._to_dict(self._fetch_visible(principal, approval_id))

    @_serialized
    def list(
        self,
        principal: Principal,
        *,
        status: str | None = None,
        mission_id: str | None = None,
        action_type: str | None = None,
        cursor: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit or 25), 100))
        params: list[Any] = []
        clause = self._visibility_clause(principal, params)
        sql = f"SELECT * FROM v4_approvals WHERE {clause}"
        if status is not None:
            sql += " AND status = ?"
            params.append(status)
        if mission_id is not None:
            sql += " AND mission_id = ?"
            params.append(mission_id)
        if action_type is not None:
            sql += " AND action_type = ?"
            params.append(action_type)

        key = decode_cursor(cursor)
        if key is not None:
            created_at, object_id = key
            sql += " AND (created_at < ? OR (created_at = ? AND id < ?))"
            params.extend([created_at, created_at, object_id])

        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(limit + 1)
        rows = self.conn.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = [self._to_dict(r) for r in rows]
        next_cursor = None
        if has_more and rows:
            last = rows[-1]
            next_cursor = encode_cursor(last["created_at"], last["id"])
        return {"items": items, "next_cursor": next_cursor, "limit": limit}

    # -- decide -------------------------------------------------------------------

    def _check_decidable(self, row: sqlite3.Row, decision_payload_hash: str | None) -> None:
        if row["status"] != "pending":
            raise ApprovalStateError(
                f"approval is {row['status']!r}, not pending"
            )
        expires = _parse_ts(row["expires_at"])
        if expires is not None and datetime.now(timezone.utc) > expires:
            self.conn.execute(
                "UPDATE v4_approvals SET status = 'expired' WHERE id = ?",
                (row["id"],),
            )
            self.conn.commit()
            raise ApprovalStateError("approval has expired")
        if decision_payload_hash is not None and (
            decision_payload_hash != row["action_payload_hash"]
        ):
            raise ApprovalStateError(
                "payload hash mismatch: decision is not bound to this action"
            )

    @_serialized
    def decide(
        self,
        principal: Principal,
        approval_id: str,
        decision: str,
        *,
        decision_payload_hash: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Approve or deny a pending request.

        ``decision_payload_hash`` optionally re-binds the decision to the exact
        action payload hash the approver reviewed (defence against TOCTOU).
        """
        if decision not in ("approve", "deny"):
            raise ApprovalError("decision must be 'approve' or 'deny'")
        row = self._fetch_visible(principal, approval_id)
        if not self._can_decide(principal, row):
            raise ForbiddenError("principal may not decide this approval")
        self._check_decidable(row, decision_payload_hash)

        now = utcnow()
        new_status = "approved" if decision == "approve" else "denied"
        cur = self.conn.execute(
            """
            UPDATE v4_approvals
               SET status = ?, decided_by = ?, decided_at = ?, decision_note = ?
             WHERE id = ? AND status = 'pending'
            """,
            (new_status, principal.user_id, now, note, approval_id),
        )
        if cur.rowcount == 0:
            raise ApprovalStateError("approval is no longer pending")
        self.conn.commit()

        event_type = "approval.granted" if decision == "approve" else "approval.denied"
        emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type=event_type,
            object_type="approval",
            object_id=approval_id,
            actor=principal.actor_json(),
            payload={
                "decision": decision,
                "decided_by": principal.user_id,
                "action_type": row["action_type"],
                "action_payload_hash": row["action_payload_hash"],
                "mission_id": row["mission_id"],
            },
        )
        self.conn.commit()
        return self.get(principal, approval_id)

    @_serialized
    def revoke(
        self,
        principal: Principal,
        approval_id: str,
        *,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Revoke a granted approval (decider, requester or admin)."""
        row = self._fetch_visible(principal, approval_id)
        allowed = (
            principal.is_admin
            or row["decided_by"] == principal.user_id
            or row["requested_by"] == principal.user_id
        )
        if not allowed:
            raise ForbiddenError("principal may not revoke this approval")
        if row["status"] != "approved" or row["revoked_at"]:
            raise ApprovalStateError("only an active approved grant can be revoked")
        now = utcnow()
        self.conn.execute(
            "UPDATE v4_approvals SET revoked_at = ?, status = 'revoked', "
            "decision_note = COALESCE(?, decision_note) WHERE id = ?",
            (now, note, approval_id),
        )
        self.conn.commit()
        emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type="approval.revoked",
            object_type="approval",
            object_id=approval_id,
            actor=principal.actor_json(),
            payload={"previous_status": "approved", "note": note},
        )
        self.conn.commit()
        return self.get(principal, approval_id)

    # -- execution-time re-check ---------------------------------------------------

    @_serialized
    def validate_for_execution(
        self,
        principal: Principal,
        *,
        action_type: str,
        action_payload: dict[str, Any],
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        """Re-check that a valid approval exists for this exact action.

        Approval is NOT authorization: callers must still enforce their own
        access control. This only answers "was this exact payload approved,
        unexpired and unrevoked?". Raises ApprovalStateError when not.
        """
        phash = payload_hash(action_payload)
        tenant = tenant_id or principal.tenant_id
        now = utcnow()
        row = self.conn.execute(
            """
            SELECT * FROM v4_approvals
             WHERE tenant_id = ? AND action_type = ?
               AND action_payload_hash = ? AND status = 'approved'
               AND revoked_at IS NULL
             ORDER BY decided_at DESC LIMIT 1
            """,
            (tenant, action_type, phash),
        ).fetchone()
        if row is None:
            raise ApprovalStateError(
                f"no valid approval for action {action_type!r} payload"
            )
        expires = _parse_ts(row["expires_at"])
        if expires is not None and datetime.now(timezone.utc) > expires:
            raise ApprovalStateError("approval has expired")
        return self._to_dict(row)

    @_serialized
    def find_valid(
        self,
        *,
        tenant_id: str,
        action_type: str,
        action_payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Non-raising variant of ``validate_for_execution``."""
        try:
            probe = Principal(tenant_id=tenant_id, user_id="__system__")
            return self.validate_for_execution(
                probe, action_type=action_type, action_payload=action_payload,
                tenant_id=tenant_id,
            )
        except ApprovalStateError:
            return None


__all__ = [
    "ApprovalService",
    "payload_hash",
    "APPROVAL_JSON_FIELDS",
    "ApprovalError",
    "ApprovalNotFoundError",
    "ApprovalStateError",
    "ForbiddenError",
    "loads",
    "dumps",
]
