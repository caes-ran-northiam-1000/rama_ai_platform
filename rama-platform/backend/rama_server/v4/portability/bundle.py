"""Workspace bundle export — ``export_workspace_bundle``.

Collects every workspace-scoped v4 object into one deterministic JSON
document::

    {
      "format": "rama.v4.workspace_bundle",
      "format_version": 1,
      "exported_at": "...",
      "source": {"tenant_id": ..., "workspace_id": ...},
      "options": {...},
      "manifest": {
          "sections": {name: {"store","table","pk","count","checksum"}},
          "table_schemas": {"store.table": [columns]},
      },
      "id_registry": {section: [pk tuples]},
      "references": [...],
      "sections": {name: {"store","table","pk","rows":[...]}},
      "content_hash": "sha256..."
    }

Determinism: rows are sorted by pk, JSON is emitted with sorted keys and no
whitespace, and ``content_hash`` covers the entire bundle minus itself, so a
re-export of unchanged data yields a byte-identical file (``exported_at``
excluded via ``frozen=True`` option for tests/reproducible builds).

Store probing is merge-across-stores: a section's table is read from *every*
provided store that has it (deduped by pk), because the same logical table
exists in both the v4 service stores and the canonical ``platform_db``
schema. On import each section is written to the first target store (in the
section's preference order) that has the table.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from collections.abc import Mapping

from . import _common as C

__all__ = [
    "export_workspace_bundle",
    "bundle_to_json",
    "bundle_from_json",
    "write_bundle",
    "read_bundle",
    "FORMAT",
    "FORMAT_VERSION",
]

FORMAT = C.FORMAT
FORMAT_VERSION = C.FORMAT_VERSION


# ---------------------------------------------------------------------------
# section plan
# ---------------------------------------------------------------------------
#
# Scope sections are collected first (they define the id sets that dependent
# sections hang off). ``stores`` lists probe preference for *import*; export
# merges across all provided stores that contain the table.

SCOPE_SECTIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    # (section, table, preferred import stores)
    ("missions", "v4_missions", ("v4", "platform")),
    ("claims", "v4_claims", ("evidence", "platform", "v4")),
    ("web_sources", "v4_web_sources", ("web", "platform", "v4")),
    ("web_searches", "v4_web_searches", ("platform", "v4")),
    ("saved_searches", "v4_saved_searches", ("platform", "v4")),
    ("memory_items", "memory_items", ("memory", "v4", "platform")),
    ("agent_runs", "v4_agent_runs", ("v4", "platform")),
)

DEPENDENT_SECTIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("approvals", "v4_approvals", ("v4", "platform")),
    ("evidence_links", "v4_evidence_links", ("evidence", "platform", "v4")),
    ("web_claim_links", "v4_web_claim_links", ("web", "platform", "v4")),
    ("memory_revisions", "memory_revisions", ("memory", "v4", "platform")),
    ("memory_audit", "memory_audit", ("memory", "v4", "platform")),
    ("agent_policy_decisions", "v4_agent_policy_decisions",
     ("v4", "platform")),
    ("sources", "v4_sources", ("platform",)),
    ("source_versions", "v4_source_versions", ("platform",)),
    ("search_history_meta", "v4_search_history_meta", ("platform", "v4")),
)

#: Optional sections gated behind export options.
OPTIONAL_SECTIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("agent_manifests", "v4_agent_manifests", ("v4", "platform")),
    ("events", "v4_domain_events", ("v4", "platform")),
)

#: Deterministic import order — parents before children.
IMPORT_ORDER: tuple[str, ...] = (
    "missions",
    "agent_manifests",
    "sources",
    "source_versions",
    "claims",
    "web_sources",
    "web_searches",
    "search_history_meta",
    "saved_searches",
    "memory_items",
    "memory_revisions",
    "memory_audit",
    "agent_runs",
    "agent_policy_decisions",
    "approvals",
    "evidence_links",
    "web_claim_links",
    "events",
)

#: Reference specs used on import to rewrite foreign keys after id remaps.
#: ``pairs`` are ``(from_column, to_column)``; the to-section's pk tuple is
#: written back positionally into the from-columns.
REFERENCES: tuple[dict[str, Any], ...] = (
    {"from_section": "approvals", "from_columns": ["mission_id"],
     "to_section": "missions", "to_columns": ["id"]},
    {"from_section": "evidence_links", "from_columns": ["claim_id"],
     "to_section": "claims", "to_columns": ["id"]},
    {"from_section": "evidence_links", "from_columns": ["source_id"],
     "to_section": "web_sources", "to_columns": ["id"]},
    {"from_section": "evidence_links",
     "from_columns": ["source_version_id"],
     "to_section": "source_versions", "to_columns": ["id"]},
    {"from_section": "web_claim_links", "from_columns": ["claim_id"],
     "to_section": "claims", "to_columns": ["id"]},
    {"from_section": "web_claim_links", "from_columns": ["source_id"],
     "to_section": "web_sources", "to_columns": ["id"]},
    {"from_section": "web_claim_links", "from_columns": ["web_source_id"],
     "to_section": "web_sources", "to_columns": ["id"]},
    {"from_section": "web_claim_links", "from_columns": ["web_search_id"],
     "to_section": "web_searches", "to_columns": ["id"]},
    {"from_section": "source_versions", "from_columns": ["source_id"],
     "to_section": "sources", "to_columns": ["id"]},
    {"from_section": "memory_revisions", "from_columns": ["memory_id"],
     "to_section": "memory_items", "to_columns": ["memory_id"]},
    {"from_section": "memory_audit", "from_columns": ["memory_id"],
     "to_section": "memory_items", "to_columns": ["memory_id"]},
    {"from_section": "agent_runs", "from_columns": ["mission_id"],
     "to_section": "missions", "to_columns": ["id"]},
    {"from_section": "agent_runs", "from_columns": ["agent_manifest_id"],
     "to_section": "agent_manifests", "to_columns": ["id"]},
    {"from_section": "agent_runs",
     "from_columns": ["agent_id", "agent_version"],
     "to_section": "agent_manifests", "to_columns": ["agent_id", "version"]},
    {"from_section": "agent_policy_decisions", "from_columns": ["run_id"],
     "to_section": "agent_runs", "to_columns": ["run_id"]},
    {"from_section": "agent_policy_decisions", "from_columns": ["run_id"],
     "to_section": "agent_runs", "to_columns": ["id"]},
    {"from_section": "search_history_meta", "from_columns": ["search_id"],
     "to_section": "web_searches", "to_columns": ["id"]},
)


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------

def _pk_values(row: Mapping[str, Any], pk: tuple[str, ...]) -> tuple[Any, ...]:
    return tuple(row.get(c) for c in pk)


def export_workspace_bundle(
    dbs: Mapping[str, Any] | None,
    *,
    tenant_id: str,
    workspace_id: str,
    include_events: bool = False,
    include_deleted: bool = False,
    include_all_manifests: bool = False,
    frozen: bool = False,
) -> dict[str, Any]:
    """Export a workspace-scoped bundle.

    ``dbs`` maps logical store names (``v4``, ``memory``, ``web``,
    ``evidence``, ``platform``) to sqlite paths / connections / PlatformDB
    objects — see :mod:`._common` for the accepted spec forms. Sections whose
    tables are absent everywhere are simply omitted.

    ``frozen=True`` pins ``exported_at`` to the epoch so re-exports of
    unchanged data are byte-identical (useful for tests and content hashing).
    """
    if not tenant_id or not workspace_id:
        raise C.PortabilityError("tenant_id and workspace_id are required")

    stores = C.open_stores(dbs)
    warnings: list[str] = []

    # Per-store WHERE builders: each store's own column set decides which
    # scope clauses apply, so divergent schemas never receive SQL referencing
    # columns they lack. A builder returning None skips that store; an empty
    # result set ("") with no params means "no constraint" and is only used
    # where intentional (include_all_manifests).
    collected: dict[str, tuple[list[dict], dict[str, int], tuple[str, ...],
                              list[str]]] = {}

    def _scoped(tenant: bool = True, workspace: bool = True):
        def build(cols: dict[str, int]):
            sql, params = C.scope_where(
                cols,
                tenant_id=tenant_id if tenant else None,
                workspace_id=workspace_id if workspace else None,
                include_deleted=include_deleted)
            # Never dump an unscoped table: require at least one scope clause.
            return (sql, params) if sql else None
        return build

    def _linked(col: str, ids: list[Any]):
        """Builder for dependent sections; None skips stores lacking ``col``."""
        def build(cols: dict[str, int]):
            if col not in cols:
                return None
            clause, vals = C.in_where(col, ids, cols)
            return (clause, vals) if clause else None
        return build

    def _collect(table: str, builder) -> tuple[list[dict], dict[str, int],
                                              tuple[str, ...],
                                              list[str]] | None:
        if not _first_cols(stores, table):
            return None
        res = C.find_rows(stores, table, where_builder=builder)
        return res if res[0] else None

    # -- pass 1: scope sections --------------------------------------------

    res = _collect("v4_missions", _scoped())
    if res:
        collected["missions"] = res
    mission_ids = _col_values(collected.get("missions", ([],))[0], "id")

    res = _collect("v4_claims", _scoped())
    if res:
        collected["claims"] = res
    claim_ids = _col_values(collected.get("claims", ([],))[0], "id")

    res = _collect("v4_web_sources", _scoped())
    if res:
        collected["web_sources"] = res

    res = _collect("v4_web_searches", _scoped())
    if res:
        collected["web_searches"] = res
    search_ids = _col_values(collected.get("web_searches", ([],))[0], "id")

    res = _collect("v4_saved_searches", _scoped())
    if res:
        collected["saved_searches"] = res

    res = _collect("memory_items", _scoped(tenant=False))
    if res:
        collected["memory_items"] = res
    memory_ids = _col_values(collected.get("memory_items", ([],))[0],
                             "memory_id")

    # agent_runs — workspace-scoped where possible; mission-linked or
    # tenant-scoped fallbacks for schema variants without workspace_id.
    def _runs_builder(cols: dict[str, int]):
        if "workspace_id" in cols:
            return _scoped()(cols)
        if "mission_id" in cols and mission_ids:
            clause, vals = C.in_where("mission_id", mission_ids, cols)
            if clause:
                return clause, vals
        if "tenant_id" in cols:
            sql, params = C.scope_where(cols, tenant_id=tenant_id,
                                        include_deleted=include_deleted)
            return (sql, params) if sql else None
        return None

    res = _collect("v4_agent_runs", _runs_builder)
    if res:
        collected["agent_runs"] = res
    run_ids = _col_values(collected.get("agent_runs", ([],))[0], "run_id")
    if not run_ids:
        run_ids = _col_values(collected.get("agent_runs", ([],))[0], "id")

    # -- pass 2: dependent sections ------------------------------------------

    # approvals — mission-linked when the column exists, else tenant-scoped.
    def _approvals_builder(cols: dict[str, int]):
        if "mission_id" in cols and mission_ids:
            clause, vals = C.in_where("mission_id", mission_ids, cols)
            if clause:
                return clause, vals
            return None  # mission-linked table but no missions exported
        return _scoped()(cols)

    res = _collect("v4_approvals", _approvals_builder)
    if res:
        collected["approvals"] = res

    # evidence_links / web_claim_links hang off claims.
    if claim_ids:
        for sec, table in (("evidence_links", "v4_evidence_links"),
                           ("web_claim_links", "v4_web_claim_links")):
            res = _collect(table, _linked("claim_id", claim_ids))
            if res:
                collected[sec] = res

    # memory revisions + audit hang off memory_items.
    if memory_ids:
        for sec, table in (("memory_revisions", "memory_revisions"),
                           ("memory_audit", "memory_audit")):
            res = _collect(table, _linked("memory_id", memory_ids))
            if res:
                collected[sec] = res

    # agent policy decisions hang off runs.
    if run_ids:
        res = _collect("v4_agent_policy_decisions",
                       _linked("run_id", run_ids))
        if res:
            collected["agent_policy_decisions"] = res

    # platform evidence model: source_versions referenced by evidence_links,
    # then sources referenced by those versions.
    ev_rows = collected.get("evidence_links", ([],))[0]
    sv_ids = sorted({str(r["source_version_id"]) for r in ev_rows
                     if r.get("source_version_id")}, key=str)
    if sv_ids:
        res = _collect("v4_source_versions", _linked("id", sv_ids))
        if res:
            collected["source_versions"] = res
    sv_rows = collected.get("source_versions", ([],))[0]
    src_ids = sorted({str(r["source_id"]) for r in sv_rows
                      if r.get("source_id")}, key=str)
    if src_ids:
        res = _collect("v4_sources", _linked("id", src_ids))
        if res:
            collected["sources"] = res

    # search history meta hangs off web_searches.
    if search_ids:
        res = _collect("v4_search_history_meta",
                       _linked("search_id", search_ids))
        if res:
            collected["search_history_meta"] = res

    # -- pass 3: optional sections -------------------------------------------

    # agent_manifests: tenant-scoped ∪ referenced by runs (∪ all when opted in).
    run_rows = collected.get("agent_runs", ([],))[0]

    def _manifests_builder(cols: dict[str, int]):
        if include_all_manifests:
            return "", ()
        clauses: list[str] = []
        vals: list[Any] = []
        # Reference columns differ across schema variants:
        #   platform: id <- runs.agent_manifest_id
        #   owis pkg: (agent_id, version) <- runs.(agent_id, agent_version)
        if "id" in cols:
            ids = sorted({str(r["agent_manifest_id"]) for r in run_rows
                          if r.get("agent_manifest_id") is not None},
                         key=str)
            clause, v = C.in_where("id", ids, cols)
            if clause:
                clauses.append(clause)
                vals.extend(v)
        if "agent_id" in cols:
            ids = sorted({str(r["agent_id"]) for r in run_rows
                          if r.get("agent_id") is not None}, key=str)
            clause, v = C.in_where("agent_id", ids, cols)
            if clause:
                clauses.append(clause)
                vals.extend(v)
        if "tenant_id" in cols:
            clauses.append('"tenant_id" = ?')
            vals.append(tenant_id)
        if not clauses:
            return None
        return " OR ".join(f"({c})" for c in clauses), tuple(vals)

    res = _collect("v4_agent_manifests", _manifests_builder)
    if res:
        m_rows, m_cols, m_pk, m_srcs = res
        # Post-filter: keep tenant rows plus rows actually referenced by the
        # composite (agent_id, agent_version) pair when that schema applies.
        if "agent_id" in m_cols and "version" in m_cols:
            wanted = {(str(r.get("agent_id")), str(r.get("agent_version")))
                      for r in run_rows
                      if r.get("agent_id") is not None
                      and r.get("agent_version") is not None}
            kept = [m for m in m_rows
                    if (str(m.get("agent_id")), str(m.get("version")))
                    in wanted
                    or ("tenant_id" in m_cols
                        and m.get("tenant_id") == tenant_id)]
            if kept:
                collected["agent_manifests"] = (kept, m_cols, m_pk, m_srcs)
        else:
            collected["agent_manifests"] = res

    # events (optional): workspace-scoped when the column exists, else
    # restricted to objects already in the bundle.
    if include_events:
        object_ids = sorted(
            {str(r.get(pk[0])) for _n, (rows, _c, pk, _s) in collected.items()
             if pk and rows for r in rows}, key=str)

        def _events_builder(cols: dict[str, int]):
            clauses: list[str] = []
            vals: list[Any] = []
            if "workspace_id" in cols:
                clauses.append('"workspace_id" = ?')
                vals.append(workspace_id)
            if "tenant_id" in cols:
                clauses.append('"tenant_id" = ?')
                vals.append(tenant_id)
            if "workspace_id" not in cols and object_ids and "object_id" in cols:
                clause, v = C.in_where("object_id", object_ids, cols)
                if clause:
                    clauses.append(clause)
                    vals.extend(v)
            if not clauses:
                return None
            return " AND ".join(clauses), tuple(vals)

        res = _collect("v4_domain_events", _events_builder)
        if res:
            collected["events"] = res
        elif not _first_cols(stores, "v4_domain_events"):
            warnings.append("events section skipped: v4_domain_events "
                            "absent in all stores")

    stores.close_all()

    # -- assemble -------------------------------------------------------------
    sections_out: dict[str, dict[str, Any]] = {}
    id_registry: dict[str, list[list[Any]]] = {}
    manifest_sections: dict[str, dict[str, Any]] = {}
    table_schemas: dict[str, list[str]] = {}

    for name, (rows, cols, pk, srcs) in collected.items():
        spec = next((s for s in (*SCOPE_SECTIONS, *DEPENDENT_SECTIONS,
                                *OPTIONAL_SECTIONS) if s[0] == name), None)
        preferred = spec[2] if spec else ("v4",)
        table = spec[1] if spec else name
        sections_out[name] = {
            "store": preferred[0],
            "stores": list(preferred),
            "table": table,
            "pk": list(pk),
            "rows": rows,
        }
        id_registry[name] = [list(_pk_values(r, pk)) for r in rows]
        manifest_sections[name] = {
            "store": preferred[0],
            "stores": list(preferred),
            "table": table,
            "pk": list(pk),
            "count": len(rows),
            "checksum": C.section_checksum(rows),
        }
        table_schemas[f"{preferred[0]}.{table}"] = sorted(cols)

    exported_at = "1970-01-01T00:00:00+00:00" if frozen else C.utcnow()

    bundle: dict[str, Any] = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "exported_at": exported_at,
        "source": {"tenant_id": tenant_id, "workspace_id": workspace_id},
        "options": {
            "include_events": include_events,
            "include_deleted": include_deleted,
            "include_all_manifests": include_all_manifests,
        },
        "manifest": {
            "sections": manifest_sections,
            "table_schemas": table_schemas,
        },
        "id_registry": id_registry,
        "references": [dict(r) for r in REFERENCES],
        "sections": sections_out,
        "warnings": warnings,
    }
    bundle["content_hash"] = C.bundle_content_hash(bundle)
    return bundle


def _first_cols(stores: C.StoreSet, table: str) -> dict[str, int]:
    """Merged column set (name -> pk ordinal) across stores having ``table``."""
    merged: dict[str, int] = {}
    for store in stores.values():
        if store.has_table(table):
            for name, ord_ in store.columns(table).items():
                merged.setdefault(name, ord_)
    return merged


def _col_values(rows: list[dict], col: str) -> list[Any]:
    return [r.get(col) for r in rows if r.get(col) is not None]


# ---------------------------------------------------------------------------
# serialisation
# ---------------------------------------------------------------------------

def bundle_to_json(bundle: Mapping[str, Any]) -> str:
    """Deterministic serialisation (sorted keys, compact separators)."""
    return json.dumps(bundle, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str) + "\n"


def bundle_from_json(text: str) -> dict[str, Any]:
    data = json.loads(text)
    if not isinstance(data, dict):
        raise C.BundleError("bundle must be a JSON object")
    return data


def write_bundle(bundle: Mapping[str, Any], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(bundle_to_json(bundle), encoding="utf-8")
    return p


def read_bundle(path: str | Path) -> dict[str, Any]:
    return bundle_from_json(Path(path).read_text(encoding="utf-8"))


def export_to_file(dbs: Mapping[str, Any] | None, path: str | Path, *,
                   tenant_id: str, workspace_id: str, **kwargs: Any) -> Path:
    return write_bundle(
        export_workspace_bundle(dbs, tenant_id=tenant_id,
                                workspace_id=workspace_id, **kwargs), path)
