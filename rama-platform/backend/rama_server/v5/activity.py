"""V5 unified activity/trace aggregation — read-only.

Part-7 observability: ONE normalized feed merging three existing stores —
no new DB, no new writes:

- **domain events** — ``v4_domain_events`` rows whose ``event_type`` starts
  with ``v5.`` (research missions, future V5 emitters). Queried across every
  candidate store that can host the table: ``platform.sqlite3``
  (``app.state.platform``) and any ``<data_root>/v5_*.sqlite3`` file
  (``v5_research.sqlite3`` today). Missing tables/files are skipped, never
  created — this is a read surface.
- **job states** — ``app.state.sydney.jobs.store.list_details`` (the same
  ``JobStore`` behind ``/api/v5/tasks`` and ``/api/sydney/jobs*``). Absent
  runtime → empty section, not an error.
- **token ledger** — ``observability``'s in-process ``TokenLedger`` recent
  rows (bounded deque; per-user rows carry ``user_id``).

Every source is normalized to ``{ts, kind, actor, scope, subject, status}``
plus a small ``meta`` bag (ids/tokens only — never payloads, which can carry
file paths and user data). ``ts`` is ISO-8601 UTC for every kind.

Scoping mirrors ``v5.research.service._visible`` / ``v4.http``
conventions: admins see everything; non-admins see rows where ``actor`` is
their ``user_id`` OR ``scope`` (workspace id) is in
``caller_workspaces`` (``{user.workspace_id or user_id, "default"}``). Rows
with neither attribution are admin-only. Tenant is NOT filtered — the
platform is effectively single-tenant (``v4.tenant_id`` defaults to
``"default"``) and job/token rows carry no reliable tenant.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ..data_paths import store_files

from .. import observability
from ..v4 import http as v4http

SCHEMA_VERSION = "v5.activity/1"
SOURCES: tuple[str, ...] = ("domain_event", "job", "token_usage")

_EVENT_LIKE = "v5.%"
_DEFAULT_LIMIT = 100
_MAX_LIMIT = 1000


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}
    return {}


def _iso_ts(value: Any) -> tuple[str | None, float | None]:
    """Normalize epoch-seconds / ISO-8601 / None → (iso_utc, epoch)."""
    if value is None:
        return None, None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        epoch = float(value)
        return (datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(),
                epoch)
    text = str(value).strip()
    if not text:
        return None, None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text, None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    return dt.isoformat(), dt.timestamp()


def _clamp_limit(limit: Any) -> int:
    try:
        n = int(limit)
    except (TypeError, ValueError):
        n = _DEFAULT_LIMIT
    return max(1, min(n, _MAX_LIMIT))


# ---------------------------------------------------------------------------
# source 1 — v5.* domain events in v4_domain_events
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
    """Yield ``(label, connect_ctx)`` for every DB that may hold
    ``v4_domain_events`` with ``v5.*`` rows.

    Candidates: ``platform.sqlite3`` via ``app.state.platform.connect()``
    (PlatformDB context manager) and each existing ``<data_root>/v5_*.sqlite3``
    opened read-only. Non-existent paths/tables are skipped by the caller.
    """
    state = request.app.state
    platform = getattr(state, "platform", None)
    if platform is not None and hasattr(platform, "connect"):
        yield "platform", platform.connect()
    settings = getattr(state, "settings", None)
    data_root = getattr(settings, "data_root", None)
    if data_root:
        root = Path(data_root)
        try:
            paths = store_files(root, "v5", "v5_*.sqlite3")
        except OSError:
            paths = []
        for path in paths:
            if path.is_file():
                yield path.name, _ro_connect(path)


def _event_rows_from(conn: sqlite3.Connection, limit: int) -> list[dict[str, Any]]:
    try:
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(v4_domain_events)")}
    except sqlite3.Error:
        return []
    if "event_id" not in cols or "event_type" not in cols:
        return []
    base = ["event_id", "tenant_id", "event_type", "occurred_at",
            "actor_json", "object_type", "object_id", "correlation_id",
            "payload_json"]
    for opt in ("workspace_id", "scope_json"):
        if opt in cols:
            base.append(opt)
    sql = ("SELECT " + ",".join(base) +
           " FROM v4_domain_events WHERE event_type LIKE ? "
           "ORDER BY occurred_at DESC LIMIT ?")  # noqa: S608 - fixed fragments
    try:
        rows = conn.execute(sql, (f"{_EVENT_LIKE}", limit)).fetchall()
    except sqlite3.Error:
        return []
    return [dict(r) for r in rows]


def _domain_event_items(request: Any, limit: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for _label, ctx in _event_connections(request):
        try:
            with ctx as conn:
                rows = _event_rows_from(conn, limit)
        except Exception:  # noqa: BLE001 - one bad store must not 500 the feed
            continue
        for rec in rows:
            ts, epoch = _iso_ts(rec.get("occurred_at"))
            actor = _json_dict(rec.get("actor_json") or rec.get("actor"))
            scope_raw = _json_dict(rec.get("scope_json") or rec.get("scope"))
            event_type = str(rec.get("event_type") or "")
            workspace = (rec.get("workspace_id")
                         or scope_raw.get("workspace_id")
                         or scope_raw.get("workspaceId"))
            status = event_type.rsplit(".", 1)[-1] if "." in event_type else event_type
            items.append({
                "ts": ts,
                "_epoch": epoch,
                "kind": "domain_event",
                "type": event_type,
                "actor": actor.get("user_id") or actor.get("actor_id")
                         or actor.get("id"),
                "scope": str(workspace) if workspace else None,
                "subject": f"{rec.get('object_type')}:{rec.get('object_id')}",
                "status": status or None,
                "id": rec.get("event_id"),
                "meta": {"correlation_id": rec.get("correlation_id")},
            })
    return items


# ---------------------------------------------------------------------------
# source 2 — sydney job states
# ---------------------------------------------------------------------------

def _job_runtime(request: Any) -> Any | None:
    sydney = getattr(request.app.state, "sydney", None)
    jobs = getattr(sydney, "jobs", None) if sydney is not None else None
    if jobs is None:
        return None
    store = getattr(jobs, "store", jobs)
    return store if hasattr(store, "list_details") else None


def _job_items(request: Any, limit: int) -> list[dict[str, Any]]:
    store = _job_runtime(request)
    if store is None:
        return []
    try:
        rows = store.list_details(limit=limit)
    except Exception:  # noqa: BLE001 - store errors degrade to empty section
        return []
    items: list[dict[str, Any]] = []
    for row in rows:
        payload = row.get("payload")
        if not isinstance(payload, dict):
            payload = _json_dict(payload)
        principal = payload.get("principal")
        principal = principal if isinstance(principal, dict) else {}
        actor = (principal.get("user_id") or payload.get("user_id")
                 or payload.get("owner_id"))
        ws_ids = principal.get("workspace_ids") or payload.get("workspace_ids") or []
        if not isinstance(ws_ids, (list, tuple)):
            ws_ids = [ws_ids]
        workspace = (payload.get("workspace_id")
                     or (str(ws_ids[0]) if ws_ids else None))
        ts, epoch = _iso_ts(row.get("created_at") or row.get("updated_at"))
        meta = {"attempts": row.get("attempts"),
                "stage": row.get("stage")}
        items.append({
            "ts": ts,
            "_epoch": epoch,
            "kind": "job",
            "type": row.get("kind"),
            "actor": str(actor) if actor else None,
            "scope": str(workspace) if workspace else None,
            "subject": row.get("job_id"),
            "status": row.get("status"),
            "id": row.get("job_id"),
            "meta": {k: v for k, v in meta.items() if v is not None},
        })
    return items


# ---------------------------------------------------------------------------
# source 3 — token-usage ledger (in-process, bounded)
# ---------------------------------------------------------------------------

def _token_items(limit: int) -> list[dict[str, Any]]:
    try:
        recent = observability.snapshot()["tokens"]["recent"]
    except Exception:  # noqa: BLE001
        return []
    rows = list(recent)[-limit:]
    items: list[dict[str, Any]] = []
    for row in rows:
        ts, epoch = _iso_ts(row.get("ts"))
        meta = {"prompt_tokens": row.get("prompt_tokens"),
                "completion_tokens": row.get("completion_tokens")}
        items.append({
            "ts": ts,
            "_epoch": epoch,
            "kind": "token_usage",
            "type": row.get("kind") or "chat",
            "actor": row.get("user_id"),
            "scope": None,
            "subject": row.get("request_id"),
            "status": "recorded",
            "id": row.get("request_id"),
            "meta": {k: v for k, v in meta.items() if v},
        })
    return items


# ---------------------------------------------------------------------------
# scoping + merge
# ---------------------------------------------------------------------------

def _visible(item: dict[str, Any], principal: Any,
             workspaces: frozenset[str]) -> bool:
    """Owner-or-workspace visibility; admins see all (mirrors
    ``ResearchMissionService._visible``)."""
    if getattr(principal, "is_admin", False):
        return True
    actor = item.get("actor")
    if actor and actor == principal.user_id:
        return True
    scope = item.get("scope")
    return bool(scope) and scope in workspaces


def collect_activity(request: Any, principal: Any, *,
                     limit: int = _DEFAULT_LIMIT,
                     source: str | None = None) -> dict[str, Any]:
    """Aggregate + scope + sort the three activity sources.

    ``source`` optionally restricts to one of ``SOURCES``. Read-only; never
    raises for missing stores — degraded sources contribute zero rows.
    """
    limit = _clamp_limit(limit)
    workspaces = v4http.caller_workspaces(principal)

    gathered: list[dict[str, Any]] = []
    if source in (None, "domain_event"):
        gathered.extend(_domain_event_items(request, limit))
    if source in (None, "job"):
        gathered.extend(_job_items(request, limit))
    if source in (None, "token_usage"):
        gathered.extend(_token_items(limit))

    visible = [i for i in gathered if _visible(i, principal, workspaces)]
    # newest first; rows without a parseable timestamp sort last
    visible.sort(key=lambda i: i.get("_epoch")
                 if i.get("_epoch") is not None else float("-inf"),
                 reverse=True)

    counts = {s: 0 for s in SOURCES}
    for item in visible:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1

    out_items = []
    for item in visible[:limit]:
        item = dict(item)
        item.pop("_epoch", None)
        out_items.append(item)

    return {
        "schema_version": SCHEMA_VERSION,
        "items": out_items,
        "counts": {**counts, "total": len(out_items)},
        "filters": {"limit": limit, "source": source},
    }
