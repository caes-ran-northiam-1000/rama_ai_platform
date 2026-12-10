"""Scheduled web monitoring + alert subscriptions for OWIS (OW-020).

A *monitor* binds a saved query (either a ``v4_saved_searches`` row or an
inline query) to a lightweight schedule and an alert rule. Each *tick*
executes one check through an injected ``search_fn`` callable, evaluates
the alert rule, dedups repeated alerts by fingerprint, emits a
notification through the Sydney notifications hook when available, and
records the run + alert rows for audit.

Job-system integration
----------------------
The tick is designed to run under the Sydney durable job runtime
(``sydney.jobs_runtime.SydneyJobRuntime`` / ``sydney_jobs.JobStore``)
following the ``sydney.connector_sync`` pattern, but this module does NOT
register itself — registration is owned by the composition layer. The
contract for later registration::

    from rama_server.v4.owis.monitoring import (
        JOB_KIND, make_tick_handler, enqueue_tick)

    # inside make_handlers(app_state) or equivalent:
    "v4.web_monitor_tick": make_tick_handler(owis_monitor_service)

    # scheduling a tick (e.g. from a scheduler loop or API endpoint):
    enqueue_tick(jobs_runtime, monitor_id)

``v4.web_monitor_tick`` payload: ``{"monitor_id": "<id>"}`` (optional
``"reason"`` string). The handler returns a summary mapping
``{monitor_id, status, alerted, alert_id?, freshness, ...}`` and is
cooperative-cancel safe via the optional ``ctx`` (``JobContext``).

Schedules (cron-lite)
---------------------
``schedule`` is a JSON object::

    {"kind": "interval", "seconds": 3600}        # >= 60s
    {"kind": "daily",    "time": "09:30"}        # UTC HH:MM
    {"kind": "cron",     "expr": "*/15 9-17 * * 1-5"}  # 5-field cron-lite

Cron-lite fields: minute hour day-of-month month day-of-week; supports
``*``, ``*/n``, ``a``, ``a-b``, ``a-b/n`` and comma lists. DOM/DOW follow
the standard OR semantics (match when either matches, like Vixie cron).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

log = logging.getLogger(__name__)

JOB_KIND = "v4.web_monitor_tick"
JOB_PAYLOAD_KEYS = ("monitor_id",)

MIN_INTERVAL_SECONDS = 60
MAX_INTERVAL_SECONDS = 30 * 86400
DEFAULT_RUN_LIMIT = 20
MAX_RUN_LIMIT = 200
MAX_ALERTS_PER_TICK = 1  # one notification per tick per monitor

_FRESHNESS_LIVE_SECONDS = 15 * 60        # < 15 min  -> "live"
_FRESHNESS_FRESH_SECONDS = 60 * 60       # < 1 h     -> "fresh"
_FRESHNESS_RECENT_SECONDS = 24 * 60 * 60  # < 24 h   -> "recent"
# older -> "stale"; missing timestamp -> "unknown"

_OWN_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_web_monitors (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    owner_id TEXT NOT NULL,
    name TEXT NOT NULL,
    query TEXT NOT NULL,
    provider TEXT,
    saved_search_id TEXT,
    schedule_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    alert_rule_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    last_run_at REAL,
    next_run_at REAL,
    last_alert_at REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_web_monitors_due
    ON v4_web_monitors(enabled, next_run_at);
CREATE INDEX IF NOT EXISTS idx_v4_web_monitors_scope
    ON v4_web_monitors(tenant_id, workspace_id, owner_id);

CREATE TABLE IF NOT EXISTS v4_web_monitor_runs (
    id TEXT PRIMARY KEY,
    monitor_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    status TEXT NOT NULL,
    result_count INTEGER,
    freshness TEXT,
    alerted INTEGER NOT NULL DEFAULT 0,
    detail_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    started_at REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_v4_web_monitor_runs_monitor
    ON v4_web_monitor_runs(monitor_id, started_at);

CREATE TABLE IF NOT EXISTS v4_web_monitor_alerts (
    id TEXT PRIMARY KEY,
    monitor_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    owner_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT,
    fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL,
    notified INTEGER NOT NULL DEFAULT 0,
    UNIQUE(monitor_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_v4_web_monitor_alerts_monitor
    ON v4_web_monitor_alerts(monitor_id, created_at);
CREATE INDEX IF NOT EXISTS idx_v4_web_monitor_alerts_owner
    ON v4_web_monitor_alerts(owner_id, created_at);
"""

