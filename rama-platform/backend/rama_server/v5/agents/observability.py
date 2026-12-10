"""V5 agent observability — read-only health, assignment and graph views.

WP-14 (MT4): three read-only projections over stores that already exist —
no new database, no writes, every source degrades to an empty/``reachable:
false`` section when its file, table or ``app.state`` wiring is absent:

- ``GET /api/v5/agents/health`` — every agent known to a reachable
  ``AgentSupervisor`` (``app.state.v5_agent_supervisor`` or any duck-typed
  supervisor on ``app.state``, same discovery as ``v5.trust``) with its
  stored health state, heartbeat age, per-state task counts and
  quarantine/cancel flags. The view is strictly read-only: it never calls
  ``sweep()`` — stored health is reported verbatim alongside
  ``heartbeat_age_s`` so staleness is visible without a GET mutating
  state.
- ``GET /api/v5/agents/{id}/tasks`` — the agent's assignment history:
  current ``TaskAssignment`` rows (task/run ids, run state, timestamps)
  plus lifecycle transitions recovered from ``v4_domain_events`` rows that
  reference the agent or its tasks.
- ``GET /api/v5/missions/{id}/graph`` — the delegation tree for one
  mission: mission → tasks → runs → agents → handoffs. Missions resolve
  from ``v4_missions`` (``v4.sqlite3``) or ``v5_research_missions``
  (``v5_research.sqlite3``); tasks/runs/agents come from the supervisor
  store and ``v4_agent_runs``; handoffs come from ``v4_domain_events``
  rows whose kind mentions ``handoff``. Correlation is by explicit ids
  (``task_id``/``run_id``/``agent_id`` in event payloads,
  ``mission_id``-prefixed task ids, the research mission's ``run_id`` and
  steps) — never fuzzy matching.

Scoping (``owner-or-admin``, same convention as ``v5.trust``): non-admin
principals only see missions they own (``owner_id`` match); agent
operational state is shared infrastructure (not user data) visible to
every authenticated caller.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

from ...data_paths import store_files, store_path
from collections.abc import Iterator

from .events import normalize_agent_event
from .. import trust as _trust

log = logging.getLogger("rama.v5.agents.observability")

SCHEMA_VERSION = "v5.agents.observability/1"

_EVENT_LIMIT = 200          # domain events scanned per correlation query
_HISTORY_LIMIT = 50         # transition rows returned per agent
_NODE_LIMIT = 500           # safety cap on graph nodes

_V4_DB = "v4.sqlite3"
_RESEARCH_DB = "v5_research.sqlite3"

_EVENT_COLS = (
    "event_id", "tenant_id", "event_type", "occurred_at", "actor_json",
    "object_type", "object_id", "correlation_id", "payload_json",
    "causation_id", "idempotency_key", "workspace_id", "scope_json",
)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.now(UTC)


def _utcnow_iso() -> str:
    return _utcnow().isoformat(timespec="seconds")


def _parse_dt(value: Any) -> datetime | None:
    """ISO-8601 (or epoch seconds) → aware UTC datetime, else ``None``."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _loads(raw: Any, default: Any = None) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _field(rec: Any, name: str, default: Any = None) -> Any:
    """Read ``name`` off an ``AgentRecord``-like object or a plain dict."""
    if isinstance(rec, dict):
        return rec.get(name, default)
    return getattr(rec, name, default)


def _enum_value(value: Any) -> Any:
    return getattr(value, "value", value)


def _assignment_dict(task: Any) -> dict[str, Any]:
    if hasattr(task, "to_dict"):
        return task.to_dict()
    if isinstance(task, dict):
        return dict(task)
    return {"task_id": str(_field(task, "task_id"))}


