"""Per-class data-retention policies and sweep engine for v4 governance.

Covers the data classes named in
``master_v4/11_SECURITY_PRIVACY_GOVERNANCE/AUTHORIZATION_RETENTION_COPYRIGHT.md``
and ``additional_resources/04_SECURITY_AND_PRIVACY/PRIVACY_DATA_CLASSIFICATION.md``:

================ ==============================================================
class            backing store(s)
================ ==============================================================
``events``       ``v4_domain_events`` in ``platform.sqlite3`` / ``v4.sqlite3``
``web_sources``  ``v4_web_sources`` in ``platform.sqlite3``
``searches``     ``v4_web_searches`` in ``platform.sqlite3``
``memory``       ``memory_items`` / ``memory_revisions`` / ``memory_audit``
                 in ``v4_memory.sqlite3``
``exports``      ``sydney_export_artifacts`` in ``sydney_projects.sqlite3``
                 (+ artifact files under the exports dir, best-effort)
``logs``         ``activity_log`` + ``request_metrics`` in ``platform.sqlite3``
================ ==============================================================

Policy model
------------
Each class has at most one policy row in ``v4_retention_policies``:

- ``retention_days`` — rows older than this are swept; ``NULL`` = keep forever.
- ``action`` — ``"delete"`` removes rows; ``"expire"`` marks them expired
  (where the store supports a status/lifecycle column) instead of deleting.
- ``enabled`` — disabled policies are skipped by sweeps.
- ``respect_legal_hold`` — when true (default), rows whose object is under an
  active legal hold are skipped and counted.

Legal hold
----------
``v4_legal_holds`` (same governance DB) records ``(object_type, object_id)``
holds with reason/actor/timestamps. Holds are explicit and auditable per the
retention spec; releasing sets ``released_at`` (row kept for audit).

Sweep job contract
------------------
``JOB_KIND = "v4.retention_sweep"``; payload ``{"class": <data_class>}``
(``class`` may be omitted to sweep every enabled policy). A handler factory
``make_job_handler(service)`` adapts :meth:`RetentionService.handle_job` to
the ``sydney.jobs_runtime`` handler signature
``(payload: Mapping) -> Mapping``. Every sweep — dry-run or real — writes a
``v4_retention_sweeps`` audit row and emits counts per class.
"""
from __future__ import annotations

from ...data_paths import layout_path
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from collections.abc import Callable, Mapping

from ._common import (
    GovernanceError,
    _GovDB,
    default_store_paths,
    dumps,
    loads,
    open_rw,
    table_exists,
    utcnow,
    utcnow_iso,
)

JOB_KIND = "v4.retention_sweep"

#: Supported data classes.
DATA_CLASSES = (
    "events",
    "web_sources",
    "searches",
    "memory",
    "exports",
    "logs",
)

