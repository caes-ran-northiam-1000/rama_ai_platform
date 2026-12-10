"""Workspace bundle import — ``import_bundle``.

Restores a bundle produced by :func:`bundle.export_workspace_bundle` into
target stores, preserving stable IDs, foreign-key links and version columns
where possible.

Pipeline:

1. ``verify.verify_bundle`` — manifest shape, per-section checksums and the
   bundle ``content_hash`` must all pass (``strict_verify=False`` downgrades
   content errors to warnings for trusted internal callers).
2. Schema ensure — best-effort ``CREATE TABLE IF NOT EXISTS`` from the v4
   sibling modules so a fresh store can accept the bundle.
3. Plan — for every section (in :data:`bundle.IMPORT_ORDER`) pick the first
   target store that has the table, intersect row columns with the target
   schema, rewrite ``tenant_id``/``workspace_id`` scope columns to the target
   scope, and resolve pk collisions per ``conflict`` policy:

   - ``skip``      — leave the existing row, keep the original id (links to
                     it remain valid).
   - ``overwrite`` — delete the existing row and insert the bundle row.
   - ``rename``    — mint a deterministic ``<old>~<hash>`` id so both
                     versions coexist; bundle-internal references are
                     rewritten through ``id_map``. ``agent_manifests`` never
                     renames (registry semantics) — collisions fall back to
                     ``skip``.

4. Reference rewrite — every spec in ``bundle.references`` rewrites
   foreign-key columns after remapping, so links survive renames. Links that
   point outside the bundle are left untouched (they may resolve against
   pre-existing target rows).
5. Insert — grouped per store, single commit per store.
6. Audit — one ``v4_domain_events`` row
   (``event_type="v4.portability.import"``) summarising the run.

Returns a report dict::

    {"ok", "conflict", "tenant_id", "workspace_id", "content_hash",
     "id_map": {section: {"<orig pk>": [<new pk values>] }},
     "counts": {section: {"inserted","skipped","overwritten","renamed",
                          "errors"}},
     "dropped_columns": {section: [cols]},
     "skipped_sections": [...], "errors": [...], "warnings": [...],
     "audit_event_id": str|None}
"""
from __future__ import annotations

import hashlib
import importlib
import json
import sqlite3
from typing import Any
from collections.abc import Mapping

from . import _common as C
from . import bundle as B
from . import verify as V

__all__ = ["import_bundle", "CONFLICT_POLICIES", "ensure_schemas",
           "SECTION_SPECS", "SECTION_PK_CANDIDATES", "DENIED_TABLES"]

CONFLICT_POLICIES = ("skip", "overwrite", "rename")

#: Sections whose pk is a versioned-registry identity — rename is refused.
NO_RENAME_SECTIONS = frozenset({"agent_manifests"})


# ---------------------------------------------------------------------------
# import allowlist (authz hardening — F1)
# ---------------------------------------------------------------------------
#
# Every writable target is pinned to the canonical section plan exported by
# :mod:`.bundle`. A bundle section whose ``table``/``pk``/``stores`` deviate
# from this mapping is rejected *before* any row is read, deleted or inserted
# — otherwise an attacker-controlled bundle could aim a section at platform
# tables (``api_keys``, ``model_profiles``, ``request_metrics``,
# ``activity_log``, ``eval_runs``, ``sessions``, ``users`` …) and forge
# credentials or trigger code execution on restart.

#: Tables that must NEVER be written by a workspace import, even if a
#: section spec were ever mis-declared. Belt-and-suspenders on top of the
#: per-section table equality check below.
DENIED_TABLES = frozenset({
    "api_keys", "model_profiles", "request_metrics", "activity_log",
    "eval_runs", "sessions", "users", "accounts", "principals",
    "credentials", "secrets",
})


def _build_section_specs() -> dict[str, dict[str, Any]]:
    """section name -> {"table", "stores"} mirroring ``bundle.py``'s plan."""
    specs: dict[str, dict[str, Any]] = {}
    for group in (B.SCOPE_SECTIONS, B.DEPENDENT_SECTIONS, B.OPTIONAL_SECTIONS):
        for name, table, stores in group:
            specs[name] = {"table": table, "stores": frozenset(stores)}
    return specs


SECTION_SPECS: dict[str, dict[str, Any]] = _build_section_specs()

