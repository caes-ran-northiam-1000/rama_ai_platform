"""Decision records — Rama v4.

Per master-v4 spec section 17 and
``09_WORK_AND_COLLABORATION/PROJECTS_TEAMS_DECISIONS.md``: a decision
preserves what was considered, the evidence available, assumptions made,
who approved, why the choice was made and what happened later — with review
dates and reversal conditions. Decisions are first-class objects, scoped
the same way as memory (personal/project/org binding via ``workspace_id`` /
``org_id`` / ``owner_id``).

Statuses follow the spec workflow:
``draft → investigating → review → approved|rejected → implemented →
completed``, plus ``superseded`` and ``reversed`` terminal-ish states.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from ... import dbutil
from .service import (
    MemoryAccessError,
    MemoryNotFoundError,
    WRITER_ROLES,
    _new_id,
    _utc_now,
)

DECISION_STATUSES = frozenset({
    "draft", "investigating", "review", "approved", "rejected",
    "implemented", "completed", "superseded", "reversed",
})

# Legal forward transitions (superseded/reversed reachable from most states).
_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"investigating", "review", "approved", "rejected",
                        "superseded", "reversed"}),
    "investigating": frozenset({"review", "approved", "rejected",
                                "superseded", "reversed"}),
    "review": frozenset({"approved", "rejected", "investigating",
                         "superseded", "reversed"}),
    "approved": frozenset({"implemented", "superseded", "reversed"}),
    "rejected": frozenset({"draft", "superseded"}),
    "implemented": frozenset({"completed", "superseded", "reversed"}),
    "completed": frozenset({"superseded", "reversed"}),
    "superseded": frozenset(),
    "reversed": frozenset({"draft"}),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    decision_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    question TEXT NOT NULL DEFAULT '',
    context TEXT NOT NULL DEFAULT '',
    options TEXT NOT NULL DEFAULT '[]',
    evidence TEXT NOT NULL DEFAULT '[]',
    tradeoffs TEXT NOT NULL DEFAULT '',
    recommendation TEXT NOT NULL DEFAULT '',
    decision_text TEXT NOT NULL DEFAULT '',
    rationale TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL,
    approvers TEXT NOT NULL DEFAULT '[]',
    scope TEXT NOT NULL DEFAULT 'project',
    workspace_id TEXT,
    org_id TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    decided_at TEXT,
    revisit_date TEXT,
    risks TEXT NOT NULL DEFAULT '',
    reversal_conditions TEXT NOT NULL DEFAULT '',
    follow_ups TEXT NOT NULL DEFAULT '[]',
    outcome TEXT NOT NULL DEFAULT '',
    related_mission_id TEXT,
    related_document_ids TEXT NOT NULL DEFAULT '[]',
    supersedes_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_scope ON decisions(scope, workspace_id, org_id);
CREATE INDEX IF NOT EXISTS idx_decisions_owner ON decisions(owner_id);
CREATE INDEX IF NOT EXISTS idx_decisions_status ON decisions(status);
CREATE INDEX IF NOT EXISTS idx_decisions_revisit ON decisions(revisit_date);

CREATE TABLE IF NOT EXISTS decision_events (
    event_id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decision_events ON decision_events(decision_id);
"""


