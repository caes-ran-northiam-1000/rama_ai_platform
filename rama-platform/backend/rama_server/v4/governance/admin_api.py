"""Admin-facing governance service facade for the v4 admin router.

:class:`GovernanceAdmin` composes :class:`AuditService`,
:class:`RetentionService`, :class:`PolicyDecisionLog` and
:class:`DataLossPrevention` into the read models an admin router needs:

- ``overview()`` — headline counts across all governance stores.
- ``health()`` — per-store reachability, table presence, last sweep.
- ``recent_denials()`` — latest policy denials (OWIS + agent tools) plus
  activity-log errors.
- ``provider_audit_summary()`` — per-provider search/decision/DLP rollup.
- ``audit_query()`` / ``audit_export()`` — pass-throughs to AuditService.
- ``retention_status()`` — policies + recent sweep history.
- ``dlp_findings()`` / ``dlp_stats()`` — pass-throughs to the DLP store.

All methods are read-only except where noted; they degrade gracefully when a
backing store file is absent (counts as 0, health marks the store missing).
"""
from __future__ import annotations

from ...data_paths import layout_path
import sqlite3
from pathlib import Path
from typing import Any
from collections.abc import Mapping

from ._common import (
    default_store_paths,
    normalize_since,
    open_readonly,
    resolve_data_root,
    table_exists,
    utcnow_iso,
)
from .audit import AuditService
from .dlp import DataLossPrevention
from .policy_decisions import PolicyDecisionLog
from .retention import RetentionService