#: Acceptable pk column tuples per section. Export derives ``pk`` from the
#: first store's ``PRAGMA table_info`` pk (falling back to id-like columns),
#: so a small set of schema variants is legitimate — e.g. ``v4_agent_runs``
#: is ``run_id`` in the v4 service store but ``id`` in ``platform_db``, and
#: ``v4_agent_manifests`` is ``id`` on platform but ``(agent_id, version)``
#: in the OWIS variant. Anything else (e.g. ``tenant_id`` as pk, which would
#: let ``overwrite`` delete every row of a tenant) is rejected.
SECTION_PK_CANDIDATES: dict[str, frozenset[tuple[str, ...]]] = {
    "missions": frozenset({("id",)}),
    "claims": frozenset({("id",)}),
    "web_sources": frozenset({("id",)}),
    "web_searches": frozenset({("id",)}),
    "saved_searches": frozenset({("id",)}),
    "memory_items": frozenset({("memory_id",)}),
    "memory_revisions": frozenset({("revision_id",)}),
    "memory_audit": frozenset({("audit_id",)}),
    "agent_runs": frozenset({("run_id",), ("id",)}),
    "agent_manifests": frozenset({("id",), ("agent_id", "version")}),
    "agent_policy_decisions": frozenset({("id",)}),
    "approvals": frozenset({("id",)}),
    "evidence_links": frozenset({("id",)}),
    "web_claim_links": frozenset({("id",)}),
    "sources": frozenset({("id",)}),
    "source_versions": frozenset({("id",)}),
    "search_history_meta": frozenset({("search_id",)}),
    "events": frozenset({("event_id",)}),
}

# Sanity: no canonical spec may ever target a denied table.
for _spec in SECTION_SPECS.values():
    assert _spec["table"] not in DENIED_TABLES, _spec


def _validate_sections_security(bundle: Mapping[str, Any]) -> None:
    """Reject bundles whose sections deviate from the canonical plan.

    Raises :class:`C.PortabilityError` (mapped to HTTP 400) on the first
    violation. Runs before verification *and* before any planning/deletes so
    a tampered bundle fails closed even under ``strict_verify=False``.
    Sections absent from ``IMPORT_ORDER`` are ignored by the importer and
    need no check here.
    """
    sections = bundle.get("sections")
    if not isinstance(sections, Mapping):
        return  # verify_bundle reports the malformed envelope
    for name in B.IMPORT_ORDER:
        sec = sections.get(name)
        if sec is None:
            continue
        if not isinstance(sec, Mapping):
            continue  # malformed section — skipped later with a warning
        spec = SECTION_SPECS.get(name)
        if spec is None:  # pragma: no cover - IMPORT_ORDER is spec-complete
            raise C.PortabilityError(
                f"section {name!r} has no canonical import spec")

        table = sec.get("table")
        if table != spec["table"]:
            raise C.PortabilityError(
                f"section {name!r}: table {table!r} is not allowed "
                f"(expected {spec['table']!r})")
        if table in DENIED_TABLES:
            raise C.PortabilityError(
                f"section {name!r}: table {table!r} is denied")

        pk = sec.get("pk")
        pk_tuple = tuple(pk) if isinstance(pk, (list, tuple)) else ()
        if pk_tuple not in SECTION_PK_CANDIDATES.get(name, frozenset()):
            raise C.PortabilityError(
                f"section {name!r}: pk {list(pk_tuple)!r} is not an "
                "allowed primary-key shape for this section")

        allowed_stores = spec["stores"]
        stores = sec.get("stores")
        if stores is not None:
            if (not isinstance(stores, (list, tuple)) or not stores
                    or any(not isinstance(s, str) or s not in allowed_stores
                           for s in stores)):
                raise C.PortabilityError(
                    f"section {name!r}: stores {stores!r} deviate from the "
                    f"canonical set {sorted(allowed_stores)!r}")
        store = sec.get("store")
        if store is not None and store not in allowed_stores:
            raise C.PortabilityError(
                f"section {name!r}: store {store!r} is not an allowed "
                f"target for this section")


# ---------------------------------------------------------------------------
# schema ensure (best-effort, additive only)
# ---------------------------------------------------------------------------

def _exec_schema(conn: sqlite3.Connection, module_name: str,
                 attr: str) -> bool:
    try:
        mod = importlib.import_module(module_name)
        ddl = getattr(mod, attr, None)
        if ddl:
            conn.executescript(ddl)
            return True
    except Exception:  # noqa: BLE001 - ensure is best-effort
        return False
    return False