# ---------------------------------------------------------------------------
# time helpers
# ---------------------------------------------------------------------------

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse_ts(value: Any) -> datetime | None:
    """Parse ISO-8601 or epoch-seconds/epoch-ms timestamps -> aware UTC."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # epoch seconds (or ms if huge)
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromtimestamp(float(text), tz=timezone.utc)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def freshness_label(age_seconds: float | None) -> str:
    """Map an age (seconds) to a freshness bucket label."""
    if age_seconds is None:
        return "unknown"
    try:
        age = float(age_seconds)
    except (TypeError, ValueError):
        return "unknown"
    if age < 0:
        age = 0.0
    if age < _FRESHNESS_LIVE_SECONDS:
        return "live"
    if age < _FRESHNESS_FRESH_SECONDS:
        return "fresh"
    if age < _FRESHNESS_RECENT_SECONDS:
        return "recent"
    return "stale"


def freshness_of(item: Mapping[str, Any], *,
                 now: datetime | None = None) -> str:
    """Freshness label for one result item.

    Reads ``published_at`` / ``fetched_at`` / ``retrieved_at`` /
    ``created_at`` (ISO or epoch) and falls back to ``"unknown"``.
    """
    now = now or utc_now()
    for key in ("fetched_at", "published_at", "retrieved_at", "created_at"):
        dt = _parse_ts(item.get(key))
        if dt is not None:
            return freshness_label((now - dt).total_seconds())
    return "unknown"


# ---------------------------------------------------------------------------
# schedule: interval / daily / cron-lite
# ---------------------------------------------------------------------------

_CRON_FIELD = re.compile(r"^(?:\*|\*/\d+|\d+(?:-\d+)?(?:/\d+)?)(?:,(?:\*|\*/\d+|"
                         r"\d+(?:-\d+)?(?:/\d+)?))*$")


def _cron_field_values(field: str, lo: int, hi: int) -> set[int] | None:
    """Expand one cron field to a set of allowed ints; None = invalid."""
    field = str(field or "").strip()
    if not field or not _CRON_FIELD.match(field):
        return None
    values: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if part == "*":
            values.update(range(lo, hi + 1))
            continue
        if part.startswith("*/"):
            try:
                step = int(part[2:])
            except ValueError:
                return None
            if step <= 0:
                return None
            values.update(range(lo, hi + 1, step))
            continue
        base, _, step_s = part.partition("/")
        try:
            step = int(step_s) if step_s else 1
        except ValueError:
            return None
        if step <= 0:
            return None
        if "-" in base:
            a_s, b_s = base.split("-", 1)
            try:
                a, b = int(a_s), int(b_s)
            except ValueError:
                return None
        else:
            try:
                a = b = int(base)
            except ValueError:
                return None
        if a < lo or b > hi or a > b:
            return None
        values.update(range(a, b + 1, step))
    return values or None


def _compile_cron(expr: str) -> tuple[set[int], set[int], set[int], set[int],
                                   set[int]] | None:
    """Parse a 5-field cron-lite expr -> (minute, hour, dom, month, dow)."""
    parts = str(expr or "").split()
    if len(parts) != 5:
        return None
    minute = _cron_field_values(parts[0], 0, 59)
    hour = _cron_field_values(parts[1], 0, 23)
    dom = _cron_field_values(parts[2], 1, 31)
    month = _cron_field_values(parts[3], 1, 12)
    dow = _cron_field_values(parts[4], 0, 7)
    if None in (minute, hour, dom, month, dow):
        return None
    # normalise sunday: both 0 and 7 allowed -> 0
    dow_set = {0 if d == 7 else d for d in dow}  # type: ignore[arg-type]
    return (minute, hour, dom, month, dow_set)  # type: ignore[return-value]


def _cron_matches(compiled: tuple, dt: datetime) -> bool:
    minute, hour, dom, month, dow = compiled
    if dt.minute not in minute or dt.hour not in hour:  # type: ignore[operator]
        return False
    if dt.month not in month:  # type: ignore[operator]
        return False
    # Vixie semantics: if both DOM and DOW are restricted, either may match;
    # if one is '*', the other must match.
    dom_restricted = dom != set(range(1, 32))
    dow_restricted = dow != set(range(0, 7))
    dom_ok = dt.day in dom  # type: ignore[operator]
    dow_ok = (dt.weekday() + 1) % 7 in dow  # Mon=0 -> cron Sun=0
    if dom_restricted and dow_restricted:
        return dom_ok or dow_ok
    if dom_restricted:
        return dom_ok
    if dow_restricted:
        return dow_ok
    return True


def validate_schedule(schedule: Mapping[str, Any]) -> dict[str, Any]:
    """Validate + normalise a schedule spec. Raises ValueError on bad input."""
    if not isinstance(schedule, Mapping):
        raise ValueError("schedule must be an object")
    kind = str(schedule.get("kind") or "").strip().lower()
    if kind == "interval":
        try:
            seconds = int(schedule.get("seconds"))
        except (TypeError, ValueError):
            raise ValueError("interval schedule requires integer 'seconds'")
        if not (MIN_INTERVAL_SECONDS <= seconds <= MAX_INTERVAL_SECONDS):
            raise ValueError(
                f"interval seconds must be {MIN_INTERVAL_SECONDS}.."
                f"{MAX_INTERVAL_SECONDS}")
        return {"kind": "interval", "seconds": seconds}
    if kind == "daily":
        m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*",
                         str(schedule.get("time") or ""))
        if not m:
            raise ValueError("daily schedule requires 'time' as HH:MM (UTC)")
        hh, mm = int(m.group(1)), int(m.group(2))
        if hh > 23 or mm > 59:
            raise ValueError("daily 'time' must be a valid HH:MM (UTC)")
        return {"kind": "daily", "time": f"{hh:02d}:{mm:02d}"}
    if kind == "cron":
        compiled = _compile_cron(str(schedule.get("expr") or ""))
        if compiled is None:
            raise ValueError(
                "cron schedule requires a valid 5-field 'expr' "
                "(minute hour dom month dow; */n, a-b, lists)")
        # store the canonical whitespace-collapsed expr
        return {"kind": "cron",
                "expr": " ".join(str(schedule["expr"]).split())}
    raise ValueError("schedule.kind must be one of: interval, daily, cron")


def _next_daily(schedule: Mapping[str, Any], after: datetime) -> datetime:
    hh, mm = (int(p) for p in str(schedule["time"]).split(":"))
    candidate = after.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if candidate <= after:
        candidate += timedelta(days=1)
    return candidate


def next_run_after(schedule: Mapping[str, Any],
                   after: datetime) -> datetime | None:
    """Next fire time strictly after ``after`` (UTC). None if unschedulable."""
    after = after.astimezone(timezone.utc)
    kind = schedule.get("kind")
    if kind == "interval":
        seconds = int(schedule.get("seconds") or MIN_INTERVAL_SECONDS)
        return after + timedelta(seconds=seconds)
    if kind == "daily":
        return _next_daily(schedule, after)
    if kind == "cron":
        compiled = _compile_cron(str(schedule.get("expr") or ""))
        if compiled is None:
            return None
        # scan minute-by-minute up to 366 days — cheap enough for cron-lite
        cursor = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = cursor + timedelta(days=366)
        while cursor <= limit:
            if _cron_matches(compiled, cursor):
                return cursor
            cursor += timedelta(minutes=1)
        return None
    return None


def is_due(schedule: Mapping[str, Any], now: datetime,
           next_run_at: float | None) -> bool:
    """True when the monitor should tick now.

    ``next_run_at`` (epoch seconds) is authoritative once set; monitors that
    have never run are due immediately.
    """
    if next_run_at is None:
        return True
    try:
        return float(next_run_at) <= now.timestamp()
    except (TypeError, ValueError):
        return True


# ---------------------------------------------------------------------------
# alert rules
# ---------------------------------------------------------------------------

ALERT_RULE_TYPES = ("new_results", "result_count_change", "error", "always")


def validate_alert_rule(rule: Mapping[str, Any] | None) -> dict[str, Any]:
    rule = dict(rule or {})
    rtype = str(rule.get("type") or "new_results").strip().lower()
    if rtype not in ALERT_RULE_TYPES:
        raise ValueError(
            f"alert_rule.type must be one of {ALERT_RULE_TYPES}")
    out: dict[str, Any] = {"type": rtype}
    if rule.get("min_results") is not None:
        try:
            out["min_results"] = max(0, int(rule["min_results"]))
        except (TypeError, ValueError):
            raise ValueError("alert_rule.min_results must be an integer")
    return out


def _check_fingerprint(check: Mapping[str, Any]) -> str:
    """Stable fingerprint of a check outcome for change detection."""
    items = check.get("items") or []
    item_keys = []
    for it in items[:50]:
        if isinstance(it, Mapping):
            item_keys.append(str(it.get("id") or it.get("url")
                                or it.get("canonical_url")
                                or it.get("title") or ""))
        else:
            item_keys.append(str(it))
    payload = {
        "status": str(check.get("status") or ""),
        "result_count": check.get("result_count"),
        "error": str(check.get("error") or ""),
        "item_keys": item_keys,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:32]


def evaluate_alert(rule: Mapping[str, Any], check: Mapping[str, Any],
                   prev_state: Mapping[str, Any]) -> tuple[bool, str]:
    """Decide whether a completed check should alert.

    Returns ``(should_alert, fingerprint)``. ``fingerprint`` identifies the
    alert-worthy state; repeats with the same fingerprint are deduped by
    the caller (alerts table UNIQUE + monitor state).
    """
    rtype = str(rule.get("type") or "new_results")
    status = str(check.get("status") or "")
    count = check.get("result_count")
    try:
        count_i = int(count) if count is not None else 0
    except (TypeError, ValueError):
        count_i = 0
    min_results = rule.get("min_results")

    if rtype == "always":
        return status in {"completed", "partial", "failed"}, _check_fingerprint(check)
    if rtype == "error":
        ok = status in {"failed", "error"} or bool(check.get("error"))
        return ok, _check_fingerprint(check)
    if rtype == "result_count_change":
        prev_count = prev_state.get("result_count")
        if prev_count is None:
            # first observation: alert only if there is something to report
            return count_i > 0, _check_fingerprint(check)
        return count_i != int(prev_count), _check_fingerprint(check)
    # "new_results" (default): fingerprint of the result set changed AND
    # there is at least min_results (default 1) result available.
    threshold = int(min_results) if min_results is not None else 1
    fp = _check_fingerprint(check)
    prev_fp = prev_state.get("check_fingerprint")
    if prev_fp is None:
        return count_i >= threshold, fp
    return (fp != prev_fp and count_i >= threshold), fp


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------

SearchFn = Callable[[Mapping[str, Any]], Mapping[str, Any]]
NotifierFn = Callable[..., Any]


class WebMonitorService:
    """CRUD + scheduler state + tick execution for web monitors.

    Parameters
    ----------
    db:
        Object with ``connect()`` -> context manager yielding a
        ``sqlite3.Connection`` (``PlatformDB`` contract). Own tables are
        created lazily with ``CREATE TABLE IF NOT EXISTS``.
    app_state:
        Optional FastAPI app state (or duck-typed equivalent). When given,
        alerts are emitted through
        ``rama_server.sydney.notifications.service.emit_notification`` if
        that module is importable and the feature flag allows it.
    notifier:
        Optional explicit ``notifier(user_id, kind, title, body, link)``
        callable; takes precedence over the Sydney hook.
    search_fn:
        Optional ``search_fn(monitor_dict) -> mapping`` used by ticks.
        The mapping should look like::

            {"status": "completed"|"partial"|"failed",
             "result_count": int, "items": [...], "error": str|None,
             "freshness": "live"|"fresh"|"recent"|"stale"|"unknown"}

        When ``None`` a tick records a ``skipped`` run (schedule still
        advances) so monitors are safe to register before a real provider
        is wired.
    event_sink:
        Optional ``event_sink(event_type, payload)`` for domain events
        (``web.monitor.created`` / ``web.monitor.changed`` /
        ``web.monitor.alerted`` per the OWIS event catalog). Best-effort.
    """

    def __init__(self, db: Any, *, app_state: Any = None,
                 notifier: NotifierFn | None = None,
                 search_fn: SearchFn | None = None,
                 event_sink: Callable[[str, Mapping[str, Any]], Any] | None = None,
                 ) -> None:
        self._db = db
        self._app_state = app_state
        self._notifier = notifier
        self._search_fn = search_fn
        self._event_sink = event_sink
        self._lock = threading.RLock()
        self._ensure_schema()

    # -- schema ---------------------------------------------------------------

    def _ensure_schema(self) -> None:
        with self._lock, self._db.connect() as c:
            c.executescript(_OWN_SCHEMA)

    # -- CRUD -----------------------------------------------------------------

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        def _json(key: str, default: Any) -> Any:
            try:
                return json.loads(row[key] or "")
            except (TypeError, ValueError):
                return default if default is not None else {}

        return {
            "id": row["id"],
            "tenant_id": row["tenant_id"],
            "workspace_id": row["workspace_id"],
            "owner_id": row["owner_id"],
            "name": row["name"],
            "query": row["query"],
            "provider": row["provider"],
            "saved_search_id": row["saved_search_id"],
            "schedule": _json("schedule_json", {}),
            "enabled": bool(row["enabled"]),
            "alert_rule": _json("alert_rule_json", {}),
            "state": _json("state_json", {}),
            "last_run_at": row["last_run_at"],
            "next_run_at": row["next_run_at"],
            "last_alert_at": row["last_alert_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_monitor(self, *, tenant_id: str, owner_id: str, name: str,
                       query: str, schedule: Mapping[str, Any],
                       workspace_id: str | None = None,
                       provider: str | None = None,
                       saved_search_id: str | None = None,
                       alert_rule: Mapping[str, Any] | None = None,
                       enabled: bool = True,
                       monitor_id: str | None = None) -> dict[str, Any]:
        tenant_id = str(tenant_id or "").strip()
        owner_id = str(owner_id or "").strip()
        name = str(name or "").strip()[:200]
        query = str(query or "").strip()[:2000]
        if not tenant_id or not owner_id:
            raise ValueError("tenant_id and owner_id are required")
        if not name:
            raise ValueError("name is required")
        if not query and not saved_search_id:
            raise ValueError("query or saved_search_id is required")
        sched = validate_schedule(schedule)
        rule = validate_alert_rule(alert_rule)
        now_dt = utc_now()
        now = _iso(now_dt)
        mid = monitor_id or f"wmon_{uuid.uuid4().hex[:16]}"
        next_at = next_run_after(sched, now_dt)
        with self._lock, self._db.connect() as c:
            c.execute(
                "INSERT INTO v4_web_monitors(id,tenant_id,workspace_id,"
                "owner_id,name,query,provider,saved_search_id,schedule_json,"
                "enabled,alert_rule_json,state_json,last_run_at,next_run_at,"
                "last_alert_at,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (mid, tenant_id, workspace_id, owner_id, name, query,
                 (str(provider)[:100] if provider else None),
                 saved_search_id, json.dumps(sched), int(bool(enabled)),
                 json.dumps(rule), "{}", None,
                 next_at.timestamp() if next_at else None, None, now, now))
        monitor = self.get_monitor(mid, owner_id=owner_id)
        self._emit_event("web.monitor.created", monitor)
        return monitor

    def get_monitor(self, monitor_id: str, *, owner_id: str | None = None,
                    workspace_id: str | None = None,
                    tenant_id: str | None = None) -> dict[str, Any]:
        with self._lock, self._db.connect() as c:
            row = c.execute(
                "SELECT * FROM v4_web_monitors WHERE id=?",
                (monitor_id,)).fetchone()
        if row is None:
            raise KeyError("monitor not found")
        if owner_id is not None and row["owner_id"] != owner_id:
            raise KeyError("monitor not found")
        if workspace_id is not None and row["workspace_id"] != workspace_id:
            raise KeyError("monitor not found")
        if tenant_id is not None and row["tenant_id"] != tenant_id:
            raise KeyError("monitor not found")
        return self._row_to_dict(row)

    def list_monitors(self, *, tenant_id: str | None = None,
                      owner_id: str | None = None,
                      workspace_id: str | None = None,
                      enabled_only: bool = False,
                      limit: int = DEFAULT_RUN_LIMIT,
                      offset: int = 0) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if tenant_id is not None:
            clauses.append("tenant_id=?")
            args.append(tenant_id)
        if owner_id is not None:
            clauses.append("owner_id=?")
            args.append(owner_id)
        if workspace_id is not None:
            clauses.append("workspace_id IS ?")
            args.append(workspace_id)
        if enabled_only:
            clauses.append("enabled=1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(int(limit or DEFAULT_RUN_LIMIT), MAX_RUN_LIMIT))
        offset = max(0, int(offset or 0))
        with self._lock, self._db.connect() as c:
            rows = c.execute(
                f"SELECT * FROM v4_web_monitors {where} "
                "ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (*args, limit, offset)).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def update_monitor(self, monitor_id: str, *, owner_id: str,
                       name: str | None = None, query: str | None = None,
                       provider: str | None = None,
                       schedule: Mapping[str, Any] | None = None,
                       alert_rule: Mapping[str, Any] | None = None,
                       enabled: bool | None = None,
                       workspace_id: str | None = None) -> dict[str, Any]:
        current = self.get_monitor(monitor_id, owner_id=owner_id)
        fields: dict[str, Any] = {"updated_at": _iso(utc_now())}
        if name is not None:
            n = str(name).strip()[:200]
            if not n:
                raise ValueError("name cannot be empty")
            fields["name"] = n
        if query is not None:
            q = str(query).strip()[:2000]
            if not q and not current.get("saved_search_id"):
                raise ValueError("query cannot be empty")
            fields["query"] = q
        if provider is not None:
            fields["provider"] = str(provider)[:100] or None
        if schedule is not None:
            sched = validate_schedule(schedule)
            fields["schedule_json"] = json.dumps(sched)
            # recompute next_run from now so edits take effect promptly
            nxt = next_run_after(sched, utc_now())
            fields["next_run_at"] = nxt.timestamp() if nxt else None
        if alert_rule is not None:
            fields["alert_rule_json"] = json.dumps(validate_alert_rule(alert_rule))
        if enabled is not None:
            fields["enabled"] = int(bool(enabled))
            if enabled:
                sched = current["schedule"]
                nxt = next_run_after(sched, utc_now())
                fields["next_run_at"] = nxt.timestamp() if nxt else None
        if workspace_id is not None:
            fields["workspace_id"] = workspace_id
        sets = ", ".join(f"{k}=?" for k in fields)
        with self._lock, self._db.connect() as c:
            cur = c.execute(
                f"UPDATE v4_web_monitors SET {sets} WHERE id=? AND owner_id=?",
                (*fields.values(), monitor_id, owner_id))
        if cur.rowcount != 1:
            raise KeyError("monitor not found")
        monitor = self.get_monitor(monitor_id, owner_id=owner_id)
        self._emit_event("web.monitor.changed", monitor)
        return monitor

    def delete_monitor(self, monitor_id: str, *, owner_id: str) -> bool:
        """Delete a monitor and its run/alert history. Owner-scoped."""
        with self._lock, self._db.connect() as c:
            cur = c.execute(
                "DELETE FROM v4_web_monitors WHERE id=? AND owner_id=?",
                (monitor_id, owner_id))
            c.execute("DELETE FROM v4_web_monitor_runs WHERE monitor_id=?",
                      (monitor_id,))
            c.execute("DELETE FROM v4_web_monitor_alerts WHERE monitor_id=?",
                      (monitor_id,))
        return cur.rowcount == 1

    # -- scheduling --------------------------------------------------------------

    def due_monitors(self, *, now: datetime | None = None,
                     limit: int = MAX_RUN_LIMIT) -> list[dict[str, Any]]:
        """Enabled monitors whose ``next_run_at`` is due (never-run = due)."""
        now = now or utc_now()
        limit = max(1, min(int(limit or MAX_RUN_LIMIT), MAX_RUN_LIMIT))
        with self._lock, self._db.connect() as c:
            rows = c.execute(
                "SELECT * FROM v4_web_monitors WHERE enabled=1 AND "
                "(next_run_at IS NULL OR next_run_at <= ?) "
                "ORDER BY next_run_at ASC LIMIT ?",
                (now.timestamp(), limit)).fetchall()
        return [self._row_to_dict(r) for r in rows]

    # -- tick execution -----------------------------------------------------------

    def run_monitor(self, monitor_id: str, *,
                    search_fn: SearchFn | None = None,
                    ctx: Any = None,
                    now: datetime | None = None) -> dict[str, Any]:
        """Execute one check for ``monitor_id`` (the ``v4.web_monitor_tick``
        payload contract is ``{"monitor_id": ...}``).

        Returns a summary mapping; raises ``KeyError`` for unknown monitors.
        Cooperative-cancel safe: ``ctx.raise_if_cancelled()`` /
        ``ctx.is_cancelled()`` are honoured when a ``JobContext``-like
        object is passed.
        """
        monitor = self.get_monitor(monitor_id)
        now = now or utc_now()
        started = now.timestamp()
        fn = search_fn or self._search_fn

        def _cancelled() -> bool:
            if ctx is None:
                return False
            # JobCancelled from raise_if_cancelled() propagates to caller
            if callable(getattr(ctx, "raise_if_cancelled", None)):
                ctx.raise_if_cancelled()
            is_cancelled = getattr(ctx, "is_cancelled", None)
            return bool(callable(is_cancelled) and is_cancelled())

        check: Mapping[str, Any]
        run_status = "completed"
        error: str | None = None
        if fn is None:
            check = {"status": "skipped",
                     "result_count": 0,
                     "items": [],
                     "error": "no search provider configured"}
            run_status = "skipped"
        else:
            try:
                if _cancelled():
                    run_status = "cancelled"
                    check = {"status": "cancelled", "result_count": 0,
                             "items": [], "error": "cancelled"}
                else:
                    raw = fn(dict(monitor))
                    check = dict(raw or {})
                    st = str(check.get("status") or "completed")
                    if st in {"failed", "error"}:
                        run_status = "failed"
                        error = str(check.get("error") or "check failed")[:2000]
            except Exception as exc:  # noqa: BLE001 - per-tick isolation
                # cooperative cancel must propagate, not become a failed run
                is_cancelled = getattr(ctx, "is_cancelled", None) \
                    if ctx is not None else None
                if callable(is_cancelled) and is_cancelled():
                    raise
                log.warning("web monitor %s check failed: %s",
                            monitor_id, exc, exc_info=True)
                check = {"status": "failed", "result_count": 0,
                         "items": [], "error": str(exc)[:500]}
                run_status = "failed"
                error = str(exc)[:2000]

        # freshness summary over returned items
        items = check.get("items") or []
        freshness_counts: dict[str, int] = {}
        worst = "unknown"
        order = {"live": 0, "fresh": 1, "recent": 2, "stale": 3, "unknown": 4}
        for it in items[:200]:
            if isinstance(it, Mapping):
                label = freshness_of(it, now=now)
            else:
                label = "unknown"
            freshness_counts[label] = freshness_counts.get(label, 0) + 1
            if order.get(label, 4) > order.get(worst, 4):
                worst = label
        check_freshness = str(check.get("freshness") or worst)

        # alert evaluation + dedup
        rule = monitor.get("alert_rule") or {}
        prev_state = dict(monitor.get("state") or {})
        prev_state_for_eval = {
            "result_count": prev_state.get("result_count"),
            "check_fingerprint": prev_state.get("check_fingerprint"),
        }
        should_alert, fingerprint = evaluate_alert(rule, check, prev_state_for_eval)
        # hard dedup: same fingerprint already alerted -> suppress
        already_alerted = fingerprint == prev_state.get("last_alert_fingerprint")
        alerted = False
        alert_row: dict[str, Any] | None = None
        notified = False

        if should_alert and not already_alerted and run_status != "cancelled":
            alert_row, inserted = self._record_alert(monitor, check, fingerprint,
                                                     now)
            if inserted:
                alerted = True
                notified = self._notify_alert(monitor, alert_row)
                if notified and alert_row is not None:
                    self._mark_alert_notified(alert_row["id"])
                    alert_row["notified"] = True
                self._emit_event("web.monitor.alerted",
                                 {**monitor, "alert": alert_row})

        # persist run + advance schedule/state
        if run_status == "cancelled":
            # keep the existing next_run_at — a cancelled tick must not
            # make the monitor immediately due again (hot loop)
            next_at = monitor.get("next_run_at")
        else:
            nxt = next_run_after(monitor["schedule"], now)
            next_at = nxt.timestamp() if nxt else None
        new_state = {
            "result_count": check.get("result_count"),
            "check_fingerprint": _check_fingerprint(check),
            "last_check_status": str(check.get("status") or ""),
            "last_check_at": _iso(now),
            "freshness": check_freshness,
            "last_alert_fingerprint": (
                fingerprint if alerted else prev_state.get("last_alert_fingerprint")),
        }
        with self._lock, self._db.connect() as c:
            c.execute(
                "INSERT INTO v4_web_monitor_runs(id,monitor_id,tenant_id,"
                "status,result_count,freshness,alerted,detail_json,error,"
                "started_at,finished_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (f"wrun_{uuid.uuid4().hex[:16]}", monitor_id,
                 monitor["tenant_id"], run_status,
                 _safe_int(check.get("result_count")), check_freshness,
                 int(alerted),
                 json.dumps({"check_status": str(check.get("status") or ""),
                             "freshness_counts": freshness_counts,
                             "alert_fingerprint": fingerprint},
                            ensure_ascii=False, default=str),
                 error, started, utc_now().timestamp()))
            c.execute(
                "UPDATE v4_web_monitors SET state_json=?, last_run_at=?, "
                "next_run_at=?, last_alert_at=?, updated_at=? WHERE id=?",
                (json.dumps(new_state), started, next_at,
                 utc_now().timestamp() if alerted else monitor.get("last_alert_at"),
                 _iso(utc_now()), monitor_id))

        summary = {
            "monitor_id": monitor_id,
            "status": run_status,
            "check_status": str(check.get("status") or ""),
            "result_count": check.get("result_count"),
            "freshness": check_freshness,
            "freshness_counts": freshness_counts,
            "alerted": alerted,
            "alert_id": alert_row["id"] if alert_row else None,
            "notified": notified,
            "deduped": should_alert and already_alerted,
            "next_run_at": next_at,
        }
        return summary

    def run_due(self, *, now: datetime | None = None,
                limit: int = MAX_RUN_LIMIT,
                search_fn: SearchFn | None = None,
                ctx: Any = None) -> dict[str, Any]:
        """Tick every due monitor (scheduler-loop entry point)."""
        now = now or utc_now()
        results = []
        for monitor in self.due_monitors(now=now, limit=limit):
            if ctx is not None:
                try:
                    if callable(getattr(ctx, "raise_if_cancelled", None)):
                        ctx.raise_if_cancelled()
                except Exception:
                    raise
            try:
                results.append(self.run_monitor(
                    monitor["id"], search_fn=search_fn, ctx=ctx, now=now))
            except Exception as exc:  # noqa: BLE001 - isolate per monitor
                log.warning("web monitor %s tick failed: %s",
                            monitor.get("id"), exc, exc_info=True)
                results.append({"monitor_id": monitor.get("id"),
                                "status": "error", "error": str(exc)[:500]})
        return {"ran": len(results), "results": results,
                "now": _iso(now)}

    # -- alerts -------------------------------------------------------------------

    def _alert_fingerprint(self, monitor: Mapping[str, Any],
                           check: Mapping[str, Any],
                           fingerprint: str) -> str:
        # include monitor+rule so rule edits re-alert; the check fingerprint
        # captures the result-set change itself
        rule = monitor.get("alert_rule") or {}
        return hashlib.sha256(
            f"{monitor['id']}|{rule.get('type')}|{fingerprint}".encode()
        ).hexdigest()[:32]

    def _record_alert(self, monitor: Mapping[str, Any],
                      check: Mapping[str, Any], fingerprint: str,
                      now: datetime) -> tuple[dict[str, Any] | None, bool]:
        """Insert alert row; returns (row, inserted). Dedup via UNIQUE."""
        alert_fp = self._alert_fingerprint(monitor, check, fingerprint)
        rtype = str((monitor.get("alert_rule") or {}).get("type")
                    or "new_results")
        count = check.get("result_count")
        title = f"Web monitor alert: {monitor.get('name') or monitor['id']}"
        body = (f"{rtype} alert — {count if count is not None else '?'} "
                f"result(s), status={check.get('status')}")
        aid = f"walert_{uuid.uuid4().hex[:16]}"
        with self._lock, self._db.connect() as c:
            try:
                c.execute(
                    "INSERT INTO v4_web_monitor_alerts(id,monitor_id,"
                    "tenant_id,workspace_id,owner_id,kind,title,body,"
                    "fingerprint,created_at,notified) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                    (aid, monitor["id"], monitor["tenant_id"],
                     monitor.get("workspace_id"), monitor["owner_id"],
                     rtype, title[:200], body[:2000], alert_fp, _iso(now)))
                inserted = True
            except sqlite3.IntegrityError:
                inserted = False
                row = c.execute(
                    "SELECT * FROM v4_web_monitor_alerts WHERE "
                    "monitor_id=? AND fingerprint=?",
                    (monitor["id"], alert_fp)).fetchone()
                return (self._alert_row_to_dict(row) if row else None), False
        return ({
            "id": aid, "monitor_id": monitor["id"],
            "tenant_id": monitor["tenant_id"],
            "workspace_id": monitor.get("workspace_id"),
            "owner_id": monitor["owner_id"], "kind": rtype,
            "title": title[:200], "body": body[:2000],
            "fingerprint": alert_fp, "created_at": _iso(now),
            "notified": False,
        }, inserted)

    @staticmethod
    def _alert_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {k: row[k] for k in row.keys()}

    def _mark_alert_notified(self, alert_id: str) -> None:
        with self._lock, self._db.connect() as c:
            c.execute("UPDATE v4_web_monitor_alerts SET notified=1 WHERE id=?",
                      (alert_id,))

    def list_alerts(self, *, owner_id: str | None = None,
                    monitor_id: str | None = None,
                    workspace_id: str | None = None,
                    limit: int = DEFAULT_RUN_LIMIT,
                    offset: int = 0) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if owner_id is not None:
            clauses.append("owner_id=?")
            args.append(owner_id)
        if monitor_id is not None:
            clauses.append("monitor_id=?")
            args.append(monitor_id)
        if workspace_id is not None:
            clauses.append("workspace_id IS ?")
            args.append(workspace_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(int(limit or DEFAULT_RUN_LIMIT), MAX_RUN_LIMIT))
        offset = max(0, int(offset or 0))
        with self._lock, self._db.connect() as c:
            rows = c.execute(
                f"SELECT * FROM v4_web_monitor_alerts {where} "
                "ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (*args, limit, offset)).fetchall()
        return [self._alert_row_to_dict(r) for r in rows]

    def list_runs(self, monitor_id: str, *, limit: int = DEFAULT_RUN_LIMIT,
                  offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit or DEFAULT_RUN_LIMIT), MAX_RUN_LIMIT))
        offset = max(0, int(offset or 0))
        with self._lock, self._db.connect() as c:
            rows = c.execute(
                "SELECT * FROM v4_web_monitor_runs WHERE monitor_id=? "
                "ORDER BY started_at DESC LIMIT ? OFFSET ?",
                (monitor_id, limit, offset)).fetchall()
        return [{k: r[k] for k in r.keys()} for r in rows]

    # -- notification + events --------------------------------------------------------

    def _notify_alert(self, monitor: Mapping[str, Any],
                      alert: Mapping[str, Any] | None) -> bool:
        """Best-effort notification delivery; never raises."""
        try:
            if self._notifier is not None:
                self._notifier(
                    str(monitor["owner_id"]),
                    f"web_monitor.{alert['kind'] if alert else 'alert'}",
                    str(alert["title"] if alert else "Web monitor alert"),
                    str(alert.get("body") or "" if alert else ""),
                    None)
                return True
            if self._app_state is not None:
                try:
                    from rama_server.sydney.notifications.service import (  # noqa: PLC0415
                        emit_notification)
                except Exception:  # noqa: BLE001
                    return False
                result = emit_notification(
                    self._app_state, str(monitor["owner_id"]),
                    f"web_monitor.{alert['kind'] if alert else 'alert'}",
                    str(alert["title"] if alert else "Web monitor alert"),
                    body=str(alert.get("body") or "" if alert else ""),
                    link=None)
                return result is not None
        except Exception:  # noqa: BLE001 - notification must not break ticks
            log.warning("web monitor notification failed", exc_info=True)
        return False

    def _emit_event(self, event_type: str,
                    payload: Mapping[str, Any]) -> None:
        """Best-effort domain event (web.monitor.*) via the v4 event sink."""
        try:
            if self._event_sink is not None:
                self._event_sink(event_type, dict(payload))
                return
            try:
                from rama_server.v4.events.emitter import emit_event  # noqa: PLC0415
            except Exception:  # noqa: BLE001 - emitter may not exist yet
                return
            emit_event({"type": event_type, "payload": dict(payload)})
        except Exception:  # noqa: BLE001
            log.debug("web monitor event emit failed", exc_info=True)


# ---------------------------------------------------------------------------
# job-kind contract helpers (registration is owned by the composition layer)
# ---------------------------------------------------------------------------

def make_tick_handler(service: WebMonitorService) -> Callable:
    """Build a ``v4.web_monitor_tick`` job handler for ``make_handlers``.

    Signature matches ``sydney.jobs_runtime`` handlers:
    ``handler(payload: Mapping, ctx: JobContext | None = None) -> Mapping``.
    Payload contract: ``{"monitor_id": "<id>"}`` (``reason`` optional).
    """

    def web_monitor_tick(payload: Mapping[str, Any],
                         ctx: Any = None) -> Mapping[str, Any]:
        monitor_id = str((payload or {}).get("monitor_id") or "").strip()
        if not monitor_id:
            raise ValueError(
                f"{JOB_KIND} payload requires 'monitor_id'")
        summary = service.run_monitor(monitor_id, ctx=ctx)
        return {"kind": JOB_KIND, **summary}

    return web_monitor_tick


def enqueue_tick(jobs: Any, monitor_id: str, *,
                 reason: str | None = None,
                 idempotency_window: int | None = None,
                 **enqueue_kwargs: Any) -> dict[str, Any]:
    """Enqueue a ``v4.web_monitor_tick`` job on a SydneyJobRuntime.

    ``jobs`` is anything with ``enqueue(kind, payload, idempotency_key=...,
    max_attempts=...)`` (i.e. ``SydneyJobRuntime``). Idempotency keys are
    windowed by minute so scheduler loops cannot pile up duplicate ticks
    for the same monitor.
    """
    payload: dict[str, Any] = {"monitor_id": str(monitor_id)}
    if reason:
        payload["reason"] = str(reason)[:200]
    idem = f"{JOB_KIND}:{monitor_id}"
    if idempotency_window:
        window = int(utc_now().timestamp()) // max(1, int(idempotency_window))
        idem = f"{idem}:{window}"
    return jobs.enqueue(JOB_KIND, payload,
                        idempotency_key=idem, **enqueue_kwargs)


def _safe_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