def _loads_list(raw: Any) -> list[Any]:
    try:
        val = json.loads(raw or "[]")
        return val if isinstance(val, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


class DecisionStore:
    """SQLite-backed decision records sharing the memory service's DB file."""

    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self.connect() as conn:
            conn.executescript(_SCHEMA)
            dbutil.stamp_schema_version(conn, "v4.memory.decisions", 1)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = dbutil.connect(self.path, timeout=10, wal=True,
                              row_factory=sqlite3.Row)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------- row codec
    @staticmethod
    def _row_to_decision(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for key in ("options", "evidence", "approvers", "follow_ups",
                    "related_document_ids"):
            d[key] = _loads_list(d.get(key))
        return d

    # --------------------------------------------------------- authorization
    @staticmethod
    def _can_read(d: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        uid = (actor or {}).get("user_id")
        if not uid:
            return False
        scope = d.get("scope", "project")
        if scope == "personal":
            return d["owner_id"] == uid
        if scope == "project":
            return d["owner_id"] == uid or (
                d.get("workspace_id") is not None
                and d.get("workspace_id") == actor.get("project_id"))
        if scope == "org":
            return d.get("org_id") is not None and d.get("org_id") == actor.get("org_id")
        return False

    @staticmethod
    def _can_write(d: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        uid = (actor or {}).get("user_id")
        if not uid:
            return False
        if d["owner_id"] == uid:
            return True
        role = (actor or {}).get("role") or "viewer"
        if role not in WRITER_ROLES:
            return False
        scope = d.get("scope", "project")
        if scope == "project":
            return d.get("workspace_id") == actor.get("project_id")
        if scope == "org":
            return d.get("org_id") == actor.get("org_id")
        return False

    def _get(self, conn: sqlite3.Connection, decision_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM decisions WHERE decision_id=?", (decision_id,)
        ).fetchone()
        if row is None:
            raise MemoryNotFoundError(f"Decision {decision_id} was not found.")
        return row

    def _event(self, conn: sqlite3.Connection, decision_id: str,
               actor: Mapping[str, Any], event: str,
               detail: Mapping[str, Any] | None = None) -> None:
        conn.execute(
            "INSERT INTO decision_events (event_id, decision_id, actor_id, event,"
            " detail, created_at) VALUES (?,?,?,?,?,?)",
            (_new_id(), decision_id, (actor or {}).get("user_id", "system"),
             event, json.dumps(detail or {}, ensure_ascii=False), _utc_now()),
        )

    # ------------------------------------------------------------------ CRUD
    def create(self, actor: Mapping[str, Any], title: str, *,
               question: str = "", context: str = "",
               options: list[Any] | None = None,
               evidence: list[Any] | None = None,
               tradeoffs: str = "", recommendation: str = "",
               rationale: str = "", scope: str = "project",
               workspace_id: str | None = None,
               org_id: str | None = None,
               risks: str = "", reversal_conditions: str = "",
               follow_ups: list[Any] | None = None,
               related_mission_id: str | None = None,
               related_document_ids: list[str] | None = None,
               revisit_date: str | None = None,
               decision_id: str | None = None) -> dict[str, Any]:
        uid = (actor or {}).get("user_id")
        if not uid:
            raise ValueError("actor.user_id is required.")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Decision title is required.")
        if scope == "project":
            workspace_id = workspace_id or actor.get("project_id")
        elif scope == "org":
            org_id = org_id or actor.get("org_id")
        now = _utc_now()
        did = decision_id or _new_id()
        with self._lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO decisions (decision_id, title, question, context,"
                " options, evidence, tradeoffs, recommendation, decision_text,"
                " rationale, owner_id, approvers, scope, workspace_id, org_id,"
                " status, decided_at, revisit_date, risks, reversal_conditions,"
                " follow_ups, outcome, related_mission_id, related_document_ids,"
                " supersedes_id, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (did, title.strip()[:300], question, context,
                 json.dumps(options or [], ensure_ascii=False),
                 json.dumps(evidence or [], ensure_ascii=False),
                 tradeoffs, recommendation, "", rationale, uid, "[]",
                 scope, workspace_id, org_id, "draft", None, revisit_date,
                 risks, reversal_conditions,
                 json.dumps(follow_ups or [], ensure_ascii=False),
                 "", related_mission_id,
                 json.dumps(related_document_ids or [], ensure_ascii=False),
                 None, now, now),
            )
            self._event(conn, did, actor, "created",
                        {"scope": scope, "title": title.strip()[:120]})
        return self.get(actor, did)

    def get(self, actor: Mapping[str, Any], decision_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = self._get(conn, decision_id)
            d = self._row_to_decision(row)
        if not self._can_read(d, actor):
            raise MemoryNotFoundError(f"Decision {decision_id} was not found.")
        with self.connect() as conn:
            d["events"] = [dict(r) for r in conn.execute(
                "SELECT * FROM decision_events WHERE decision_id=?"
                " ORDER BY created_at", (decision_id,))]
        return d

    def list(self, actor: Mapping[str, Any], *, scope: str | None = None,
             status: str | None = None, limit: int = 200,
             offset: int = 0) -> list[dict[str, Any]]:
        uid = (actor or {}).get("user_id")
        if not uid:
            raise ValueError("actor.user_id is required.")
        clauses = ["(owner_id=? OR (scope='project' AND workspace_id=?)"
                   " OR (scope='org' AND org_id=?))"]
        params: list[Any] = [uid, actor.get("project_id"), actor.get("org_id")]
        if scope:
            clauses.append("scope=?")
            params.append(scope)
        if status:
            if status not in DECISION_STATUSES:
                raise ValueError(f"status must be one of {sorted(DECISION_STATUSES)}")
            clauses.append("status=?")
            params.append(status)
        sql = ("SELECT * FROM decisions WHERE " + " AND ".join(clauses)
               + " ORDER BY updated_at DESC LIMIT ? OFFSET ?")
        params += [max(1, min(limit, 1000)), max(0, offset)]
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_decision(r) for r in rows
                if self._can_read(self._row_to_decision(r), actor)]

    def update(self, actor: Mapping[str, Any], decision_id: str, *,
               title: str | None = None, question: str | None = None,
               context: str | None = None, options: list[Any] | None = None,
               evidence: list[Any] | None = None, tradeoffs: str | None = None,
               recommendation: str | None = None, rationale: str | None = None,
               risks: str | None = None, reversal_conditions: str | None = None,
               follow_ups: list[Any] | None = None,
               related_mission_id: str | None = None,
               related_document_ids: list[str] | None = None,
               revisit_date: str | None = None) -> dict[str, Any]:
        """Edit decision content fields (not status — use transition())."""
        with self._lock, self.connect() as conn:
            row = self._get(conn, decision_id)
            d = self._row_to_decision(row)
            if not self._can_write(d, actor):
                raise MemoryAccessError("Actor may not edit this decision.")
            fields = {
                "title": title, "question": question, "context": context,
                "tradeoffs": tradeoffs, "recommendation": recommendation,
                "rationale": rationale, "risks": risks,
                "reversal_conditions": reversal_conditions,
                "revisit_date": revisit_date,
                "related_mission_id": related_mission_id,
            }
            sets, params = [], []
            for col, val in fields.items():
                if val is not None:
                    sets.append(f"{col}=?")
                    params.append(val.strip()[:300] if isinstance(val, str) else val)
            if options is not None:
                sets.append("options=?")
                params.append(json.dumps(options, ensure_ascii=False))
            if evidence is not None:
                sets.append("evidence=?")
                params.append(json.dumps(evidence, ensure_ascii=False))
            if follow_ups is not None:
                sets.append("follow_ups=?")
                params.append(json.dumps(follow_ups, ensure_ascii=False))
            if related_document_ids is not None:
                sets.append("related_document_ids=?")
                params.append(json.dumps(related_document_ids, ensure_ascii=False))
            if not sets:
                return d
            sets.append("updated_at=?")
            params += [_utc_now(), decision_id]
            conn.execute(
                f"UPDATE decisions SET {', '.join(sets)} WHERE decision_id=?",
                params)
            self._event(conn, decision_id, actor, "updated",
                        {"fields": [s.split("=")[0] for s in sets]})
        return self.get(actor, decision_id)

    # -------------------------------------------------------------- workflow
    def transition(self, actor: Mapping[str, Any], decision_id: str,
                   new_status: str, *, decision_text: str | None = None,
                   rationale: str | None = None, approvers: list[str] | None = None,
                   outcome: str | None = None) -> dict[str, Any]:
        """Move a decision through the spec status workflow.

        Records ``decided_at`` on approval, appends approvers, and logs an
        audit event for every transition.
        """
        if new_status not in DECISION_STATUSES:
            raise ValueError(f"status must be one of {sorted(DECISION_STATUSES)}")
        with self._lock, self.connect() as conn:
            row = self._get(conn, decision_id)
            d = self._row_to_decision(row)
            if not self._can_write(d, actor):
                raise MemoryAccessError("Actor may not transition this decision.")
            cur = d["status"]
            if new_status not in _TRANSITIONS.get(cur, frozenset()):
                raise ValueError(
                    f"Illegal decision transition {cur} -> {new_status}.")
            now = _utc_now()
            sets = ["status=?", "updated_at=?"]
            params: list[Any] = [new_status, now]
            if decision_text is not None:
                sets.append("decision_text=?"); params.append(decision_text)
            if rationale is not None:
                sets.append("rationale=?"); params.append(rationale)
            if outcome is not None:
                sets.append("outcome=?"); params.append(outcome)
            if approvers is not None:
                merged = sorted(set(d["approvers"]) | set(approvers))
                sets.append("approvers=?")
                params.append(json.dumps(merged, ensure_ascii=False))
            if new_status == "approved" and not d.get("decided_at"):
                sets.append("decided_at=?"); params.append(now)
            params.append(decision_id)
            conn.execute(
                f"UPDATE decisions SET {', '.join(sets)} WHERE decision_id=?",
                params)
            self._event(conn, decision_id, actor, "status",
                        {"from": cur, "to": new_status})
        return self.get(actor, decision_id)

    def record_outcome(self, actor: Mapping[str, Any], decision_id: str, *,
                       outcome: str) -> dict[str, Any]:
        """Record what happened after the decision (spec step 11)."""
        with self._lock, self.connect() as conn:
            row = self._get(conn, decision_id)
            d = self._row_to_decision(row)
            if not self._can_write(d, actor):
                raise MemoryAccessError("Actor may not update this decision.")
            conn.execute(
                "UPDATE decisions SET outcome=?, updated_at=? WHERE decision_id=?",
                (outcome, _utc_now(), decision_id))
            self._event(conn, decision_id, actor, "outcome",
                        {"outcome": outcome[:500]})
        return self.get(actor, decision_id)

    def supersede(self, actor: Mapping[str, Any], decision_id: str,
                  by_decision_id: str) -> dict[str, Any]:
        """Mark ``decision_id`` superseded by a newer decision."""
        with self._lock, self.connect() as conn:
            row = self._get(conn, decision_id)
            d = self._row_to_decision(row)
            if not self._can_write(d, actor):
                raise MemoryAccessError("Actor may not supersede this decision.")
            conn.execute(
                "UPDATE decisions SET status='superseded', supersedes_id=?,"
                " updated_at=? WHERE decision_id=?",
                (by_decision_id, _utc_now(), decision_id))
            self._event(conn, decision_id, actor, "superseded_by",
                        {"by": by_decision_id})
        return self.get(actor, decision_id)

    def due_for_review(self, actor: Mapping[str, Any], *,
                       on_or_before: str | None = None) -> list[dict[str, Any]]:
        """Decisions whose ``revisit_date`` is due (review-date support)."""
        cutoff = on_or_before or _utc_now()
        uid = (actor or {}).get("user_id")
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM decisions WHERE revisit_date IS NOT NULL"
                " AND revisit_date <= ? AND status NOT IN ('superseded','reversed')",
                (cutoff,)).fetchall()
        return [self._row_to_decision(r) for r in rows
                if self._can_read(self._row_to_decision(r), actor)]

    def export(self, actor: Mapping[str, Any], *,
               scope: str | None = None) -> dict[str, Any]:
        items = self.list(actor, scope=scope, limit=10000)
        for d in items:
            with self.connect() as conn:
                d["events"] = [dict(r) for r in conn.execute(
                    "SELECT * FROM decision_events WHERE decision_id=?"
                    " ORDER BY created_at", (d["decision_id"],))]
        return {"exported_at": _utc_now(), "actor": actor.get("user_id"),
                "format": "json", "count": len(items), "decisions": items}