def _ensure_events_extras(conn: sqlite3.Connection) -> None:
    """Mirror ``events.store`` additive columns on ``v4_domain_events``."""
    try:
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(v4_domain_events)")}
    except sqlite3.Error:
        return
    for col, ddl in (("causation_id", "TEXT"), ("workspace_id", "TEXT"),
                     ("scope_json", "TEXT")):
        if col not in cols:
            try:
                conn.execute(
                    f"ALTER TABLE v4_domain_events ADD COLUMN {col} {ddl}")
            except sqlite3.Error:
                pass


def ensure_schemas(stores: C.StoreSet) -> dict[str, list[str]]:
    """Best-effort schema creation per store. Returns notes per store."""
    notes: dict[str, list[str]] = {}
    for name, store in stores.items():
        conn = store.conn
        if conn is None:
            continue
        applied: list[str] = []
        try:
            if name == "v4":
                if _exec_schema(conn, "rama_server.v4.missions._common",
                                "DDL"):
                    applied.append("missions._common.DDL")
                if _exec_schema(conn, "rama_server.v4.agents.manifest",
                                "_SCHEMA"):
                    applied.append("agents.manifest._SCHEMA")
                if _exec_schema(conn, "rama_server.v4.agents.runtime",
                                "_RUN_SCHEMA"):
                    applied.append("agents.runtime._RUN_SCHEMA")
                _ensure_events_extras(conn)
            elif name == "memory":
                if _exec_schema(conn, "rama_server.v4.memory.service",
                                "_SCHEMA"):
                    applied.append("memory.service._SCHEMA")
                if _exec_schema(conn, "rama_server.v4.memory.decisions",
                                "_SCHEMA"):
                    applied.append("memory.decisions._SCHEMA")
            elif name == "web":
                if _exec_schema(conn, "rama_server.v4.owis.registry",
                                "_SCHEMA"):
                    applied.append("owis.registry._SCHEMA")
            elif name == "evidence":
                if _exec_schema(conn, "rama_server.v4.owis.evidence",
                                "_SCHEMA"):
                    applied.append("owis.evidence._SCHEMA")
            elif name == "platform":
                try:
                    import rama_server.platform_db as pdb
                    if getattr(pdb, "_V4_SCHEMA", None):
                        conn.executescript(pdb._V4_SCHEMA)
                        applied.append("platform_db._V4_SCHEMA")
                except Exception:  # noqa: BLE001
                    pass
                if _exec_schema(conn, "rama_server.v4.owis.history",
                                "_OWN_SCHEMA"):
                    applied.append("owis.history._OWN_SCHEMA")
            conn.commit()
        except sqlite3.Error:
            pass
        if applied:
            notes[name] = applied
    return notes


# ---------------------------------------------------------------------------
# row helpers
# ---------------------------------------------------------------------------

def _pk_key(pk: tuple[str, ...], row: Mapping[str, Any]) -> tuple[Any, ...]:
    return tuple(row.get(c) for c in pk)


def _pk_str(key: tuple[Any, ...]) -> str:
    return "\x1f".join(str(v) for v in key)


def _where_pk(pk: tuple[str, ...]) -> str:
    return " AND ".join(f'"{c}" = ?' for c in pk)


def _fetch_by_pk(conn: sqlite3.Connection, table: str,
                 pk: tuple[str, ...], key: tuple[Any, ...]) -> bool:
    try:
        row = conn.execute(
            f"SELECT 1 FROM {table} WHERE {_where_pk(pk)} LIMIT 1",
            tuple(key)).fetchone()
        return row is not None
    except sqlite3.Error:
        return False


def _delete_by_pk(conn: sqlite3.Connection, table: str,
                  pk: tuple[str, ...], key: tuple[Any, ...]) -> None:
    conn.execute(f"DELETE FROM {table} WHERE {_where_pk(pk)}", tuple(key))


def _insert_row(conn: sqlite3.Connection, table: str,
                cols: Mapping[str, int], row: Mapping[str, Any]) -> None:
    use = {k: C._dejsonable(v) for k, v in row.items() if k in cols}
    names = list(use)
    marks = ",".join("?" for _ in names)
    conn.execute(
        f"INSERT INTO {table} "
        f"({', '.join(chr(34) + n + chr(34) for n in names)}) "
        f"VALUES ({marks})",
        [use[n] for n in names])


def _rename_value(old: Any, section: str, store: str,
                  tenant_id: str, workspace_id: str) -> Any:
    """Deterministic rename seed: ``<old>~<hash>`` (uniquified by caller)."""
    base = str(old)
    digest = hashlib.sha256(
        f"{tenant_id}|{workspace_id}|{section}|{store}|{base}"
        .encode()).hexdigest()[:10]
    return f"{base}~{digest}"