ACTIONS = ("delete", "expire")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_retention_policies (
    data_class TEXT PRIMARY KEY,
    retention_days INTEGER,
    action TEXT NOT NULL DEFAULT 'delete',
    enabled INTEGER NOT NULL DEFAULT 1,
    respect_legal_hold INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS v4_legal_holds (
    hold_id TEXT PRIMARY KEY,
    object_type TEXT NOT NULL,
    object_id TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    held_by TEXT,
    created_at TEXT NOT NULL,
    released_at TEXT,
    released_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_legal_holds_object
    ON v4_legal_holds(object_type, object_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_v4_legal_holds_active
    ON v4_legal_holds(object_type, object_id)
    WHERE released_at IS NULL;

CREATE TABLE IF NOT EXISTS v4_retention_sweeps (
    sweep_id TEXT PRIMARY KEY,
    data_class TEXT NOT NULL,
    action TEXT,
    dry_run INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    cutoff TEXT,
    scanned INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0,
    expired INTEGER NOT NULL DEFAULT 0,
    skipped_hold INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    detail_json TEXT NOT NULL DEFAULT '{}',
    triggered_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_retention_sweeps_class
    ON v4_retention_sweeps(data_class, started_at);
"""

#: Map data_class -> object_type used in legal-hold rows.
_CLASS_OBJECT_TYPE = {
    "events": "domain_event",
    "web_sources": "web_source",
    "searches": "web_search",
    "memory": "memory_item",
    "exports": "export_artifact",
    "logs": "log_entry",
}

_BULK_LIMIT = 5000  # max rows touched per sweep call (bounded work)


class RetentionService:
    """Retention policy CRUD + sweep engine.

    Parameters
    ----------
    gov_db_path:
        Governance sqlite file (policies/holds/sweep audit). Default
        ``data/v4_gov.sqlite3`` via :meth:`for_data_root`.
    stores:
        Mapping of logical store name -> sqlite path. Recognized keys:
        ``platform`` (events/activity/request_metrics/web tables),
        ``v4`` (secondary ``v4_domain_events``), ``v4_memory``,
        ``sydney_projects``. Missing keys are skipped.
    exports_dir:
        Optional filesystem dir containing export artifact files; expired
        artifacts' files are removed best-effort.
    """

    def __init__(self, gov_db_path: str | Path,
                 stores: Mapping[str, Any] | None = None,
                 exports_dir: str | Path | None = None):
        self.gov_path = Path(gov_db_path)
        self._db = _GovDB(self.gov_path)
        self.stores = {k: Path(v) for k, v in (stores or {}).items() if v}
        self.exports_dir = Path(exports_dir) if exports_dir else None
        with self._db.tx() as conn:
            conn.executescript(_SCHEMA)

    @classmethod
    def for_data_root(cls, data_root: Any,
                      exports_dir: str | Path | None = None) -> RetentionService:
        paths = default_store_paths(data_root)
        stores = {k: v for k, v in paths.items() if k != "gov"}
        if exports_dir is None:
            root = paths["sydney_projects"].parent
            candidate = layout_path(root, "sydney/exports", "sydney_exports")
            exports_dir = candidate if candidate.is_dir() else None
        return cls(paths["gov"], stores=stores, exports_dir=exports_dir)

    # ------------------------------------------------------------------
    # policy CRUD
    # ------------------------------------------------------------------
    def upsert_policy(self, data_class: str, *,
                      retention_days: int | None,
                      action: str = "delete",
                      enabled: bool = True,
                      respect_legal_hold: bool = True,
                      description: str = "") -> dict[str, Any]:
        """Create or replace the retention policy for ``data_class``."""
        cls = _norm_class(data_class)
        if action not in ACTIONS:
            raise GovernanceError(f"action must be one of {ACTIONS}")
        if retention_days is not None and int(retention_days) < 0:
            raise GovernanceError("retention_days must be >= 0 or None")
        now = utcnow_iso()
        with self._db.tx() as conn:
            existing = conn.execute(
                "SELECT created_at FROM v4_retention_policies WHERE data_class=?",
                (cls,)).fetchone()
            conn.execute(
                "INSERT OR REPLACE INTO v4_retention_policies("
                "data_class, retention_days, action, enabled,"
                " respect_legal_hold, description, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (cls, None if retention_days is None else int(retention_days),
                 action, 1 if enabled else 0,
                 1 if respect_legal_hold else 0, str(description)[:500],
                 existing["created_at"] if existing else now, now))
        return self.get_policy(cls)  # type: ignore[return-value]

    def get_policy(self, data_class: str) -> dict[str, Any] | None:
        cls = _norm_class(data_class, required=False)
        with self._db.tx() as conn:
            row = conn.execute(
                "SELECT * FROM v4_retention_policies WHERE data_class=?",
                (cls,)).fetchone()
        return _decode_policy(row) if row else None

    def list_policies(self) -> list[dict[str, Any]]:
        with self._db.tx() as conn:
            rows = conn.execute(
                "SELECT * FROM v4_retention_policies ORDER BY data_class"
            ).fetchall()
        return [_decode_policy(r) for r in rows]

    def delete_policy(self, data_class: str) -> bool:
        cls = _norm_class(data_class, required=False)
        with self._db.tx() as conn:
            cur = conn.execute(
                "DELETE FROM v4_retention_policies WHERE data_class=?", (cls,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # legal hold
    # ------------------------------------------------------------------
    def place_hold(self, object_type: str, object_id: str, *,
                   reason: str = "", held_by: str | None = None) -> dict[str, Any]:
        """Place an explicit, auditable legal hold on an object."""
        otype = str(object_type).strip()
        oid = str(object_id).strip()
        if not otype or not oid:
            raise GovernanceError("object_type and object_id are required")
        hold_id = uuid.uuid4().hex
        with self._db.tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO v4_legal_holds(hold_id, object_type,"
                " object_id, reason, held_by, created_at, released_at,"
                " released_by) VALUES (?,?,?,?,?,?,NULL,NULL)",
                (hold_id, otype, oid, str(reason)[:1000], held_by,
                 utcnow_iso()))
            row = conn.execute(
                "SELECT * FROM v4_legal_holds WHERE object_type=? AND object_id=?"
                " AND released_at IS NULL", (otype, oid)).fetchone()
        return dict(row) if row else {"hold_id": hold_id}

    def release_hold(self, object_type: str, object_id: str, *,
                     released_by: str | None = None) -> int:
        """Release active holds on an object; returns rows released."""
        with self._db.tx() as conn:
            cur = conn.execute(
                "UPDATE v4_legal_holds SET released_at=?, released_by=?"
                " WHERE object_type=? AND object_id=? AND released_at IS NULL",
                (utcnow_iso(), released_by, str(object_type), str(object_id)))
            return cur.rowcount

    def active_holds(self, *, object_type: str | None = None,
                     limit: int = 500) -> list[dict[str, Any]]:
        where, args = ["released_at IS NULL"], []
        if object_type:
            where.append("object_type=?")
            args.append(str(object_type))
        with self._db.tx() as conn:
            rows = conn.execute(
                f"SELECT * FROM v4_legal_holds WHERE {' AND '.join(where)} "  # noqa: S608
                "ORDER BY created_at DESC LIMIT ?",
                args + [max(1, min(int(limit), 1000))]).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # sweep
    # ------------------------------------------------------------------
    def sweep(self, data_class: str | None = None, *,
              dry_run: bool = False, triggered_by: str | None = None,
              now: datetime | None = None) -> dict[str, Any]:
        """Run retention sweeps for one class or all enabled policies.

        Returns per-class result dicts plus a combined summary. Each class
        sweep writes a ``v4_retention_sweeps`` audit row.
        """
        if data_class is not None:
            classes = [_norm_class(data_class)]
        else:
            classes = [p["data_class"] for p in self.list_policies()
                       if p.get("enabled")]
            # Also sweep classes that have stores but no explicit policy?
            # No — retention is opt-in per policy; unlisted classes are kept.
        results = []
        for cls in classes:
            results.append(self._sweep_class(cls, dry_run=dry_run,
                                             triggered_by=triggered_by,
                                             now=now))
        return {
            "dry_run": bool(dry_run),
            "swept_at": utcnow_iso(),
            "classes": results,
            "totals": {
                "scanned": sum(r["scanned"] for r in results),
                "deleted": sum(r["deleted"] for r in results),
                "expired": sum(r["expired"] for r in results),
                "skipped_hold": sum(r["skipped_hold"] for r in results),
                "errors": sum(r["errors"] for r in results),
            },
        }

    def _sweep_class(self, cls: str, *, dry_run: bool,
                     triggered_by: str | None,
                     now: datetime | None) -> dict[str, Any]:
        policy = self.get_policy(cls)
        started = utcnow()
        sweep_id = uuid.uuid4().hex
        base = {
            "sweep_id": sweep_id,
            "data_class": cls,
            "dry_run": bool(dry_run),
            "started_at": started.isoformat(),
        }
        if policy is None:
            result = {**base, "skipped": "no_policy",
                      "scanned": 0, "deleted": 0, "expired": 0,
                      "skipped_hold": 0, "errors": 0}
            self._record_sweep(result, policy=None, triggered_by=triggered_by,
                               finished=utcnow())
            return result
        if not policy.get("enabled"):
            result = {**base, "skipped": "disabled",
                      "scanned": 0, "deleted": 0, "expired": 0,
                      "skipped_hold": 0, "errors": 0}
            self._record_sweep(result, policy=policy, triggered_by=triggered_by,
                               finished=utcnow())
            return result

        retention_days = policy.get("retention_days")
        if retention_days is None:
            result = {**base, "skipped": "keep_forever",
                      "scanned": 0, "deleted": 0, "expired": 0,
                      "skipped_hold": 0, "errors": 0}
            self._record_sweep(result, policy=policy, triggered_by=triggered_by,
                               finished=utcnow())
            return result

        action = policy.get("action") or "delete"
        respect_hold = bool(policy.get("respect_legal_hold", True))
        cutoff_dt = (now or utcnow()) - timedelta(days=int(retention_days))
        cutoff_iso = cutoff_dt.isoformat()
        cutoff_epoch = cutoff_dt.timestamp()
        object_type = _CLASS_OBJECT_TYPE.get(cls, cls)

        held: set[str] = set()
        if respect_hold:
            held = self._held_ids(object_type)

        try:
            stats = self._dispatch_sweep(
                cls, action=action, cutoff_iso=cutoff_iso,
                cutoff_epoch=cutoff_epoch, held_ids=held,
                dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 - record, don't crash worker
            stats = {"scanned": 0, "deleted": 0, "expired": 0,
                     "skipped_hold": 0, "errors": 1,
                     "detail": {"error": str(exc)}}

        finished = utcnow()
        result = {
            **base,
            "action": action,
            "cutoff": cutoff_iso,
            "finished_at": finished.isoformat(),
            **{k: stats.get(k, 0) for k in
               ("scanned", "deleted", "expired", "skipped_hold", "errors")},
            "detail": stats.get("detail") or {},
        }
        self._record_sweep(result, policy=policy, triggered_by=triggered_by,
                           finished=finished)
        return result

    # ---- per-class sweep implementations ------------------------------------
    def _dispatch_sweep(self, cls: str, *, action: str, cutoff_iso: str,
                        cutoff_epoch: float, held_ids: set[str],
                        dry_run: bool) -> dict[str, Any]:
        if cls == "events":
            return self._sweep_events(cutoff_iso, held_ids, action,
                                      dry_run)
        if cls == "web_sources":
            return self._sweep_web_sources(cutoff_iso, held_ids, action,
                                           dry_run)
        if cls == "searches":
            return self._sweep_searches(cutoff_iso, held_ids, action,
                                        dry_run)
        if cls == "memory":
            return self._sweep_memory(cutoff_iso, held_ids, action, dry_run)
        if cls == "exports":
            return self._sweep_exports(cutoff_iso, held_ids, action,
                                       dry_run)
        if cls == "logs":
            return self._sweep_logs(cutoff_epoch, held_ids, action, dry_run)
        raise GovernanceError(f"no sweeper for data class {cls!r}")

    # -- helpers shared by sweepers -------------------------------------------
    def _held_ids(self, object_type: str) -> set[str]:
        with self._db.tx() as conn:
            rows = conn.execute(
                "SELECT object_id FROM v4_legal_holds"
                " WHERE object_type=? AND released_at IS NULL",
                (object_type,)).fetchall()
        return {r["object_id"] for r in rows}

    def _platform_conn(self):
        return open_rw(self.stores.get("platform"))

    # -- events ---------------------------------------------------------------
    def _event_store_paths(self) -> list[Path]:
        paths = []
        for key in ("platform", "v4"):
            p = self.stores.get(key)
            if p and p.is_file():
                paths.append(p)
        return paths

    def _sweep_events(self, cutoff_iso: str, held_ids: set[str],
                      action: str, dry_run: bool) -> dict[str, Any]:
        stats = {"scanned": 0, "deleted": 0, "expired": 0,
                 "skipped_hold": 0, "errors": 0, "detail": {}}
        for path in self._event_store_paths():
            conn = open_rw(path)
            if conn is None or not table_exists(conn, "v4_domain_events"):
                if conn:
                    conn.close()
                continue
            try:
                rows = conn.execute(
                    "SELECT event_id, object_id FROM v4_domain_events"
                    " WHERE occurred_at < ? ORDER BY occurred_at LIMIT ?",
                    (cutoff_iso, _BULK_LIMIT)).fetchall()
                stats["scanned"] += len(rows)
                held_rows = [r for r in rows
                             if r["object_id"] in held_ids]
                stats["skipped_hold"] += len(held_rows)
                doomed = [r["event_id"] for r in rows
                          if r["object_id"] not in held_ids]
                if dry_run:
                    stats["deleted"] += len(doomed)
                    continue
                if doomed:
                    marks = ",".join("?" * len(doomed))
                    cur = conn.execute(
                        f"DELETE FROM v4_domain_events WHERE event_id IN ({marks})",  # noqa: S608
                        doomed)
                    stats["deleted"] += cur.rowcount
                conn.commit()
            except Exception as exc:  # noqa: BLE001
                stats["errors"] += 1
                stats["detail"].setdefault("errors", []).append(
                    {"store": str(path), "error": str(exc)})
            finally:
                conn.close()
        return stats

    # -- web sources ----------------------------------------------------------
    def _sweep_web_sources(self, cutoff_iso: str, held_ids: set[str],
                           action: str, dry_run: bool) -> dict[str, Any]:
        stats = {"scanned": 0, "deleted": 0, "expired": 0,
                 "skipped_hold": 0, "errors": 0, "detail": {}}
        conn = self._platform_conn()
        if conn is None or not table_exists(conn, "v4_web_sources"):
            if conn:
                conn.close()
            return stats
        try:
            rows = conn.execute(
                "SELECT id, lifecycle FROM v4_web_sources"
                " WHERE created_at < ? AND lifecycle NOT IN"
                " ('legal_hold','pending_deletion','deleted')"
                " ORDER BY created_at LIMIT ?",
                (cutoff_iso, _BULK_LIMIT)).fetchall()
            stats["scanned"] += len(rows)
            held_rows = [r for r in rows if r["id"] in held_ids]
            stats["skipped_hold"] += len(held_rows)
            todo = [r for r in rows if r["id"] not in held_ids]
            if dry_run:
                stats["deleted" if action == "delete" else "expired"] += len(todo)
            elif action == "delete":
                ids = [r["id"] for r in todo]
                if ids:
                    marks = ",".join("?" * len(ids))
                    # claim links reference sources; remove links first.
                    for tbl, col in (("v4_web_claim_links", "web_source_id"),):
                        if table_exists(conn, tbl):
                            conn.execute(
                                f"DELETE FROM {tbl} WHERE {col} IN ({marks})",  # noqa: S608
                                ids)
                    cur = conn.execute(
                        f"DELETE FROM v4_web_sources WHERE id IN ({marks})",  # noqa: S608
                        ids)
                    stats["deleted"] += cur.rowcount
                conn.commit()
            else:  # expire -> pending_deletion lifecycle
                ids = [r["id"] for r in todo]
                if ids:
                    marks = ",".join("?" * len(ids))
                    cur = conn.execute(
                        "UPDATE v4_web_sources SET lifecycle='pending_deletion',"
                        " updated_at=? WHERE id IN (" + marks + ")",  # noqa: S608
                        [utcnow_iso(), *ids])
                    stats["expired"] += cur.rowcount
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            stats["detail"]["error"] = str(exc)
        finally:
            conn.close()
        return stats

    # -- searches -------------------------------------------------------------
    def _sweep_searches(self, cutoff_iso: str, held_ids: set[str],
                        action: str, dry_run: bool) -> dict[str, Any]:
        stats = {"scanned": 0, "deleted": 0, "expired": 0,
                 "skipped_hold": 0, "errors": 0, "detail": {}}
        conn = self._platform_conn()
        if conn is None or not table_exists(conn, "v4_web_searches"):
            if conn:
                conn.close()
            return stats
        try:
            rows = conn.execute(
                "SELECT id, status FROM v4_web_searches"
                " WHERE created_at < ? AND status != 'expired'"
                " ORDER BY created_at LIMIT ?",
                (cutoff_iso, _BULK_LIMIT)).fetchall()
            stats["scanned"] += len(rows)
            held_rows = [r for r in rows if r["id"] in held_ids]
            stats["skipped_hold"] += len(held_rows)
            todo = [r for r in rows if r["id"] not in held_ids]
            if dry_run:
                stats["deleted" if action == "delete" else "expired"] += len(todo)
            elif action == "delete":
                ids = [r["id"] for r in todo]
                if ids:
                    marks = ",".join("?" * len(ids))
                    if table_exists(conn, "v4_web_claim_links"):
                        conn.execute(
                            f"DELETE FROM v4_web_claim_links WHERE web_search_id IN ({marks})",  # noqa: S608
                            ids)
                    cur = conn.execute(
                        f"DELETE FROM v4_web_searches WHERE id IN ({marks})",  # noqa: S608
                        ids)
                    stats["deleted"] += cur.rowcount
                conn.commit()
            else:
                ids = [r["id"] for r in todo]
                if ids:
                    marks = ",".join("?" * len(ids))
                    cur = conn.execute(
                        "UPDATE v4_web_searches SET status='expired',"
                        " completed_at=? WHERE id IN (" + marks + ")",  # noqa: S608
                        [utcnow_iso(), *ids])
                    stats["expired"] += cur.rowcount
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            stats["detail"]["error"] = str(exc)
        finally:
            conn.close()
        return stats

    # -- memory ---------------------------------------------------------------
    def _sweep_memory(self, cutoff_iso: str, held_ids: set[str],
                      action: str, dry_run: bool) -> dict[str, Any]:
        stats = {"scanned": 0, "deleted": 0, "expired": 0,
                 "skipped_hold": 0, "errors": 0, "detail": {}}
        path = self.stores.get("v4_memory")
        conn = open_rw(path) if path else None
        if conn is None or not table_exists(conn, "memory_items"):
            if conn:
                conn.close()
            return stats
        try:
            # Sweep items past retention OR already past their own expires_at.
            rows = conn.execute(
                "SELECT memory_id, expires_at, review_status FROM memory_items"
                " WHERE (created_at < ? OR (expires_at IS NOT NULL"
                " AND expires_at < ?))"
                " AND review_status != 'expired'"
                " ORDER BY created_at LIMIT ?",
                (cutoff_iso, utcnow_iso(), _BULK_LIMIT)).fetchall()
            stats["scanned"] += len(rows)
            held_rows = [r for r in rows if r["memory_id"] in held_ids]
            stats["skipped_hold"] += len(held_rows)
            todo = [r for r in rows if r["memory_id"] not in held_ids]
            if dry_run:
                stats["deleted" if action == "delete" else "expired"] += len(todo)
            elif action == "delete":
                ids = [r["memory_id"] for r in todo]
                if ids:
                    marks = ",".join("?" * len(ids))
                    for tbl in ("memory_revisions", "memory_audit"):
                        if table_exists(conn, tbl):
                            conn.execute(
                                f"DELETE FROM {tbl} WHERE memory_id IN ({marks})",  # noqa: S608
                                ids)
                    cur = conn.execute(
                        f"DELETE FROM memory_items WHERE memory_id IN ({marks})",  # noqa: S608
                        ids)
                    stats["deleted"] += cur.rowcount
                conn.commit()
            else:
                ids = [r["memory_id"] for r in todo]
                if ids:
                    marks = ",".join("?" * len(ids))
                    cur = conn.execute(
                        "UPDATE memory_items SET review_status='expired',"
                        " updated_at=? WHERE memory_id IN (" + marks + ")",  # noqa: S608
                        [utcnow_iso(), *ids])
                    stats["expired"] += cur.rowcount
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            stats["detail"]["error"] = str(exc)
        finally:
            conn.close()
        return stats

    # -- exports --------------------------------------------------------------
    def _sweep_exports(self, cutoff_iso: str, held_ids: set[str],
                       action: str, dry_run: bool) -> dict[str, Any]:
        stats = {"scanned": 0, "deleted": 0, "expired": 0,
                 "skipped_hold": 0, "errors": 0, "detail": {}}
        path = self.stores.get("sydney_projects")
        conn = open_rw(path) if path else None
        if conn is None or not table_exists(conn, "sydney_export_artifacts"):
            if conn:
                conn.close()
            return stats
        try:
            # Artifacts already carry expires_at (7d TTL); retention_days adds
            # an upper bound on created_at age. Sweep whichever trips first.
            rows = conn.execute(
                "SELECT id, path, expires_at, created_at FROM"
                " sydney_export_artifacts WHERE status != 'deleted'"
                " AND (created_at < ? OR expires_at < ?)"
                " ORDER BY created_at LIMIT ?",
                (cutoff_iso, utcnow_iso(), _BULK_LIMIT)).fetchall()
            stats["scanned"] += len(rows)
            held_rows = [r for r in rows if r["id"] in held_ids]
            stats["skipped_hold"] += len(held_rows)
            todo = [r for r in rows if r["id"] not in held_ids]
            if dry_run:
                stats["deleted" if action == "delete" else "expired"] += len(todo)
            elif action == "delete":
                ids = [r["id"] for r in todo]
                if ids:
                    marks = ",".join("?" * len(ids))
                    cur = conn.execute(
                        "UPDATE sydney_export_artifacts SET status='deleted'"
                        " WHERE id IN (" + marks + ")",  # noqa: S608
                        ids)
                    stats["deleted"] += cur.rowcount
                    # best-effort file removal
                    removed = 0
                    for r in todo:
                        fpath = _safe_artifact_path(r["path"], self.exports_dir)
                        if fpath is not None:
                            try:
                                fpath.unlink(missing_ok=True)
                                removed += 1
                            except OSError:
                                pass
                    stats["detail"]["files_removed"] = removed
                conn.commit()
            else:  # expire -> keep row, mark expired via status
                ids = [r["id"] for r in todo]
                if ids:
                    marks = ",".join("?" * len(ids))
                    cur = conn.execute(
                        "UPDATE sydney_export_artifacts SET status='expired'"
                        " WHERE id IN (" + marks + ")",  # noqa: S608
                        ids)
                    stats["expired"] += cur.rowcount
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            stats["detail"]["error"] = str(exc)
        finally:
            conn.close()
        return stats

    # -- logs -----------------------------------------------------------------
    def _sweep_logs(self, cutoff_epoch: float, held_ids: set[str],
                    action: str, dry_run: bool) -> dict[str, Any]:
        stats = {"scanned": 0, "deleted": 0, "expired": 0,
                 "skipped_hold": 0, "errors": 0, "detail": {}}
        conn = self._platform_conn()
        if conn is None:
            return stats
        try:
            for table, id_col in (("activity_log", "id"),
                                  ("request_metrics", "id")):
                if not table_exists(conn, table):
                    continue
                rows = conn.execute(
                    f"SELECT {id_col} AS rid FROM {table}"  # noqa: S608 - fixed
                    " WHERE ts < ? ORDER BY ts LIMIT ?",
                    (cutoff_epoch, _BULK_LIMIT)).fetchall()
                stats["scanned"] += len(rows)
                ids = [r["rid"] for r in rows
                       if str(r["rid"]) not in held_ids]
                stats["skipped_hold"] += len(rows) - len(ids)
                if dry_run:
                    stats["deleted"] += len(ids)
                    continue
                if ids:
                    marks = ",".join("?" * len(ids))
                    cur = conn.execute(
                        f"DELETE FROM {table} WHERE {id_col} IN ({marks})",  # noqa: S608
                        ids)
                    stats["deleted"] += cur.rowcount
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            stats["detail"]["error"] = str(exc)
        finally:
            conn.close()
        return stats

    # ------------------------------------------------------------------
    # sweep audit + job contract
    # ------------------------------------------------------------------
    def _record_sweep(self, result: Mapping[str, Any], *,
                      policy: Mapping[str, Any] | None,
                      triggered_by: str | None,
                      finished: datetime) -> None:
        with self._db.tx() as conn:
            conn.execute(
                "INSERT INTO v4_retention_sweeps("
                "sweep_id, data_class, action, dry_run, started_at,"
                " finished_at, cutoff, scanned, deleted, expired,"
                " skipped_hold, errors, detail_json, triggered_by)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (result["sweep_id"], result["data_class"],
                 result.get("action") or (policy or {}).get("action"),
                 1 if result.get("dry_run") else 0,
                 result.get("started_at") or utcnow_iso(),
                 finished.isoformat(),
                 result.get("cutoff"),
                 int(result.get("scanned", 0)),
                 int(result.get("deleted", 0)),
                 int(result.get("expired", 0)),
                 int(result.get("skipped_hold", 0)),
                 int(result.get("errors", 0)),
                 dumps(result.get("detail") or {}),
                 triggered_by))

    def sweep_history(self, *, data_class: str | None = None,
                      limit: int = 100) -> list[dict[str, Any]]:
        """Recent sweep audit rows, newest first."""
        where, args = [], []
        if data_class:
            where.append("data_class=?")
            args.append(_norm_class(data_class, required=False))
        sql = "SELECT * FROM v4_retention_sweeps"
        if where:
            sql += " WHERE " + " AND ".join(where)  # noqa: S608
        sql += " ORDER BY started_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 500)))
        with self._db.tx() as conn:
            rows = conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = loads(d.pop("detail_json", None), {})
            d["dry_run"] = bool(d.get("dry_run"))
            out.append(d)
        return out

    # -- job contract ---------------------------------------------------------
    def handle_job(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Job handler for ``v4.retention_sweep``.

        Payload: ``{"class": <data_class|null>, "dry_run": bool,
        "triggered_by": str}``. ``class`` may be a single class or a list.
        """
        if not isinstance(payload, Mapping):
            raise GovernanceError("retention sweep payload must be a mapping")
        cls = payload.get("class", payload.get("data_class"))
        dry_run = bool(payload.get("dry_run", False))
        triggered_by = payload.get("triggered_by") or payload.get("actor")
        if isinstance(cls, (list, tuple)):
            classes = [_norm_class(c) for c in cls]
        elif cls:
            classes = [_norm_class(cls)]
        else:
            classes = None
        if classes is None:
            return self.sweep(dry_run=dry_run, triggered_by=triggered_by)
        out = []
        for c in classes:
            out.append(self._sweep_class(
                c, dry_run=dry_run, triggered_by=triggered_by, now=None))
        return {"job": JOB_KIND, "dry_run": dry_run,
                "classes": out,
                "totals": {
                    "scanned": sum(r.get("scanned", 0) for r in out),
                    "deleted": sum(r.get("deleted", 0) for r in out),
                    "expired": sum(r.get("expired", 0) for r in out),
                    "skipped_hold": sum(r.get("skipped_hold", 0) for r in out),
                    "errors": sum(r.get("errors", 0) for r in out),
                }}

    def make_job_handler(self) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
        """Return a ``sydney.jobs_runtime``-compatible handler closure."""
        def _handler(payload: Mapping[str, Any]) -> dict[str, Any]:
            return self.handle_job(payload)
        return _handler

    @staticmethod
    def job_kind() -> str:
        return JOB_KIND

    # ------------------------------------------------------------------
    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> RetentionService:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def _norm_class(value: Any, *, required: bool = True) -> str:
    text = str(value or "").strip()
    if not text and not required:
        return ""
    if text not in DATA_CLASSES:
        raise GovernanceError(
            f"unknown retention class {value!r}; expected one of {DATA_CLASSES}")
    return text


def _decode_policy(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["enabled"] = bool(d.get("enabled"))
    d["respect_legal_hold"] = bool(d.get("respect_legal_hold"))
    return d


def _safe_artifact_path(raw: Any, exports_dir: Path | None) -> Path | None:
    """Resolve an artifact file path, refusing escapes outside exports_dir."""
    if not raw:
        return None
    p = Path(str(raw))
    if not p.is_absolute() and exports_dir is not None:
        p = exports_dir / p
    try:
        resolved = p.resolve()
    except OSError:
        return None
    if exports_dir is not None:
        try:
            resolved.relative_to(exports_dir.resolve())
        except ValueError:
            return None
    return resolved if resolved.is_file() else resolved


__all__ = [
    "RetentionService",
    "JOB_KIND",
    "DATA_CLASSES",
    "ACTIONS",
]
