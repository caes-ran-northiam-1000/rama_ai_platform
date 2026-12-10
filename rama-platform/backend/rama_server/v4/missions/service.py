"""MissionService — CRUD + lifecycle for ``v4_missions``.

Vertical slice v1: workspace+owner scoped, optimistic concurrency via the
``version`` column (If-Match precondition), keyset cursor pagination, soft
delete, and domain events on create/transition.

Lifecycle (docs/v4 .../08_RESEARCH_AND_ANALYSIS/MISSIONS_AND_RESEARCH_STUDIO.md,
adapted to the task's state names)::

    draft -> planned -> awaiting_approval -> running -> evidence -> report
         -> done
    any non-terminal state -> cancelled
"""
from __future__ import annotations

import sqlite3
from typing import Any

from ._common import (
    Principal,
    ForbiddenError,
    InvalidTransitionError,
    MissionError,
    NotFoundError,
    VersionConflictError,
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

MISSION_JSON_FIELDS = (
    "scope_json",
    "subquestions_json",
    "deliverables_json",
    "budget_json",
    "stop_conditions_json",
    "open_questions_json",
    "plan_json",
)

# draft -> planned -> awaiting_approval -> running -> evidence -> report -> done
# `cancelled` reachable from every non-terminal state.
TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"planned", "cancelled"}),
    "planned": frozenset({"awaiting_approval", "cancelled"}),
    "awaiting_approval": frozenset({"running", "cancelled"}),
    "running": frozenset({"evidence", "cancelled"}),
    "evidence": frozenset({"report", "cancelled"}),
    "report": frozenset({"done", "cancelled"}),
    "done": frozenset(),
    "cancelled": frozenset(),
}

TERMINAL_STATES = frozenset({"done", "cancelled"})

# Fields a caller may patch via update(). Everything else is service-managed.
PATCHABLE_FIELDS = frozenset(
    {
        "title",
        "goal",
        "project_id",
        "workspace_id",
        "scope",
        "evidence_standard",
        "subquestions",
        "deliverables",
        "budget",
        "stop_conditions",
        "open_questions",
    }
)

_FIELD_COLUMNS = {
    "scope": "scope_json",
    "subquestions": "subquestions_json",
    "deliverables": "deliverables_json",
    "budget": "budget_json",
    "stop_conditions": "stop_conditions_json",
    "open_questions": "open_questions_json",
}