class GovernanceAdmin:
    """Single entry point for admin governance endpoints.

    Parameters
    ----------
    data_root:
        ``settings.data_root`` (or a Path). Conventional store files are
        resolved automatically; override individual paths via ``stores``.
    stores:
        Optional overrides: ``platform``, ``v4``, ``v4_memory``,
        ``sydney_projects``, ``gov``.
    exports_dir:
        Export artifact directory for retention file cleanup.
    """

    def __init__(self, data_root: Any = None,
                 stores: Mapping[str, Any] | None = None,
                 exports_dir: str | Path | None = None):
        paths = default_store_paths(resolve_data_root(data_root)) \
            if data_root is not None else None
        merged = dict(paths or {})
        for k, v in (stores or {}).items():
            merged[k] = Path(v)
        if not merged.get("gov"):
            raise ValueError("governance store path ('gov') is required")
        self.paths = merged
        self.exports_dir = Path(exports_dir) if exports_dir else None
        if self.exports_dir is None and merged.get("sydney_projects"):
            data_root = merged["sydney_projects"].parent.parent \
                if merged["sydney_projects"].parent.name == "sydney" else merged["sydney_projects"].parent
            cand = layout_path(data_root, "sydney/exports", "sydney_exports")
            self.exports_dir = cand if cand.is_dir() else None

        # Lazily built sub-services (cheap; sqlite connects on first tx).
        self._audit: AuditService | None = None
        self._decisions: PolicyDecisionLog | None = None
        self._retention: RetentionService | None = None
        self._dlp: DataLossPrevention | None = None

    # ------------------------------------------------------------------
    # sub-service accessors
    # ------------------------------------------------------------------
    @property
    def audit(self) -> AuditService:
        if self._audit is None:
            stores: dict[str, Any] = {
                "activity": self.paths.get("platform"),
                "policy_decisions": self.paths.get("gov"),
                "domain_events": [p for p in
                                  (self.paths.get("platform"),
                                   self.paths.get("v4")) if p],
            }
            self._audit = AuditService(stores)
        return self._audit

    @property
    def decisions(self) -> PolicyDecisionLog:
        if self._decisions is None:
            self._decisions = PolicyDecisionLog(self.paths["gov"])
        return self._decisions

    @property
    def retention(self) -> RetentionService:
        if self._retention is None:
            self._retention = RetentionService(
                self.paths["gov"],
                stores={k: v for k, v in self.paths.items() if k != "gov"},
                exports_dir=self.exports_dir)
        return self._retention

    @property
    def dlp(self) -> DataLossPrevention:
        if self._dlp is None:
            self._dlp = DataLossPrevention(self.paths["gov"])
        return self._dlp

    # ------------------------------------------------------------------
    # admin read models
    # ------------------------------------------------------------------
    def overview(self, *, since: Any = None) -> dict[str, Any]:
        """Headline counts for the admin dashboard."""
        since_iso = normalize_since(since)
        audit_counts = self.audit.counts(since=since_iso)
        dec = self.decisions
        policies = self.retention.list_policies()
        enabled = [p for p in policies if p.get("enabled")]
        return {
            "generated_at": utcnow_iso(),
            "since": since_iso,
            "audit": audit_counts,
            "policy_decisions": {
                "total": dec.count(since=since_iso),
                "denied": dec.count(outcome="deny", since=since_iso),
                "allowed": dec.count(outcome="allow", since=since_iso),
            },
            "retention": {
                "policies": len(policies),
                "enabled": len(enabled),
                "classes": [p["data_class"] for p in enabled],
            },
            "legal_holds": len(self.retention.active_holds()),
            "dlp": self.dlp.stats(since=since_iso),
        }

    def health(self) -> dict[str, Any]:
        """Per-store reachability + table presence + last sweep."""
        stores = {}
        for name, path in self.paths.items():
            info: dict[str, Any] = {"path": str(path), "exists": False,
                                    "tables": {}, "error": None}
            if path is None or not Path(path).is_file():
                stores[name] = info
                continue
            conn = open_readonly(path)
            if conn is None:
                info["error"] = "unreadable"
                stores[name] = info
                continue
            try:
                info["exists"] = True
                for table in self._tables_for(name):
                    info["tables"][table] = table_exists(conn, table)
            except sqlite3.Error as exc:
                info["error"] = str(exc)
            finally:
                conn.close()
            stores[name] = info

        last_sweep = None
        try:
            hist = self.retention.sweep_history(limit=1)
            last_sweep = hist[0] if hist else None
        except Exception:  # noqa: BLE001
            last_sweep = None
        return {"generated_at": utcnow_iso(), "stores": stores,
                "last_sweep": last_sweep,
                "dlp_persistence": self._dlp._db is not None}  # noqa: SLF001

    @staticmethod
    def _tables_for(store_name: str) -> tuple[str, ...]:
        return {
            "platform": ("activity_log", "request_metrics",
                         "v4_domain_events", "v4_web_searches",
                         "v4_web_sources"),
            "v4": ("v4_domain_events", "v4_missions", "v4_agent_runs"),
            "v4_memory": ("memory_items", "memory_revisions",
                          "memory_audit"),
            "sydney_projects": ("sydney_export_artifacts",),
            "gov": ("v4_policy_decisions", "v4_retention_policies",
                    "v4_legal_holds", "v4_retention_sweeps",
                    "v4_dlp_findings"),
        }.get(store_name, ())

    def recent_denials(self, *, limit: int = 50,
                       since: Any = None) -> dict[str, Any]:
        """Latest policy denials + recent activity errors."""
        denials = self.decisions.query(outcome="deny",
                                       since=normalize_since(since),
                                       limit=limit)
        activity_errors = self.audit.query(
            source="activity", event_type=None, since=since, limit=limit)
        # activity rows don't carry HTTP status in the normalized type; the
        # payload does — filter client-side for status >= 400.
        errors = [r for r in activity_errors
                  if isinstance(r.get("payload"), dict)
                  and isinstance(r["payload"].get("status"), int)
                  and r["payload"]["status"] >= 400][:limit]
        return {
            "generated_at": utcnow_iso(),
            "policy_denials": denials,
            "activity_errors": errors,
        }

    def provider_audit_summary(self, *, since: Any = None,
                               limit: int = 500) -> dict[str, Any]:
        """Per-provider rollup: searches, policy decisions, DLP hits.

        Sources: ``v4_web_searches`` (platform DB), ``v4_policy_decisions``
        provider_names, ``v4_dlp_findings`` context=provider_search.
        """
        since_iso = normalize_since(since)
        providers: dict[str, dict[str, Any]] = {}

        def _bucket(name: str) -> dict[str, Any]:
            return providers.setdefault(name, {
                "provider": name, "searches": 0, "search_errors": 0,
                "policy_allow": 0, "policy_deny": 0,
                "dlp_findings": 0, "dlp_blocked": 0})

        # 1) web searches per provider
        conn = open_readonly(self.paths.get("platform"))
        if conn is not None:
            try:
                if table_exists(conn, "v4_web_searches"):
                    where, args = [], []
                    if since_iso:
                        where.append("created_at >= ?")
                        args.append(since_iso)
                    sql = ("SELECT provider, status, COUNT(*) AS n"
                           " FROM v4_web_searches")
                    if where:
                        sql += " WHERE " + " AND ".join(where)  # noqa: S608
                    sql += " GROUP BY provider"
                    for row in conn.execute(sql, args).fetchall():
                        b = _bucket(row["provider"] or "unknown")
                        b["searches"] += int(row["n"])
                        if row["status"] in {"failed", "blocked", "error"}:
                            b["search_errors"] += int(row["n"])
            finally:
                conn.close()

        # 2) policy decisions naming providers
        for dec in self.decisions.query(since=since_iso, limit=limit):
            for prov in dec.get("provider_names") or []:
                b = _bucket(str(prov))
                if dec.get("outcome") == "allow":
                    b["policy_allow"] += 1
                else:
                    b["policy_deny"] += 1

        # 3) DLP findings on provider_search context
        for f in self.dlp.findings(context="provider_search",
                                   since=since_iso, limit=limit):
            # findings don't store provider name; attribute to context bucket
            b = _bucket("__provider_search__")
            b["dlp_findings"] += int(f.get("finding_count") or 1)
            if f.get("blocked"):
                b["dlp_blocked"] += 1

        rows = sorted(providers.values(),
                      key=lambda r: (-(r["searches"] + r["policy_deny"]
                                       + r["dlp_blocked"]),
                                     r["provider"]))
        return {"generated_at": utcnow_iso(), "since": since_iso,
                "providers": rows}

    # ------------------------------------------------------------------
    # pass-throughs (thin wrappers so the router has one object)
    # ------------------------------------------------------------------
    def audit_query(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self.audit.query(**kwargs)

    def audit_export(self, *, fmt: str = "json", **kwargs: Any) -> str:
        return self.audit.export(fmt=fmt, **kwargs)

    def audit_counts(self, *, since: Any = None) -> dict[str, int]:
        return self.audit.counts(since=since)

    def retention_status(self) -> dict[str, Any]:
        return {
            "policies": self.retention.list_policies(),
            "legal_holds": self.retention.active_holds(),
            "recent_sweeps": self.retention.sweep_history(limit=25),
        }

    def run_retention_sweep(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Admin-triggered sweep via the job contract (audited)."""
        return self.retention.handle_job({**dict(payload),
                                          "triggered_by":
                                          payload.get("triggered_by")
                                          or "admin"})

    def dlp_findings(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self.dlp.findings(**kwargs)

    def dlp_stats(self, *, since: Any = None) -> dict[str, Any]:
        return self.dlp.stats(since=since)

    def policy_decisions(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self.decisions.query(**kwargs)

    def close(self) -> None:
        for svc in (self._audit, self._decisions, self._retention, self._dlp):
            if svc is not None and hasattr(svc, "close"):
                svc.close()

    def __enter__(self) -> GovernanceAdmin:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


__all__ = ["GovernanceAdmin"]
