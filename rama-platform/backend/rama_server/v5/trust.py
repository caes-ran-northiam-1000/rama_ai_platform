"""V5 trust/governance snapshot — read-only aggregation (Part-7).

``GET /api/v5/trust/summary`` assembles ONE governance view over stores that
already exist — no new database, no writes, every source degrades to an
empty/zero section when its file or table is absent:

- **claims** — ``v5_claims`` rows in ``<data_root>/v5_evidence.sqlite3``,
  counted by lifecycle ``status`` (``asserted → supported|contested|
  refuted|withdrawn``). Opened ``mode=ro`` — this surface never creates the
  file.
- **context items** — ``context_items`` in ``<data_root>/v5_context.sqlite3``,
  counted by ``epistemic`` label (§3.3 origin/standing vocabulary).
- **approvals** — ``v4_approvals`` rows, counted by ``status`` with a
  dedicated ``pending`` figure. Canonical store is ``v4.sqlite3``
  (``v4.http.v4_db_path``); ``v5_*.sqlite3`` files that also carry the table
  (``v5_research.sqlite3`` files mission approvals there) are included.
- **agents** — quarantined-agent count from an ``AgentSupervisor`` reachable
  on ``app.state`` (duck-typed ``list_agents``). Nothing wires a supervisor
  today → ``reachable: false``; when one appears the count lights up with no
  code change here.
- **security denials** — recent ``decision == "deny"`` events from a tool
  ``AuditSink`` reachable on ``app.state`` (``*.audit_sink.events`` or a bare
  ``.events`` buffer of ``ToolAuditEvent``-shaped rows). Absent →
  ``available: false``.
- **flags** — effective ``v5.*`` flag states from ``v5.flags`` (the typed
  registry — kill switches and dependency resolution already applied).

Scoping (``admin-or-owner``): admins see global aggregates; non-admin
principals see only rows they own — claims/context by ``owner_id``,
approvals by ``requested_by``/``approver_id``, audit denials by
``principal_id``. Agent quarantine is operational (not user data) so the
counts are shown to every authenticated caller. Tenant is not filtered —
the platform is effectively single-tenant (``v4.tenant_id`` defaults to
``"default"``), matching ``v5.activity``.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from ..data_paths import store_files, store_path

from .context.model import EpistemicStatus
from .evidence.claims import CLAIM_STATUSES
from .flags import v5_flags

SCHEMA_VERSION = "v5.trust/1"

_DENIAL_LIMIT = 20          # recent-denial rows returned (newest first)
_AGENT_ID_LIMIT = 50         # quarantined agent ids returned
_APPROVALS_DB = "v4.sqlite3"  # canonical v4 missions/approvals store


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@contextmanager
def _ro_connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Read-only sqlite connection; never creates the file."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (name,)).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


def _group_counts(conn: sqlite3.Connection, table: str, column: str,
                  where: str = "", params: tuple = ()) -> dict[str, int]:
    """``SELECT <column>, COUNT(*) … GROUP BY <column>`` → {value: n}."""
    sql = (f"SELECT {column} AS k, COUNT(*) AS n FROM {table} "  # noqa: S608
           f"{where} GROUP BY {column}")
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return {}
    return {str(r["k"]): int(r["n"]) for r in rows if r["k"] is not None}


# ---------------------------------------------------------------------------
# claims — v5_claims in v5_evidence.sqlite3
# ---------------------------------------------------------------------------

def _claims_summary(data_root: Any, owner_id: str | None) -> dict[str, Any]:
    path = store_path(data_root, "v5", "v5_evidence.sqlite3")
    if not path.is_file():
        return {"total": 0, "by_status": _zeroed(CLAIM_STATUSES),
                "by_domain": {}}
    out: dict[str, Any] = {"total": 0, "by_status": _zeroed(CLAIM_STATUSES),
                           "by_domain": {}}
    try:
        with _ro_connect(path) as conn:
            if not _table_exists(conn, "v5_claims"):
                return out
            where, params = ("WHERE owner_id = ?", (owner_id,)) \
                if owner_id else ("", ())
            by_status = _group_counts(conn, "v5_claims", "status",
                                      where, params)
            for k, v in by_status.items():
                out["by_status"][k] = out["by_status"].get(k, 0) + v
                out["total"] += v
            by_domain = _group_counts(conn, "v5_claims", "domain",
                                      where, params)
            out["by_domain"] = by_domain
    except Exception:  # noqa: BLE001 - one bad store must not 500 the summary
        return {"total": 0, "by_status": _zeroed(CLAIM_STATUSES),
                "by_domain": {}}
    return out


# ---------------------------------------------------------------------------
# context items — context_items in v5_context.sqlite3
# ---------------------------------------------------------------------------

def _context_summary(data_root: Any, owner_id: str | None) -> dict[str, Any]:
    path = store_path(data_root, "v5", "v5_context.sqlite3")
    labels = _zeroed(e.value for e in EpistemicStatus)
    if not path.is_file():
        return {"total": 0, "by_epistemic": labels}
    out: dict[str, Any] = {"total": 0, "by_epistemic": labels}
    try:
        with _ro_connect(path) as conn:
            if not _table_exists(conn, "context_items"):
                return out
            where, params = ("WHERE owner_id = ?", (owner_id,)) \
                if owner_id else ("", ())
            by_label = _group_counts(conn, "context_items", "epistemic",
                                     where, params)
            for k, v in by_label.items():
                out["by_epistemic"][k] = out["by_epistemic"].get(k, 0) + v
                out["total"] += v
    except Exception:  # noqa: BLE001
        return {"total": 0, "by_epistemic": labels}
    return out


# ---------------------------------------------------------------------------
# approvals — v4_approvals across v4.sqlite3 + v5_*.sqlite3 candidates
# ---------------------------------------------------------------------------

def _approval_dbs(data_root: Any) -> list[Path]:
    """Every existing DB that may host ``v4_approvals`` rows."""
    root = Path(data_root)
    paths = [store_path(root, "v4", _APPROVALS_DB)]
    try:
        paths.extend(store_files(root, "v5", "v5_*.sqlite3"))
    except OSError:
        pass
    return [p for p in paths if p.is_file()]


def _approvals_summary(data_root: Any, user_id: str | None) -> dict[str, Any]:
    """Approval counts by status; ``pending`` surfaced separately.

    Non-admin scope: approvals the caller requested or is named approver
    on. Admin (``user_id is None``) sees the whole tenant.
    """
    by_status: dict[str, int] = {}
    for path in _approval_dbs(data_root):
        try:
            with _ro_connect(path) as conn:
                if not _table_exists(conn, "v4_approvals"):
                    continue
                if user_id:
                    where = ("WHERE requested_by = ? OR approver_id = ?")
                    params = (user_id, user_id)
                else:
                    where, params = "", ()
                for k, v in _group_counts(conn, "v4_approvals", "status",
                                          where, params).items():
                    by_status[k] = by_status.get(k, 0) + v
        except Exception:  # noqa: BLE001
            continue
    return {"total": sum(by_status.values()),
            "pending": by_status.get("pending", 0),
            "by_status": by_status}


# ---------------------------------------------------------------------------
# agents — quarantined count from a reachable AgentSupervisor
# ---------------------------------------------------------------------------

def _health_value(record: Any) -> str | None:
    """Extract the health string from an ``AgentRecord`` or its dict form."""
    health = getattr(record, "health", None)
    if health is None and isinstance(record, dict):
        health = record.get("health")
    value = getattr(health, "value", health)
    return str(value) if value is not None else None


def _agent_id(record: Any) -> str | None:
    value = getattr(record, "agent_id", None)
    if value is None and isinstance(record, dict):
        value = record.get("agent_id")
    return str(value) if value is not None else None


def _state_values(request: Any) -> list[Any]:
    """All values on ``app.state``.

    Starlette ``State`` keeps attributes in ``._state`` (``vars()`` only
    exposes that one dict), so read the mapping directly and fall back to
    ``vars()`` for duck-typed states in tests.
    """
    state = request.app.state
    mapping = getattr(state, "_state", None)
    if isinstance(mapping, dict):
        return list(mapping.values())
    try:
        return list(vars(state).values())
    except TypeError:
        return []


def _supervisor_candidates(request: Any) -> Iterator[Any]:
    """Yield state objects that look like an ``AgentSupervisor``."""
    state = request.app.state
    explicit = getattr(state, "v5_agent_supervisor", None)
    if explicit is not None:
        yield explicit
    for obj in _state_values(request):
        if obj is explicit:
            continue
        # duck-type the supervisor specifically: list_agents() alone also
        # matches AgentCatalog; reinstate()/record_invalid_output() are
        # supervisor-only seams
        if callable(getattr(obj, "list_agents", None)) \
                and callable(getattr(obj, "reinstate", None)):
            yield obj


def _agents_summary(request: Any) -> dict[str, Any]:
    """Quarantined-agent rollup — ``reachable: false`` when no supervisor
    is wired into ``app.state`` (the current default)."""
    total: int | None = None
    quarantined: list[str] = []
    seen = False
    for sup in _supervisor_candidates(request):
        try:
            records = list(sup.list_agents())
        except Exception:  # noqa: BLE001 - a broken supervisor ≠ 500
            continue
        seen = True
        total = (total or 0) + len(records)
        for rec in records:
            if _health_value(rec) == "quarantined":
                agent_id = _agent_id(rec)
                if agent_id:
                    quarantined.append(agent_id)
    if not seen:
        return {"reachable": False, "total": None, "quarantined": None,
                "quarantined_agent_ids": []}
    return {"reachable": True, "total": total,
            "quarantined": len(quarantined),
            "quarantined_agent_ids": sorted(quarantined)[:_AGENT_ID_LIMIT]}


# ---------------------------------------------------------------------------
# security denials — tool audit sink events
# ---------------------------------------------------------------------------

def _audit_sinks(request: Any) -> Iterator[Any]:
    """Yield audit sinks reachable on ``app.state``.

    Recognized shapes: ``obj.audit_sink`` (``InMemoryToolGateway``) whose
    sink exposes ``.events``, or a bare object exposing ``.events`` of
    ``ToolAuditEvent``-shaped rows.
    """
    values = _state_values(request)
    for obj in values:
        sink = getattr(obj, "audit_sink", None)
        if sink is not None and hasattr(sink, "events") \
                and type(sink).__module__.startswith("rama_server.v5"):
            yield sink
        elif hasattr(obj, "events") and callable(getattr(obj, "emit", None)) \
                and type(obj).__module__.startswith("rama_server.v5"):
            yield obj


def _event_ts(event: Any) -> float:
    ts = getattr(event, "ts", None)
    if isinstance(event, dict):
        ts = event.get("ts")
    try:
        return float(ts)
    except (TypeError, ValueError):
        return 0.0


def _denials_summary(request: Any, user_id: str | None) -> dict[str, Any]:
    """Recent ``deny`` decisions from reachable tool audit sinks.

    ``available: false`` when no sink is wired. Non-admin callers only see
    denials against their own ``principal_id``.
    """
    denials: list[dict[str, Any]] = []
    available = False
    for sink in _audit_sinks(request):
        try:
            events = list(getattr(sink, "events", []) or [])
        except Exception:  # noqa: BLE001
            continue
        if not events:
            available = True
            continue
        available = True
        for ev in events:
            decision = getattr(ev, "decision", None)
            if decision is None and isinstance(ev, dict):
                decision = ev.get("decision")
            if decision != "deny":
                continue
            principal_id = getattr(ev, "principal_id", None)
            if principal_id is None and isinstance(ev, dict):
                principal_id = ev.get("principal_id")
            if user_id and principal_id != user_id:
                continue
            denials.append({
                "ts": _event_ts(ev),
                "tool_id": getattr(ev, "tool_id", None)
                           if not isinstance(ev, dict) else ev.get("tool_id"),
                "principal_id": principal_id,
                "reason": getattr(ev, "reason", None)
                          if not isinstance(ev, dict) else ev.get("reason"),
                "trace_id": getattr(ev, "trace_id", None)
                            if not isinstance(ev, dict) else ev.get("trace_id"),
            })
    denials.sort(key=lambda d: d["ts"], reverse=True)
    recent = denials[:_DENIAL_LIMIT]
    for d in recent:
        d["ts"] = datetime.fromtimestamp(
            d["ts"], tz=UTC).isoformat() if d["ts"] else None
    return {"available": available, "total": len(denials),
            "recent": recent}


# ---------------------------------------------------------------------------
# flags — effective v5.* states
# ---------------------------------------------------------------------------

def _flag_states(settings: Any) -> dict[str, bool]:
    try:
        effective = v5_flags(settings)
    except Exception:  # noqa: BLE001 - flag problems never 500 the summary
        return {}
    return {key: bool(spec.get("enabled"))
            for key, spec in effective.items()
            if key.startswith("v5.")}


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def _zeroed(values: Any) -> dict[str, int]:
    if isinstance(values, dict):
        return {k: int(v) for k, v in values.items()}
    return {str(v): 0 for v in values}


def collect_trust(request: Any, principal: Any) -> dict[str, Any]:
    """Assemble the scoped governance snapshot. Read-only; never raises for
    missing stores — degraded sources contribute zero/empty sections."""
    is_admin = bool(getattr(principal, "is_admin", False))
    owner_id = None if is_admin else str(getattr(principal, "user_id", ""))
    settings = request.app.state.settings
    data_root = getattr(settings, "data_root", None)

    if data_root:
        claims = _claims_summary(data_root, owner_id)
        context = _context_summary(data_root, owner_id)
        approvals = _approvals_summary(data_root, owner_id)
    else:
        claims = {"total": 0, "by_status": _zeroed(CLAIM_STATUSES),
                  "by_domain": {}}
        context = {"total": 0,
                   "by_epistemic": _zeroed(e.value for e in EpistemicStatus)}
        approvals = {"total": 0, "pending": 0, "by_status": {}}

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _utcnow_iso(),
        "scope": "admin" if is_admin else "owner",
        "claims": claims,
        "context_items": context,
        "approvals": approvals,
        "agents": _agents_summary(request),
        "security_denials": _denials_summary(request, owner_id),
        "flags": _flag_states(settings),
    }