def _record_tasks(record: Any) -> dict[str, dict[str, Any]]:
    """``{task_id: assignment_dict}`` for one supervisor record."""
    tasks = _field(record, "tasks", {}) or {}
    if not isinstance(tasks, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, task in tasks.items():
        d = _assignment_dict(task)
        tid = str(d.get("task_id") or key)
        d["task_id"] = tid
        out[tid] = d
    return out


def _agent_id_of(record: Any) -> str | None:
    value = _field(record, "agent_id")
    return str(value) if value is not None else None


# ---------------------------------------------------------------------------
# supervisor discovery (same duck-typing rule as v5.trust)
# ---------------------------------------------------------------------------

def _supervisors(request: Any) -> Iterator[Any]:
    """Yield state objects that look like an ``AgentSupervisor``."""
    yield from _trust._supervisor_candidates(request)


def _supervisor_records(request: Any) -> Iterator[tuple[Any, list[Any]]]:
    """Yield ``(supervisor, [records])`` for every reachable supervisor."""
    for sup in _supervisors(request):
        try:
            records = list(sup.list_agents())
        except Exception:  # noqa: BLE001 - a broken supervisor ≠ 500
            log.debug("observability: list_agents failed", exc_info=True)
            continue
        yield sup, records


# ---------------------------------------------------------------------------
# event-store access — v4_domain_events across candidate DBs (read-only)
# ---------------------------------------------------------------------------

@contextmanager
def _ro_connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Read-only sqlite connection; never creates the file."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _event_connections(request: Any) -> Iterator[tuple[str, Any]]:
    """Yield ``(label, connect_ctx)`` for every DB that may host
    ``v4_domain_events`` rows relevant to agent/mission observability.

    Candidates: ``v4.sqlite3`` (v4 missions + agent runs emit here),
    ``platform.sqlite3`` via ``app.state.platform.connect()`` and each
    existing ``<data_root>/v5_*.sqlite3``. Non-existent paths/tables are
    skipped by the caller.
    """
    state = request.app.state
    settings = getattr(state, "settings", None)
    data_root = getattr(settings, "data_root", None)
    if data_root:
        root = Path(data_root)
        v4_path = store_path(root, "v4", _V4_DB)
        if v4_path.is_file():
            yield v4_path.name, _ro_connect(v4_path)
    platform = getattr(state, "platform", None)
    if platform is not None and hasattr(platform, "connect"):
        yield "platform", platform.connect()
    if data_root:
        root = Path(data_root)
        try:
            paths = store_files(root, "v5", "v5_*.sqlite3")
        except OSError:
            paths = []
        for path in paths:
            if path.is_file():
                yield path.name, _ro_connect(path)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (name,)).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


def _query_events(
    conn: sqlite3.Connection,
    *,
    object_ids: tuple[str, ...] = (),
    correlation_id: str | None = None,
    limit: int = _EVENT_LIMIT,
) -> list[dict[str, Any]]:
    """Fetch ``v4_domain_events`` rows matching object/correlation ids."""
    if not _table_exists(conn, "v4_domain_events"):
        return []
    try:
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(v4_domain_events)")}
    except sqlite3.Error:
        return []
    if "event_id" not in cols or "event_type" not in cols:
        return []
    select_cols = [c for c in _EVENT_COLS if c in cols]
    clauses: list[str] = []
    args: list[Any] = []
    if object_ids:
        marks = ",".join("?" for _ in object_ids)
        if "object_id" in cols:
            clauses.append(f"object_id IN ({marks})")  # noqa: S608
            args.extend(object_ids)
    if correlation_id and "correlation_id" in cols:
        clauses.append("correlation_id = ?")
        args.append(correlation_id)
    if not clauses:
        return []
    sql = ("SELECT " + ",".join(select_cols) +  # noqa: S608 - fixed fragments
           " FROM v4_domain_events WHERE " + " OR ".join(clauses) +
           " ORDER BY occurred_at DESC LIMIT ?")
    args.append(max(1, min(int(limit), 1000)))
    try:
        rows = conn.execute(sql, args).fetchall()
    except sqlite3.Error:
        return []
    return [dict(r) for r in rows]