# ---------------------------------------------------------------------------
# import
# ---------------------------------------------------------------------------

def import_bundle(
    bundle: Mapping[str, Any] | str,
    dbs: Mapping[str, Any] | None,
    *,
    tenant_id: str | None = None,
    workspace_id: str | None = None,
    conflict: str = "skip",
    actor: str | Mapping[str, Any] | None = None,
    audit: bool = True,
    strict_verify: bool = True,
) -> dict[str, Any]:
    """Import ``bundle`` into the stores named by ``dbs``.

    ``tenant_id``/``workspace_id`` default to the bundle's source scope;
    scope columns in every row are rewritten to the target values so a
    bundle can move between tenants/workspaces. ``conflict`` is one of
    ``skip`` | ``overwrite`` | ``rename``.
    """
    if conflict not in CONFLICT_POLICIES:
        raise C.PortabilityError(
            f"conflict must be one of {CONFLICT_POLICIES}, got {conflict!r}")

    if isinstance(bundle, str):
        bundle = B.bundle_from_json(bundle)

    # -- 0. section allowlist ---------------------------------------------------
    # Security gate: runs before verify so a tampered bundle is rejected even
    # when strict_verify would merely downgrade the content-hash failure to a
    # warning, and before any planning DELETEs can touch target tables.
    _validate_sections_security(bundle)

    report: dict[str, Any] = {
        "ok": False, "conflict": conflict, "actor": actor,
        "counts": {}, "id_map": {}, "dropped_columns": {},
        "skipped_sections": [], "errors": [], "warnings": [],
        "audit_event_id": None,
    }

    # -- 1. verify -------------------------------------------------------------
    vreport = V.verify_bundle(bundle)
    report["verify"] = {k: vreport[k] for k in
                        ("ok", "content_hash_ok", "errors", "warnings")}
    report["warnings"].extend(f"verify: {w}" for w in vreport["warnings"])
    if strict_verify and not vreport["ok"]:
        report["errors"].extend(vreport["errors"])
        return report
    report["warnings"].extend(f"verify: {e}" for e in vreport["errors"])

    source = bundle.get("source") or {}
    target_tenant = tenant_id or source.get("tenant_id")
    target_ws = workspace_id or source.get("workspace_id")
    if not target_tenant or not target_ws:
        raise C.PortabilityError("target tenant_id/workspace_id required")
    report["tenant_id"] = target_tenant
    report["workspace_id"] = target_ws
    report["content_hash"] = bundle.get("content_hash")

    sections = bundle.get("sections") or {}
    if not isinstance(sections, Mapping):
        report["errors"].append("bundle sections missing")
        return report

    # -- 2. stores + schemas -----------------------------------------------------
    stores = C.open_stores(dbs)
    ensure_notes = ensure_schemas(stores)
    if ensure_notes:
        report["schema_ensure"] = ensure_notes

    # -- 3. plan ------------------------------------------------------------------
    # planned[section] = {"store","table","pk","entries","orig_by_key"}
    planned: dict[str, dict[str, Any]] = {}

    for name in B.IMPORT_ORDER:
        sec = sections.get(name)
        if sec is None:
            continue
        if not isinstance(sec, Mapping):
            report["skipped_sections"].append(name)
            continue
        table = sec.get("table")
        pk = tuple(sec.get("pk") or ())
        rows = sec.get("rows") or []
        if not table or not pk or not isinstance(rows, list):
            report["skipped_sections"].append(name)
            report["warnings"].append(f"{name}: malformed section skipped")
            continue

        # target store: first preferred store having the table, else any.
        prefs = [p for p in (sec.get("stores") or [sec.get("store")]) if p]
        store = None
        cols: dict[str, int] = {}
        candidates = [stores.get(p) for p in prefs]
        candidates += [s for n, s in stores.items()
                       if all(s.name != (c.name if c else None)
                              for c in candidates)]
        for cand in candidates:
            if cand is not None and cand.has_table(table):
                store = cand
                cols = cand.columns(table)
                break
        if store is None or not cols:
            report["skipped_sections"].append(name)
            report["warnings"].append(
                f"{name}: no target store has table {table!r}")
            continue

        # pk must exist in the target schema.
        target_pk = tuple(c for c in pk if c in cols) or store.pk_columns(table)
        target_pk = tuple(c for c in target_pk if c in cols)
        if not target_pk:
            report["skipped_sections"].append(name)
            report["warnings"].append(
                f"{name}: pk columns {pk} missing in target {table}")
            continue

        counts = {"inserted": 0, "skipped": 0, "overwritten": 0,
                  "renamed": 0, "errors": 0}
        report["counts"][name] = counts
        dropped = sorted({c for r in rows if isinstance(r, Mapping)
                          for c in r} - set(cols))
        if dropped:
            report["dropped_columns"][name] = dropped

        entries: list[dict[str, Any]] = []
        orig_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
        batch_keys: set[tuple[Any, ...]] = set()
        conn = store.conn
        assert conn is not None

        for row in rows:
            if not isinstance(row, Mapping):
                counts["errors"] += 1
                continue
            orig_row = {str(k): C._dejsonable(v) for k, v in row.items()}
            orig_key = _pk_key(target_pk, orig_row)
            if any(v is None for v in orig_key):
                counts["errors"] += 1
                report["errors"].append(
                    f"{name}: row missing pk {target_pk}")
                continue
            orig_by_key[orig_key] = orig_row

            new_row = dict(orig_row)
            # scope rewrite to target tenant/workspace
            if "tenant_id" in cols:
                new_row["tenant_id"] = target_tenant
            if "workspace_id" in cols:
                new_row["workspace_id"] = target_ws
            new_row = {k: v for k, v in new_row.items() if k in cols}

            exists = _fetch_by_pk(conn, table, target_pk, orig_key)
            action = "inserted"
            final_key = orig_key
            if exists:
                eff = conflict
                if eff == "rename" and name in NO_RENAME_SECTIONS:
                    eff = "skip"
                    report["warnings"].append(
                        f"{name}: rename not supported for this section; "
                        "fell back to skip")
                if eff == "skip":
                    action = "skipped"
                elif eff == "overwrite":
                    _delete_by_pk(conn, table, target_pk, orig_key)
                    action = "overwritten"
                else:  # rename
                    new_vals = list(orig_key)
                    col = target_pk[0]
                    base = _rename_value(orig_key[0], name, store.name,
                                         target_tenant, target_ws)
                    candidate = base
                    n = 0
                    while (_fetch_by_pk(
                            conn, table, target_pk,
                            tuple([candidate] + list(orig_key[1:])))
                           or (tuple([candidate] + list(orig_key[1:]))
                               in batch_keys)):
                        n += 1
                        candidate = f"{base}~{n}"
                        if n > 50:
                            break
                    new_vals[0] = candidate
                    new_row[col] = candidate
                    final_key = tuple(new_vals)
                    batch_keys.add(final_key)
                    action = "renamed"
            else:
                batch_keys.add(orig_key)

            counts[action] += 1
            entries.append({
                "action": action, "store": store.name, "table": table,
                "pk": list(target_pk), "orig_key": orig_key,
                "final_key": final_key, "orig_row": orig_row,
                "new_row": new_row,
            })

        planned[name] = {
            "store": store.name, "table": table, "pk": list(target_pk),
            "entries": entries, "orig_by_key": orig_by_key,
        }
        # id_map: orig pk -> final pk (identity for skip/overwrite)
        id_map_sec: dict[str, list[Any]] = {}
        for e in entries:
            id_map_sec[_pk_str(e["orig_key"])] = list(e["final_key"])
        report["id_map"][name] = id_map_sec

    # -- 4. reference rewrite -----------------------------------------------------
    _rewrite_references(bundle, planned, report)

    # -- 5. insert -----------------------------------------------------------------
    for name, plan in planned.items():
        store = stores.get(plan["store"])
        if store is None or store.conn is None:
            continue
        conn = store.conn
        cols = store.columns(plan["table"])
        for e in plan["entries"]:
            if e["action"] == "skipped":
                continue
            try:
                _insert_row(conn, plan["table"], cols, e["new_row"])
            except sqlite3.Error as exc:
                report["counts"][name]["errors"] += 1
                report["errors"].append(f"{name}: insert failed: {exc}")
        try:
            conn.commit()
        except sqlite3.Error as exc:
            report["errors"].append(f"{plan['store']}: commit failed: {exc}")

    # -- 6. audit event --------------------------------------------------------------
    if audit:
        report["audit_event_id"] = _write_audit_event(
            stores, target_tenant, target_ws, bundle, report)

    stores.close_all()
    report["ok"] = not report["errors"]
    return report