class MissionService:
    """Mission CRUD/lifecycle over ``v4_missions``."""

    def __init__(self, db: sqlite3.Connection | str | "Path"):
        from pathlib import Path as _P

        self._owns_conn = isinstance(db, (str, _P))
        self.conn = connect(db)

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> "MissionService":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- visibility ---------------------------------------------------------

    @staticmethod
    def _visibility_clause(principal: Principal, params: list[Any]) -> str:
        """SQL fragment: missions the principal may see (owner, workspace, admin)."""
        clauses = ["tenant_id = ?", "deleted_at IS NULL"]
        params.append(principal.tenant_id)
        if principal.is_admin:
            # Tenant-wide read: own missions + any workspace-scoped mission.
            clauses.append("(owner_id = ? OR workspace_id IS NOT NULL OR ? = 1)")
            params.extend([principal.user_id, 1])
            return " AND ".join(clauses)
        inner = ["owner_id = ?"]
        params.append(principal.user_id)
        if principal.workspace_ids:
            marks = ",".join("?" for _ in principal.workspace_ids)
            inner.append(f"workspace_id IN ({marks})")
            params.extend(principal.workspace_ids)
        clauses.append("(" + " OR ".join(inner) + ")")
        return " AND ".join(clauses)

    def _fetch_visible(
        self, principal: Principal, mission_id: str, for_update: bool = False
    ) -> sqlite3.Row:
        params: list[Any] = []
        clause = self._visibility_clause(principal, params)
        sql = f"SELECT * FROM v4_missions WHERE id = ? AND {clause}"
        params = [mission_id] + params
        if for_update:
            sql += " FOR UPDATE"  # sqlite ignores; documents intent
        row = self.conn.execute(sql, params).fetchone()
        if row is None:
            raise NotFoundError(f"mission {mission_id!r} not found")
        return row

    def _can_mutate(self, principal: Principal, row: sqlite3.Row) -> bool:
        return principal.is_admin or row["owner_id"] == principal.user_id

    # -- serialization ------------------------------------------------------

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = row_to_dict(row, MISSION_JSON_FIELDS)
        return data

    # -- CRUD ----------------------------------------------------------------

    def create(
        self,
        principal: Principal | None = None,
        *,
        title: str,
        goal: str,
        tenant_id: str | None = None,
        owner_id: str | None = None,
        project_id: str | None = None,
        workspace_id: str | None = None,
        scope: dict[str, Any] | None = None,
        evidence_standard: str | None = None,
        subquestions: list[Any] | None = None,
        deliverables: list[Any] | None = None,
        budget: dict[str, Any] | None = None,
        stop_conditions: list[Any] | None = None,
        open_questions: list[Any] | None = None,
        status: str = "draft",
    ) -> dict[str, Any]:
        """Create a mission from the MISSION_TEMPLATE field set.

        Template fields map as: scope/evidence_standard/subquestions/
        deliverables/budget/stop_conditions (+ open_questions bonus).
        """
        if not title or not title.strip():
            raise MissionError("title is required")
        if not goal or not goal.strip():
            raise MissionError("goal is required")
        if status not in TRANSITIONS:
            raise MissionError(f"unknown status {status!r}")
        # Only draft (or planned-with-plan later) may be the entry state.
        if status != "draft":
            raise MissionError("new missions must start in 'draft'")

        if principal is None:
            # Compat path for probes/CLI: synthesize a minimal principal.
            principal = Principal(
                tenant_id=tenant_id or "default",
                user_id=owner_id or "anonymous",
                workspace_ids=(workspace_id,) if workspace_id else (),
            )
        elif not isinstance(principal, Principal):
            raise MissionError("principal must be a Principal or None")

        now = utcnow()
        mission_id = new_id("msn")
        self.conn.execute(
            """
            INSERT INTO v4_missions (
                id, tenant_id, workspace_id, project_id, owner_id,
                title, goal, status, version,
                scope_json, evidence_standard, subquestions_json,
                deliverables_json, budget_json, stop_conditions_json,
                open_questions_json,
                created_at, updated_at, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                mission_id,
                principal.tenant_id,
                workspace_id,
                project_id,
                principal.user_id,
                title.strip(),
                goal.strip(),
                status,
                1,
                dumps(scope),
                evidence_standard,
                dumps(subquestions or []),
                dumps(deliverables or []),
                dumps(budget),
                dumps(stop_conditions or []),
                dumps(open_questions or []),
                now,
                now,
            ),
        )
        self.conn.commit()
        emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type="mission.created",
            object_type="mission",
            object_id=mission_id,
            actor=principal.actor_json(),
            payload={"title": title.strip(), "status": status, "version": 1},
        )
        self.conn.commit()
        return self.get(principal, mission_id)

    def get(self, principal: Principal, mission_id: str) -> dict[str, Any]:
        row = self._fetch_visible(principal, mission_id)
        return self._to_dict(row)

    def list(
        self,
        principal: Principal,
        *,
        workspace_id: str | None = None,
        owner_id: str | None = None,
        project_id: str | None = None,
        status: str | None = None,
        cursor: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Keyset-paginated list, ordered by updated_at DESC, id DESC."""
        limit = max(1, min(int(limit or 25), 100))
        params: list[Any] = []
        clause = self._visibility_clause(principal, params)
        sql = f"SELECT * FROM v4_missions WHERE {clause}"

        if workspace_id is not None:
            sql += " AND workspace_id = ?"
            params.append(workspace_id)
        if owner_id is not None:
            sql += " AND owner_id = ?"
            params.append(owner_id)
        if project_id is not None:
            sql += " AND project_id = ?"
            params.append(project_id)
        if status is not None:
            sql += " AND status = ?"
            params.append(status)

        key = decode_cursor(cursor)
        if key is not None:
            updated_at, object_id = key
            sql += " AND (updated_at < ? OR (updated_at = ? AND id < ?))"
            params.extend([updated_at, updated_at, object_id])

        sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
        params.append(limit + 1)

        rows = self.conn.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = [self._to_dict(r) for r in rows]
        next_cursor = None
        if has_more and rows:
            last = rows[-1]
            next_cursor = encode_cursor(last["updated_at"], last["id"])
        return {"items": items, "next_cursor": next_cursor, "limit": limit}

    def update(
        self,
        principal: Principal,
        mission_id: str,
        *,
        expected_version: int,
        **fields: Any,
    ) -> dict[str, Any]:
        """Patch template fields; ``expected_version`` is the If-Match precondition."""
        row = self._fetch_visible(principal, mission_id)
        if not self._can_mutate(principal, row):
            raise ForbiddenError("only the owner or an admin may update")
        unknown = set(fields) - PATCHABLE_FIELDS
        if unknown:
            raise MissionError(f"fields not patchable: {sorted(unknown)}")
        if not fields:
            raise MissionError("no fields to update")

        sets: list[str] = []
        params: list[Any] = []
        for name, value in fields.items():
            if name in _FIELD_COLUMNS:
                sets.append(f"{_FIELD_COLUMNS[name]} = ?")
                params.append(dumps(value))
            else:
                sets.append(f"{name} = ?")
                params.append(value.strip() if isinstance(value, str) else value)
        sets.append("version = version + 1")
        sets.append("updated_at = ?")
        params.append(utcnow())
        params.extend([mission_id, expected_version])

        sql = (
            "UPDATE v4_missions SET "
            + ", ".join(sets)
            + " WHERE id = ? AND version = ? AND deleted_at IS NULL"
        )
        cur = self.conn.execute(sql, params)
        if cur.rowcount == 0:
            current = self.conn.execute(
                "SELECT version FROM v4_missions WHERE id = ?", (mission_id,)
            ).fetchone()
            if current is None:
                raise NotFoundError(f"mission {mission_id!r} not found")
            raise VersionConflictError(
                f"version conflict: expected {expected_version}, "
                f"current {current['version']}"
            )
        self.conn.commit()
        emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type="mission.updated",
            object_type="mission",
            object_id=mission_id,
            actor=principal.actor_json(),
            payload={"fields": sorted(fields), "version": expected_version + 1},
        )
        self.conn.commit()
        return self.get(principal, mission_id)

    # -- lifecycle ------------------------------------------------------------

    def transition(
        self,
        principal: Principal,
        mission_id: str,
        to_status: str,
        *,
        expected_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Move a mission along the lifecycle; bumps ``version`` by one."""
        row = self._fetch_visible(principal, mission_id)
        if not self._can_mutate(principal, row):
            raise ForbiddenError("only the owner or an admin may transition")
        from_status = row["status"]
        allowed = TRANSITIONS.get(from_status, frozenset())
        if to_status not in allowed:
            raise InvalidTransitionError(
                f"cannot transition mission {mission_id!r}: "
                f"{from_status} -> {to_status}"
            )

        version_clause = ""
        if expected_version is not None:
            version_clause = " AND version = ?"
        params = self._transition_params(to_status, utcnow(), expected_version, mission_id)

        cur = self.conn.execute(
            f"""
            UPDATE v4_missions
               SET status = ?, updated_at = ?, version = version + 1
             WHERE id = ? AND deleted_at IS NULL{version_clause}
            """,
            params,
        )
        if cur.rowcount == 0:
            raise VersionConflictError(
                f"version conflict transitioning mission {mission_id!r}"
            )
        new_version = row["version"] + 1
        self.conn.commit()

        emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type="mission.status.changed",
            object_type="mission",
            object_id=mission_id,
            actor=principal.actor_json(),
            payload={
                "from": from_status,
                "to": to_status,
                "version": new_version,
                "note": note,
            },
        )
        if to_status == "done":
            emit_event(
                self.conn,
                tenant_id=principal.tenant_id,
                event_type="mission.run.completed",
                object_type="mission",
                object_id=mission_id,
                actor=principal.actor_json(),
                payload={"version": new_version},
            )
        self.conn.commit()
        return self.get(principal, mission_id)

    @staticmethod
    def _transition_params(
        to_status: str,
        now: str,
        expected_version: int | None,
        mission_id: str,
    ) -> list[Any]:
        # SQL: SET status=?, updated_at=? ... WHERE id=? ... AND version=?
        params: list[Any] = [to_status, now, mission_id]
        if expected_version is not None:
            params.append(expected_version)
        return params

    def cancel(
        self,
        principal: Principal,
        mission_id: str,
        *,
        expected_version: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        return self.transition(
            principal, mission_id, "cancelled",
            expected_version=expected_version, note=note,
        )

    def delete(
        self,
        principal: Principal,
        mission_id: str,
        *,
        expected_version: int | None = None,
    ) -> None:
        """Soft delete (sets ``deleted_at``); bumps version."""
        row = self._fetch_visible(principal, mission_id)
        if not self._can_mutate(principal, row):
            raise ForbiddenError("only the owner or an admin may delete")
        sql = (
            "UPDATE v4_missions SET deleted_at = ?, updated_at = ?, "
            "version = version + 1 WHERE id = ? AND deleted_at IS NULL"
        )
        params: list[Any] = [utcnow(), utcnow(), mission_id]
        if expected_version is not None:
            sql += " AND version = ?"
            params.append(expected_version)
        cur = self.conn.execute(sql, params)
        if cur.rowcount == 0:
            raise VersionConflictError(
                f"version conflict deleting mission {mission_id!r}"
            )
        self.conn.commit()
        emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type="mission.deleted",
            object_type="mission",
            object_id=mission_id,
            actor=principal.actor_json(),
            payload={"version": row["version"] + 1},
        )
        self.conn.commit()

    # -- internals used by plan.py -------------------------------------------

    def _write_plan(
        self,
        principal: Principal,
        mission_id: str,
        *,
        plan: dict[str, Any],
        plan_hash: str,
        to_status: str,
    ) -> dict[str, Any]:
        """Persist a plan artifact and move the mission to ``to_status``.

        Single UPDATE: plan_json, plan_version+1, plan_hash, status, version+1.
        Caller (plan.py) is responsible for transition legality.
        """
        row = self._fetch_visible(principal, mission_id)
        if not self._can_mutate(principal, row):
            raise ForbiddenError("only the owner or an admin may plan")
        now = utcnow()
        self.conn.execute(
            """
            UPDATE v4_missions
               SET plan_json = ?, plan_version = plan_version + 1,
                   plan_hash = ?, status = ?, updated_at = ?,
                   version = version + 1
             WHERE id = ? AND deleted_at IS NULL
            """,
            (dumps(plan), plan_hash, to_status, now, mission_id),
        )
        self.conn.commit()
        emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type="mission.plan.ready",
            object_type="mission",
            object_id=mission_id,
            actor=principal.actor_json(),
            payload={
                "plan_version": row["plan_version"] + 1,
                "plan_hash": plan_hash,
                "status": to_status,
                "mission_version": row["version"] + 1,
            },
        )
        self.conn.commit()
        return self.get(principal, mission_id)

    def raw_row(self, principal: Principal, mission_id: str) -> sqlite3.Row:
        return self._fetch_visible(principal, mission_id)


__all__ = [
    "MissionService",
    "TRANSITIONS",
    "TERMINAL_STATES",
    "PATCHABLE_FIELDS",
    "MissionError",
    "NotFoundError",
    "ForbiddenError",
    "VersionConflictError",
    "InvalidTransitionError",
    "loads",
]