def _event_connections_rows(
    request: Any,
    *,
    object_ids: tuple[str, ...] = (),
    correlation_id: str | None = None,
    limit: int = _EVENT_LIMIT,
) -> list[dict[str, Any]]:
    """Decoded, deduplicated event rows across all candidate stores."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _label, ctx in _event_connections(request):
        try:
            with ctx as conn:
                rows = _query_events(conn, object_ids=object_ids,
                                     correlation_id=correlation_id,
                                     limit=limit)
        except Exception:  # noqa: BLE001 - one bad store must not 500
            log.debug("observability: event query failed for %s",
                      _label, exc_info=True)
            continue
        for row in rows:
            eid = row.get("event_id")
            if eid and eid in seen:
                continue
            if eid:
                seen.add(str(eid))
            out.append(_decode_event(row))
    return out


def _decode_event(row: dict[str, Any]) -> dict[str, Any]:
    actor = _loads(row.get("actor_json"), {}) or {}
    return {
        "event_id": row.get("event_id"),
        "kind": row.get("event_type"),
        "at": _parse_dt(row.get("occurred_at")) or _utcnow(),
        "object_type": row.get("object_type"),
        "object_id": row.get("object_id"),
        "correlation_id": row.get("correlation_id"),
        "actor_id": (actor.get("user_id") or actor.get("actor_id")
                     if isinstance(actor, dict) else None),
        "payload": _loads(row.get("payload_json"), {}) or {},
    }


def _project(ev: dict[str, Any]) -> Any:
    """Best-effort ``AgentEventProjection``; ``None`` on any mismatch."""
    try:
        return normalize_agent_event(ev)
    except Exception:  # noqa: BLE001 - projection is best-effort enrichment
        return None


# ---------------------------------------------------------------------------
# GET /api/v5/agents/health
# ---------------------------------------------------------------------------

def _agent_health_row(record: Any, now: datetime) -> dict[str, Any]:
    tasks = _record_tasks(record)
    by_state: dict[str, int] = {}
    active = 0
    for t in tasks.values():
        state = str(t.get("state") or "unknown")
        by_state[state] = by_state.get(state, 0) + 1
        if state in ("assigned", "running", "handoff"):
            active += 1
    hb = _parse_dt(_field(record, "last_heartbeat_at"))
    ref = hb or _parse_dt(_field(record, "registered_at"))
    age = (now - ref).total_seconds() if ref is not None else None
    health = _enum_value(_field(record, "health"))
    return {
        "agent_id": _agent_id_of(record),
        "profile_key": _field(record, "profile_key"),
        "health": str(health) if health is not None else None,
        "registered_at": _iso(_parse_dt(_field(record, "registered_at"))),
        "last_heartbeat_at": _iso(hb),
        "heartbeat_age_s": round(age, 3) if age is not None else None,
        "active_tasks": active,
        "tasks_by_state": by_state,
        "invalid_output_count": int(_field(record, "invalid_output_count", 0)
                                    or 0),
        "last_invalid_reason": _field(record, "last_invalid_reason") or "",
        "cancel_requested": bool(_field(record, "cancel_requested", False)),
        "cancel_reason": _field(record, "cancel_reason") or "",
        "metadata": dict(_field(record, "metadata", {}) or {}),
    }


def collect_agent_health(request: Any) -> dict[str, Any]:
    """Health rollup over every reachable ``AgentSupervisor``."""
    now = _utcnow()
    agents: list[dict[str, Any]] = []
    reachable = False
    for _sup, records in _supervisor_records(request):
        reachable = True
        for rec in records:
            row = _agent_health_row(rec, now)
            if row["agent_id"]:
                agents.append(row)
    agents.sort(key=lambda a: str(a["agent_id"]))
    by_health: dict[str, int] = {}
    for a in agents:
        key = str(a["health"] or "unknown")
        by_health[key] = by_health.get(key, 0) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _utcnow_iso(),
        "supervisor": {"reachable": reachable, "agent_count": len(agents)},
        "agents": agents,
        "counts_by_health": by_health,
    }


# ---------------------------------------------------------------------------
# GET /api/v5/agents/{id}/tasks
# ---------------------------------------------------------------------------

def _find_agent_record(
    request: Any, agent_id: str
) -> tuple[bool, dict[str, Any] | None]:
    """``(reachable, record_or_None)`` — first supervisor holding the agent."""
    reachable = False
    for _sup, records in _supervisor_records(request):
        reachable = True
        for rec in records:
            if _agent_id_of(rec) == agent_id:
                return True, rec
    return reachable, None


def agent_task_history(request: Any, agent_id: str) -> dict[str, Any] | None:
    """Assignment history for one agent; ``None`` → router 404.

    Returns a ``reachable: false`` payload (not ``None``) when no
    supervisor is wired — the surface exists but has no data source.
    ``None`` is reserved for "supervisor reachable, agent unknown".
    """
    reachable, record = _find_agent_record(request, agent_id)
    if record is None:
        if reachable:
            return None
        return {
            "schema_version": SCHEMA_VERSION,
            "generated_at": _utcnow_iso(),
            "agent_id": agent_id,
            "reachable": False,
            "assignments": [],
            "history": [],
        }

    assignments = sorted(
        _record_tasks(record).values(),
        key=lambda t: str(t.get("assigned_at") or ""),
    )
    task_ids = {str(t.get("task_id")) for t in assignments if t.get("task_id")}

    # Lifecycle transitions from domain events referencing this agent or
    # any of its tasks (object_id match — the supervisor event sink and
    # v5 emitters key agent/task events by those ids).
    history: list[dict[str, Any]] = []
    object_ids = tuple(sorted({agent_id, *task_ids}))
    events = _event_connections_rows(request, object_ids=object_ids,
                                     limit=_EVENT_LIMIT)
    for ev in events:
        proj = _project(ev)
        related = (
            ev.get("object_id") in object_ids
            or (proj is not None and (
                proj.agent_id == agent_id
                or (proj.task_id and proj.task_id in task_ids)))
        )
        if not related:
            continue
        history.append({
            "event_id": ev.get("event_id"),
            "kind": ev.get("kind"),
            "at": _iso(ev.get("at")),
            "object_type": ev.get("object_type"),
            "object_id": ev.get("object_id"),
            "task_id": getattr(proj, "task_id", None) if proj else None,
            "run_id": getattr(proj, "run_id", None) if proj else None,
            "actor_id": ev.get("actor_id"),
        })
    history.sort(key=lambda h: str(h.get("at") or ""), reverse=True)
    history = history[:_HISTORY_LIMIT]

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _utcnow_iso(),
        "agent_id": agent_id,
        "reachable": True,
        "profile_key": _field(record, "profile_key"),
        "health": str(_enum_value(_field(record, "health")) or ""),
        "assignments": assignments,
        "history": history,
    }


# ---------------------------------------------------------------------------
# GET /api/v5/missions/{id}/graph
# ---------------------------------------------------------------------------

def _data_root(request: Any) -> Path | None:
    settings = getattr(request.app.state, "settings", None)
    root = getattr(settings, "data_root", None)
    return Path(root) if root else None


def _find_mission(request: Any, mission_id: str) -> dict[str, Any] | None:
    """Resolve ``mission_id`` against v4 + v5-research mission stores.

    First match wins (v4 checked first). Read-only; ``None`` when the id
    is unknown to both stores.
    """
    root = _data_root(request)
    if root is None:
        return None

    v4_path = root / _V4_DB
    if v4_path.is_file():
        try:
            with _ro_connect(v4_path) as conn:
                if _table_exists(conn, "v4_missions"):
                    row = conn.execute(
                        "SELECT id, tenant_id, workspace_id, project_id,"
                        " owner_id, title, goal, status, version,"
                        " created_at, updated_at FROM v4_missions"
                        " WHERE id = ? AND deleted_at IS NULL",
                        (mission_id,)).fetchone()
                    if row is not None:
                        d = dict(row)
                        d["source"] = "v4_mission"
                        return d
        except sqlite3.Error:
            pass

    research_path = root / _RESEARCH_DB
    if research_path.is_file():
        try:
            with _ro_connect(research_path) as conn:
                if _table_exists(conn, "v5_research_missions"):
                    row = conn.execute(
                        "SELECT id, tenant_id, workspace_id, owner_id,"
                        " project_id, title, question, status, run_id,"
                        " current_step, created_at, updated_at"
                        " FROM v5_research_missions WHERE id = ?",
                        (mission_id,)).fetchone()
                    if row is not None:
                        d = dict(row)
                        d["source"] = "v5_research_mission"
                        return d
        except sqlite3.Error:
            pass
    return None


def _mission_visible(mission: dict[str, Any], principal: Any) -> bool:
    """Owner-or-admin visibility (``v5.trust`` convention)."""
    if bool(getattr(principal, "is_admin", False)):
        return True
    owner = mission.get("owner_id")
    uid = getattr(principal, "user_id", None)
    return owner is not None and uid is not None and str(owner) == str(uid)


def _research_steps(root: Path | None, mission_id: str) -> list[dict[str, Any]]:
    """``v5_research_steps`` rows → task-shaped dicts (best-effort)."""
    if root is None:
        return []
    path = root / _RESEARCH_DB
    if not path.is_file():
        return []
    try:
        with _ro_connect(path) as conn:
            if not _table_exists(conn, "v5_research_steps"):
                return []
            rows = conn.execute(
                "SELECT mission_id, step, status, started_at,"
                " finished_at, elapsed_ms, error"
                " FROM v5_research_steps WHERE mission_id = ?"
                " ORDER BY rowid", (mission_id,)).fetchall()
    except sqlite3.Error:
        return []
    return [dict(r) for r in rows]


def _agent_runs(root: Path | None, run_ids: set[str]) -> list[dict[str, Any]]:
    """``v4_agent_runs`` rows for the given run ids (best-effort)."""
    if root is None or not run_ids:
        return []
    path = root / _V4_DB
    if not path.is_file():
        return []
    ids = tuple(sorted(run_ids))[:500]
    marks = ",".join("?" for _ in ids)
    try:
        with _ro_connect(path) as conn:
            if not _table_exists(conn, "v4_agent_runs"):
                return []
            rows = conn.execute(
                "SELECT run_id, agent_id, agent_version, tenant_id,"  # noqa: S608
                " principal_id, trigger, status, started_at, finished_at,"
                " duration_ms, error FROM v4_agent_runs"
                f" WHERE run_id IN ({marks})",
                ids).fetchall()
    except sqlite3.Error:
        return []
    return [dict(r) for r in rows]


def _refs_mission(value: Any, mission_id: str) -> bool:
    """True when ``value`` explicitly references ``mission_id``.

    Exact match or a ``mission_id:``/``mission_id/`` namespaced id — the
    convention delegated task/run ids use to stay correlatable.
    """
    if not isinstance(value, str) or not value:
        return False
    return (value == mission_id
            or value.startswith(f"{mission_id}:")
            or value.startswith(f"{mission_id}/"))


class _Graph:
    """Dedup'd node/edge accumulator for the mission delegation tree."""

    _KIND_ORDER = {"mission": 0, "task": 1, "run": 2, "agent": 3,
                   "handoff": 4}

    def __init__(self) -> None:
        self.nodes: dict[tuple[str, str], dict[str, Any]] = {}
        self.edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    @staticmethod
    def _nid(kind: str, ref: str) -> str:
        return f"{kind}:{ref}"

    def node(self, kind: str, ref: str, **attrs: Any) -> str:
        key = (kind, ref)
        nid = self._nid(kind, ref)
        existing = self.nodes.get(key)
        if existing is None:
            if len(self.nodes) >= _NODE_LIMIT:
                return nid
            existing = {"id": nid, "kind": kind, "ref": ref}
            self.nodes[key] = existing
        for k, v in attrs.items():
            if v is not None and existing.get(k) is None:
                existing[k] = v
        return nid

    def edge(self, src: str, dst: str, kind: str, **attrs: Any) -> None:
        key = (src, dst, kind)
        if key in self.edges:
            return
        e = {"from": src, "to": dst, "kind": kind}
        e.update({k: v for k, v in attrs.items() if v is not None})
        self.edges[key] = e

    def dump(self) -> dict[str, Any]:
        nodes = sorted(
            self.nodes.values(),
            key=lambda n: (self._KIND_ORDER.get(n["kind"], 9),
                           str(n.get("ref"))))
        edges = sorted(
            self.edges.values(),
            key=lambda e: (str(e["from"]), str(e["to"]), str(e["kind"])))
        return {"nodes": nodes, "edges": edges}