def _rewrite_references(bundle: Mapping[str, Any],
                        planned: Mapping[str, Mapping[str, Any]],
                        report: dict[str, Any]) -> None:
    """Rewrite foreign-key columns in planned rows after id remapping.

    For each reference spec, index the *target* section by the tuple of its
    original ``to_columns`` values -> final pk tuple, then rewrite matching
    ``from_columns`` in the source section's planned rows.
    """
    rewritten = 0
    unresolved: list[str] = []
    for ref in bundle.get("references") or []:
        from_sec = ref.get("from_section")
        to_sec = ref.get("to_section")
        if from_sec not in planned or to_sec not in planned:
            continue
        from_cols = [str(c) for c in (ref.get("from_columns") or [])]
        to_cols = [str(c) for c in (ref.get("to_columns") or [])]
        if not from_cols or not to_cols or len(from_cols) != len(to_cols):
            continue
        to_plan = planned[to_sec]
        to_pk = tuple(to_plan["pk"])
        # index: tuple(orig to_col values) -> final pk tuple
        lookup: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        for e in to_plan["entries"]:
            orig = e["orig_row"]
            k = tuple(orig.get(c) for c in to_cols)
            if any(v is None for v in k):
                continue
            lookup[k] = tuple(e["final_key"])
        if not lookup:
            # Reference spec does not apply to this schema variant
            # (e.g. run_id vs id pk) — nothing to rewrite, no warnings.
            continue
        for e in planned[from_sec]["entries"]:
            if e["action"] == "skipped":
                continue
            row = e["new_row"]
            k = tuple(row.get(c) for c in from_cols)
            if any(v is None for v in k):
                continue
            hit = lookup.get(k)
            if hit is None:
                sk = tuple(str(v) for v in k)
                for lk, nv in lookup.items():
                    if tuple(str(v) for v in lk) == sk:
                        hit = nv
                        break
            if hit is None:
                unresolved.append(f"{from_sec}.{from_cols} -> {to_sec}: {k}")
                continue
            if len(hit) == len(from_cols):
                for fc, nv in zip(from_cols, hit):
                    if row.get(fc) != nv:
                        row[fc] = nv
                        rewritten += 1
    if rewritten:
        report["warnings"].append(
            f"reference rewrite updated {rewritten} column value(s)")
    # Unresolved references are expected for links pointing outside the
    # bundle — surface a sample as info-level warnings, capped.
    for u in unresolved[:10]:
        report["warnings"].append(f"unresolved bundle reference: {u}")
    if len(unresolved) > 10:
        report["warnings"].append(
            f"... and {len(unresolved) - 10} more unresolved references")


