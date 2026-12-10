"""Unified audit-trail query layer for v4 governance.

Merges three audit sources into one normalized, filterable stream:

- **domain events** — ``v4_domain_events`` rows (``v4.events.EventStore``
  targets: ``platform.sqlite3`` canonical table and/or ``v4.sqlite3``).
- **activity log** — ``activity_log`` rows (PlatformDB request/activity
  trail; ``ts`` is epoch seconds).
- **policy decisions** — ``v4_policy_decisions`` rows written by
  :class:`~.policy_decisions.PolicyDecisionLog` (OWIS web policy + agent
  tool decisions).

Filtering: ``actor``, ``object_type``/``object_id``, ``type`` (event_type /
action / decision source+outcome), ``source`` (which store family),
``since``/``until`` (datetime / ISO-8601 / epoch). :meth:`AuditService.export`
serializes the filtered stream as JSON or CSV for compliance review.

The service is read-only against the underlying stores; missing files or
missing tables degrade to empty result sets so audits work on partial
deployments.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from ._common import (
    GovernanceError,
    default_store_paths,
    epoch_to_iso,
    iso_to_epoch,
    loads,
    normalize_since,
    open_readonly,
    table_exists,
    utcnow_iso,
)

#: Logical source names accepted by ``query(source=...)``.
SOURCE_DOMAIN_EVENTS = "domain_events"
SOURCE_ACTIVITY = "activity"
SOURCE_POLICY = "policy_decisions"
ALL_SOURCES = (SOURCE_DOMAIN_EVENTS, SOURCE_ACTIVITY, SOURCE_POLICY)

_MAX_LIMIT = 1000


class AuditService:
    """Read-only unified audit query over v4 audit stores.

    Parameters
    ----------
    stores:
        Mapping of logical name -> sqlite path (or ``None`` to skip).
        Recognized keys: ``domain_events`` (repeatable via list), ``activity``,
        ``policy_decisions``. Any extra keys are ignored.
        Use :meth:`for_data_root` for the conventional layout.
    """

    def __init__(self, stores: Mapping[str, Any] | None = None):
        self._stores = _normalize_stores(stores or {})

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    @classmethod
    def for_data_root(cls, data_root: Any) -> AuditService:
        """Wire the conventional ``data_root`` layout.

        ``platform.sqlite3`` supplies both ``v4_domain_events`` and
        ``activity_log``; ``v4.sqlite3`` may carry a second events table;
        ``v4_gov.sqlite3`` carries policy decisions.
        """
        paths = default_store_paths(data_root)
        stores: dict[str, Any] = {
            "activity": paths["platform"],
            "policy_decisions": paths["gov"],
        }
        # domain events may live in the platform DB (canonical schema) and/or
        # the dedicated v4 store (EventStore.for_path target).
        event_paths = [p for p in (paths["platform"], paths["v4"])
                       if p.is_file()]
        if not event_paths:
            event_paths = [paths["platform"]]
        stores["domain_events"] = event_paths
        return cls(stores)

    # ------------------------------------------------------------------
    # unified query
    # ------------------------------------------------------------------
    def query(self, *, actor: str | None = None,
              object_type: str | None = None, object_id: str | None = None,
              event_type: str | None = None,
              source: str | Iterable[str] | None = None,
              since: Any = None, until: Any = None,
              limit: int = 200) -> list[dict[str, Any]]:
        """Query the merged audit stream, newest first.

        ``event_type`` matches ``event_type`` on domain events, ``action`` on
        activity rows and is ignored for policy decisions (use ``source`` +
        ``outcome`` filtering there — exposed via :meth:`policy_decisions`).
        """
        sources = _norm_sources(source)
        since_iso = normalize_since(since)
        until_iso = normalize_since(until)
        limit = max(1, min(int(limit), _MAX_LIMIT))

        merged: list[dict[str, Any]] = []
        if SOURCE_DOMAIN_EVENTS in sources:
            merged.extend(self._query_domain_events(
                actor=actor, object_type=object_type, object_id=object_id,
                event_type=event_type, since=since_iso, until=until_iso,
                limit=limit))
        if SOURCE_ACTIVITY in sources:
            merged.extend(self._query_activity(
                actor=actor, object_type=object_type, object_id=object_id,
                event_type=event_type, since=since, until=until,
                limit=limit))
        if SOURCE_POLICY in sources:
            merged.extend(self._query_policy(
                actor=actor, object_type=object_type, object_id=object_id,
                event_type=event_type, since=since, until=until,
                limit=limit))

        merged.sort(key=lambda r: str(r.get("ts") or ""), reverse=True)
        return merged[:limit]

    # ---- per-source readers -------------------------------------------------
    def _query_domain_events(self, *, actor, object_type, object_id,
                             event_type, since, until, limit) -> list[dict]:
        out: list[dict[str, Any]] = []
        for path in self._stores.get(SOURCE_DOMAIN_EVENTS, []):
            conn = open_readonly(path)
            if conn is None:
                continue
            try:
                if not table_exists(conn, "v4_domain_events"):
                    continue
                where, args = [], []
                if event_type:
                    where.append("event_type=?")
                    args.append(str(event_type))
                if object_type:
                    where.append("object_type=?")
                    args.append(str(object_type))
                if object_id:
                    where.append("object_id=?")
                    args.append(str(object_id))
                if since:
                    where.append("occurred_at >= ?")
                    args.append(since)
                if until:
                    where.append("occurred_at <= ?")
                    args.append(until)
                if actor:
                    # actor_id may appear in actor_json; LIKE is the portable
                    # match (JSON1 json_extract not guaranteed on all builds).
                    where.append("actor_json LIKE ?")
                    args.append(f'%"{actor}"%')
                sql = "SELECT * FROM v4_domain_events"
                if where:
                    sql += " WHERE " + " AND ".join(where)  # noqa: S608
                sql += " ORDER BY occurred_at DESC LIMIT ?"
                args.append(limit)
                for row in conn.execute(sql, args).fetchall():
                    d = dict(row)
                    actor_d = loads(d.pop("actor_json", None), {}) or {}
                    payload = loads(d.pop("payload_json", None), {}) or {}
                    scope = loads(d.pop("scope_json", None), None)
                    out.append({
                        "source": SOURCE_DOMAIN_EVENTS,
                        "ts": epoch_to_iso(d.get("occurred_at"))
                              or d.get("occurred_at"),
                        "actor": actor_d.get("actor_id")
                                 or actor_d.get("id") or actor_d,
                        "actor_detail": actor_d,
                        "type": d.get("event_type"),
                        "object_type": d.get("object_type"),
                        "object_id": d.get("object_id"),
                        "workspace_id": d.get("workspace_id"),
                        "tenant_id": d.get("tenant_id"),
                        "correlation_id": d.get("correlation_id"),
                        "causation_id": d.get("causation_id"),
                        "idempotency_key": d.get("idempotency_key"),
                        "event_id": d.get("event_id"),
                        "payload": payload,
                        "scope": scope,
                        "store": str(path),
                    })
            finally:
                conn.close()
        return out

    def _query_activity(self, *, actor, object_type, object_id,
                        event_type, since, until, limit) -> list[dict]:
        path = self._stores.get(SOURCE_ACTIVITY)
        if path is None:
            return []
        conn = open_readonly(path)
        if conn is None:
            return []
        try:
            if not table_exists(conn, "activity_log"):
                return []
            where, args = [], []
            if actor:
                where.append("(user_id=? OR username=?)")
                args += [str(actor)] * 2
            if object_id:
                where.append("(path=? OR detail LIKE ?)")
                args += [str(object_id), f"%{object_id}%"]
            if object_type:
                where.append("category=?")
                args.append(str(object_type))
            if event_type:
                where.append("action=?")
                args.append(str(event_type))
            since_e = iso_to_epoch(since)
            if since_e is not None:
                where.append("ts >= ?")
                args.append(since_e)
            until_e = iso_to_epoch(until)
            if until_e is not None:
                where.append("ts <= ?")
                args.append(until_e)
            sql = "SELECT * FROM activity_log"
            if where:
                sql += " WHERE " + " AND ".join(where)  # noqa: S608
            sql += " ORDER BY ts DESC, id DESC LIMIT ?"
            args.append(limit)
            out = []
            for row in conn.execute(sql, args).fetchall():
                d = dict(row)
                out.append({
                    "source": SOURCE_ACTIVITY,
                    "ts": epoch_to_iso(d.get("ts")),
                    "actor": d.get("user_id") or d.get("username"),
                    "actor_detail": {"username": d.get("username"),
                                     "via": d.get("via"), "ip": d.get("ip")},
                    "type": d.get("action") or d.get("category"),
                    "object_type": d.get("category"),
                    "object_id": d.get("path"),
                    "workspace_id": None,
                    "tenant_id": None,
                    "correlation_id": None,
                    "causation_id": None,
                    "idempotency_key": None,
                    "event_id": f"activity:{d.get('id')}",
                    "payload": {
                        "method": d.get("method"),
                        "path": d.get("path"),
                        "detail": d.get("detail"),
                        "status": d.get("status"),
                        "latency_ms": d.get("latency_ms"),
                        "meta": loads(d.get("meta"), None),
                    },
                    "scope": None,
                    "store": str(path),
                })
            return out
        finally:
            conn.close()

    def _query_policy(self, *, actor, object_type, object_id,
                      event_type, since, until, limit) -> list[dict]:
        path = self._stores.get(SOURCE_POLICY)
        if path is None:
            return []
        conn = open_readonly(path)
        if conn is None:
            return []
        try:
            if not table_exists(conn, "v4_policy_decisions"):
                return []
            where, args = [], []
            if actor:
                where.append("actor_id=?")
                args.append(str(actor))
            if object_id:
                where.append("(tool_id=? OR scope=? OR workspace_id=?)")
                args += [str(object_id)] * 3
            if object_type:
                where.append("source=?")
                args.append(str(object_type))
            if event_type:
                # allow "deny"/"allow" outcome filters via event_type
                if str(event_type).lower() in {"allow", "deny"}:
                    where.append("outcome=?")
                    args.append(str(event_type).lower())
            since_iso = normalize_since(since)
            if since_iso:
                where.append("decided_at >= ?")
                args.append(since_iso)
            until_iso = normalize_since(until)
            if until_iso:
                where.append("decided_at <= ?")
                args.append(until_iso)
            sql = "SELECT * FROM v4_policy_decisions"
            if where:
                sql += " WHERE " + " AND ".join(where)  # noqa: S608
            sql += " ORDER BY decided_at DESC, rowid DESC LIMIT ?"
            args.append(limit)
            out = []
            for row in conn.execute(sql, args).fetchall():
                d = dict(row)
                out.append({
                    "source": SOURCE_POLICY,
                    "ts": epoch_to_iso(d.get("decided_at"))
                          or d.get("decided_at"),
                    "actor": d.get("actor_id"),
                    "actor_detail": {"workspace_id": d.get("workspace_id"),
                                     "tenant_id": d.get("tenant_id")},
                    "type": f"{d.get('source')}:{d.get('outcome')}",
                    "object_type": d.get("source"),
                    "object_id": d.get("tool_id") or d.get("decision_id"),
                    "workspace_id": d.get("workspace_id"),
                    "tenant_id": d.get("tenant_id"),
                    "correlation_id": None,
                    "causation_id": None,
                    "idempotency_key": d.get("payload_hash"),
                    "event_id": d.get("decision_id"),
                    "payload": {
                        "outcome": d.get("outcome"),
                        "reason": d.get("reason"),
                        "data_category": d.get("data_category"),
                        "provider_names": loads(d.get("provider_names"), []),
                        "rules_evaluated": loads(d.get("rules_evaluated"), []),
                        "scope": d.get("scope"),
                        "required_approval": bool(d.get("required_approval")),
                    },
                    "scope": None,
                    "store": str(path),
                })
            return out
        finally:
            conn.close()

    # ---- counts / export ----------------------------------------------------
    def counts(self, *, since: Any = None) -> dict[str, int]:
        """Row counts per source (optionally within a time window)."""
        counts: dict[str, int] = {}
        since_iso = normalize_since(since)
        for name in ALL_SOURCES:
            counts[name] = 0
        # domain events: sum across registered paths
        for path in self._stores.get(SOURCE_DOMAIN_EVENTS, []):
            conn = open_readonly(path)
            if conn is None:
                continue
            try:
                if table_exists(conn, "v4_domain_events"):
                    sql = "SELECT COUNT(*) FROM v4_domain_events"
                    args: list[Any] = []
                    if since_iso:
                        sql += " WHERE occurred_at >= ?"
                        args.append(since_iso)
                    counts[SOURCE_DOMAIN_EVENTS] += int(
                        conn.execute(sql, args).fetchone()[0])
            finally:
                conn.close()
        for name, table, ts_col in (
            (SOURCE_ACTIVITY, "activity_log", "ts"),
            (SOURCE_POLICY, "v4_policy_decisions", "decided_at"),
        ):
            path = self._stores.get(name)
            if path is None:
                continue
            conn = open_readonly(path)
            if conn is None:
                continue
            try:
                if table_exists(conn, table):
                    sql = f"SELECT COUNT(*) FROM {table}"  # noqa: S608 - fixed
                    args = []
                    if since_iso:
                        if name == SOURCE_ACTIVITY:
                            epoch = iso_to_epoch(since_iso)
                            if epoch is not None:
                                sql += " WHERE ts >= ?"
                                args.append(epoch)
                        else:
                            sql += " WHERE decided_at >= ?"
                            args.append(since_iso)
                    counts[name] += int(conn.execute(sql, args).fetchone()[0])
            finally:
                conn.close()
        return counts

    def export(self, *, fmt: str = "json", actor: str | None = None,
               object_type: str | None = None, object_id: str | None = None,
               event_type: str | None = None,
               source: str | Iterable[str] | None = None,
               since: Any = None, until: Any = None,
               limit: int = 1000) -> str:
        """Export the filtered audit stream as JSON or CSV text."""
        rows = self.query(actor=actor, object_type=object_type,
                          object_id=object_id, event_type=event_type,
                          source=source, since=since, until=until,
                          limit=limit)
        fmt = (fmt or "json").lower()
        if fmt == "csv":
            return _rows_to_csv(rows)
        if fmt == "json":
            return json.dumps({
                "generated_at": utcnow_iso(),
                "count": len(rows),
                "rows": rows,
            }, default=str, indent=2)
        raise GovernanceError(f"unsupported export format: {fmt!r}")


def _normalize_stores(stores: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize constructor input into {source: path | [paths]}."""
    out: dict[str, Any] = {}
    for key, value in stores.items():
        if key == SOURCE_DOMAIN_EVENTS:
            if isinstance(value, (list, tuple)):
                out[key] = [Path(p) for p in value if p]
            elif value:
                out[key] = [Path(value)]
        elif value:
            out[key] = Path(value)
    return out


def _norm_sources(source: str | Iterable[str] | None) -> tuple[str, ...]:
    if source is None:
        return ALL_SOURCES
    if isinstance(source, str):
        key = source.strip()
        if key in ALL_SOURCES:
            return (key,)
        raise GovernanceError(
            f"unknown audit source {source!r}; expected one of {ALL_SOURCES}")
    picked = tuple(s for s in (str(x) for x in source) if s in ALL_SOURCES)
    return picked or ALL_SOURCES


def _rows_to_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    fields = ["ts", "source", "actor", "type", "object_type", "object_id",
              "workspace_id", "tenant_id", "correlation_id", "event_id",
              "store"]
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k) for k in fields})
    return buf.getvalue()


__all__ = [
    "AuditService",
    "SOURCE_DOMAIN_EVENTS",
    "SOURCE_ACTIVITY",
    "SOURCE_POLICY",
    "ALL_SOURCES",
]