def mission_graph(
    request: Any, mission_id: str, principal: Any
) -> dict[str, Any] | None:
    """Delegation tree for ``mission_id``; ``None`` → router 404.

    ``None`` covers both "unknown mission" and "known but not visible to
    the caller" — invisible missions are indistinguishable from missing
    ones (no existence leak).
    """
    mission = _find_mission(request, mission_id)
    if mission is None or not _mission_visible(mission, principal):
        return None

    root = _data_root(request)
    is_admin = bool(getattr(principal, "is_admin", False))
    scope = "admin" if is_admin else "owner"
    g = _Graph()

    m_node = g.node(
        "mission", mission_id,
        source=mission.get("source"),
        title=mission.get("title"),
        status=mission.get("status"),
        owner_id=mission.get("owner_id"),
        question=mission.get("question"),
        goal=mission.get("goal"),
        run_id=mission.get("run_id"),
    )

    # -- correlation ids harvested from mission-scoped domain events ------
    events = _event_connections_rows(
        request, object_ids=(mission_id,), correlation_id=mission_id,
        limit=_EVENT_LIMIT)
    task_ids: set[str] = set()
    run_ids: set[str] = set()
    agent_ids: set[str] = set()
    handoffs: list[dict[str, Any]] = []

    if mission.get("run_id"):
        run_ids.add(str(mission["run_id"]))

    # research-mission steps are the mission's task list
    steps = _research_steps(root, mission_id)
    for step in steps:
        sid = str(step.get("step") or "")
        if sid:
            task_ids.add(sid)
            t_node = g.node("task", sid, source="research_step",
                            status=step.get("status"))
            g.edge(m_node, t_node, "contains")

    for ev in events:
        proj = _project(ev)
        payload = ev.get("payload") or {}
        for value in (getattr(proj, "task_id", None),
                      payload.get("task_id"), payload.get("taskId")):
            if isinstance(value, str) and value:
                task_ids.add(value)
        for value in (getattr(proj, "run_id", None),
                      payload.get("run_id"), payload.get("runId")):
            if isinstance(value, str) and value:
                run_ids.add(value)
        for value in (getattr(proj, "agent_id", None),
                      payload.get("agent_id"), payload.get("agentId"),
                      payload.get("from_agent_id"),
                      payload.get("to_agent_id")):
            if isinstance(value, str) and value:
                agent_ids.add(value)
        kind = str(ev.get("kind") or "")
        if "handoff" in kind.lower():
            handoffs.append(ev)

    # -- supervisor assignments -------------------------------------------
    supervisor_reachable = False
    for _sup, records in _supervisor_records(request):
        supervisor_reachable = True
        for rec in records:
            aid = _agent_id_of(rec)
            if not aid:
                continue
            record_matched = False
            for tid, assignment in _record_tasks(rec).items():
                rid = assignment.get("run_id")
                matched = (
                    tid in task_ids
                    or (isinstance(rid, str) and rid in run_ids)
                    or _refs_mission(tid, mission_id)
                    or (isinstance(rid, str) and _refs_mission(rid, mission_id))
                )
                if not matched:
                    continue
                record_matched = True
                if isinstance(rid, str) and rid:
                    run_ids.add(rid)
                if tid not in task_ids:
                    task_ids.add(tid)
                t_node = g.node("task", tid,
                                state=assignment.get("state"),
                                assigned_at=assignment.get("assigned_at"),
                                updated_at=assignment.get("updated_at"))
                g.edge(m_node, t_node, "contains")
                if isinstance(rid, str) and rid:
                    r_node = g.node("run", rid)
                    g.edge(t_node, r_node, "has_run")
                    a_node = g.node("agent", aid,
                                    profile_key=_field(rec, "profile_key"),
                                    health=str(_enum_value(
                                        _field(rec, "health")) or ""))
                    g.edge(r_node, a_node, "executed_by")
                else:
                    a_node = g.node("agent", aid,
                                    profile_key=_field(rec, "profile_key"),
                                    health=str(_enum_value(
                                        _field(rec, "health")) or ""))
                    g.edge(t_node, a_node, "assigned_to")
            if record_matched:
                agent_ids.add(aid)

    # -- v4 agent runs enrichment ------------------------------------------
    agent_runs = _agent_runs(root, run_ids)
    for run in agent_runs:
        rid = str(run.get("run_id") or "")
        if not rid:
            continue
        raid = run.get("agent_id")
        r_node = g.node(
            "run", rid,
            agent_id=raid,
            status=run.get("status"),
            trigger=run.get("trigger"),
            started_at=run.get("started_at"),
            finished_at=run.get("finished_at"),
            duration_ms=run.get("duration_ms"),
            error=run.get("error"),
        )
        if raid:
            agent_ids.add(str(raid))
            a_node = g.node("agent", str(raid))
            g.edge(r_node, a_node, "executed_by")

    # ensure event-derived agent ids appear as nodes
    for aid in sorted(agent_ids):
        g.node("agent", aid)

    # -- handoffs ------------------------------------------------------------
    for ev in handoffs:
        proj = _project(ev)
        payload = ev.get("payload") or {}
        hid = (payload.get("handoff_id") or payload.get("handoffId")
               or ev.get("event_id") or "unknown")
        h_node = g.node(
            "handoff", str(hid),
            status=payload.get("status"),
            summary=payload.get("summary"),
            at=_iso(ev.get("at")),
            event_id=ev.get("event_id"),
        )
        from_agent = (payload.get("from_agent_id")
                      or getattr(proj, "agent_id", None))
        to_agent = payload.get("to_agent_id")
        tid = (payload.get("task_id") or getattr(proj, "task_id", None))
        if isinstance(from_agent, str) and from_agent:
            g.node("agent", from_agent)
            g.edge(g._nid("agent", from_agent), h_node, "submitted")
        if isinstance(to_agent, str) and to_agent:
            g.node("agent", to_agent)
            g.edge(h_node, g._nid("agent", to_agent), "delivered")
        if isinstance(tid, str) and tid:
            if tid not in task_ids:
                task_ids.add(tid)
            t_node = g.node("task", tid)
            g.edge(m_node, t_node, "contains")
            g.edge(t_node, h_node, "reports")

    graph = g.dump()

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _utcnow_iso(),
        "mission_id": mission_id,
        "scope": scope,
        "mission": dict(mission),
        "sources": {
            "supervisor_reachable": supervisor_reachable,
            "domain_events": len(events),
            "agent_runs": len(agent_runs),
            "research_steps": len(steps),
        },
        "graph": graph,
    }