def _write_audit_event(stores: C.StoreSet, tenant_id: str,
                       workspace_id: str, bundle: Mapping[str, Any],
                       report: Mapping[str, Any]) -> str | None:
    """Insert one ``v4_domain_events`` audit row; None when unavailable."""
    store = None
    for pref in ("v4", "platform"):
        cand = stores.get(pref)
        if cand is not None and cand.has_table("v4_domain_events"):
            store = cand
            break
    if store is None or store.conn is None:
        return None
    conn = store.conn
    cols = store.columns("v4_domain_events")
    if not cols:
        return None
    event_id = C.new_event_id()
    actor_json = report.get("actor")
    if not isinstance(actor_json, str):
        actor_json = json.dumps(actor_json or {"kind": "portability"},
                                default=str)
    row = {
        "event_id": event_id,
        "tenant_id": tenant_id,
        "event_type": "v4.portability.import",
        "event_version": 1,
        "occurred_at": C.utcnow(),
        "actor_json": actor_json,
        "object_type": "workspace",
        "object_id": workspace_id,
        "correlation_id": str(bundle.get("content_hash") or "")[:64]
        or C.sha256_text(f"{tenant_id}|{workspace_id}"),
        "payload_json": json.dumps({
            "conflict": report.get("conflict"),
            "counts": report.get("counts"),
            "content_hash": bundle.get("content_hash"),
            "skipped_sections": report.get("skipped_sections"),
        }, sort_keys=True, default=str),
        "workspace_id": workspace_id,
    }
    use = {k: v for k, v in row.items() if k in cols}
    if "event_id" not in use:
        if "id" in cols:
            use["id"] = event_id
        else:
            return None
    names = list(use)
    try:
        conn.execute(
            f"INSERT INTO v4_domain_events "
            f"({', '.join(chr(34) + n + chr(34) for n in names)}) "
            f"VALUES ({','.join('?' for _ in names)})",
            [use[n] for n in names])
        conn.commit()
        return event_id
    except sqlite3.Error:
        return None
