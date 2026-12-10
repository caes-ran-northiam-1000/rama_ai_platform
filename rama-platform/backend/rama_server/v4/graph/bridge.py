"""Bridge: import v4 claims / evidence links / web sources into the graph.

Reads the OWIS stores (additive, read-only — the graph never writes back):

- ``<data>/owis/evidence.sqlite3``   — ``v4_claims`` + ``v4_evidence_links``
  (``EvidenceService`` schema; ``platform_db``'s variant shares the same
  table/column names for claims, so both are tolerated).
- ``<data>/owis/web_sources.sqlite3`` — ``v4_web_sources`` +
  ``v4_web_claim_links`` (``WebSourceRegistry`` schema).

Provenance is preserved end-to-end: every imported edge carries
``evidence_link_id`` pointing at the originating ``v4_evidence_links`` /
``v4_web_claim_links`` row id plus a ``provenance`` block naming the source
table, so graph edges stay reviewable and reversible.

Node id conventions (shared with :mod:`extractor`):
``claim:<claim_id>``, ``source:<source_id>`` — raw ids, not slugs, so
external references survive verbatim.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping, Sequence

from ... import dbutil

from . import extractor
from .service import GraphService, bulk_upsert

DEFAULT_MAX_CLAIMS = 5000
DEFAULT_MAX_SOURCES = 5000


# ---------------------------------------------------------------------------
# connection helpers (read-only, tolerant of missing files/tables)
# ---------------------------------------------------------------------------

def _connect(source: str | Path | sqlite3.Connection) -> sqlite3.Connection | None:
    """Open ``source`` read-only. Returns None when unavailable."""
    if isinstance(source, sqlite3.Connection):
        return source
    path = Path(source)
    if not path.exists():
        return None
    try:
        conn = dbutil.connect(f"file:{path}?mode=ro", uri=True,
                              row_factory=sqlite3.Row)
        return conn
    except sqlite3.Error:
        return None


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    if not _table_exists(conn, table):
        return set()
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _rows(conn: sqlite3.Connection, sql: str,
          params: Sequence[Any] = ()) -> list[sqlite3.Row]:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def _claim_node_id(claim_id: str) -> str:
    return f"claim:{claim_id}"


def _source_node_id(source_id: str) -> str:
    return f"source:{source_id}"


def _claim_label(text: str, limit: int = 200) -> str:
    text = " ".join((text or "").split())
    return text[:limit] or "(empty claim)"


# ---------------------------------------------------------------------------
# web sources
# ---------------------------------------------------------------------------

def web_source_node(source_row: Mapping[str, Any]) -> dict[str, Any]:
    sid = str(source_row.get("id"))
    label = (source_row.get("title")
             or source_row.get("canonical_url")
             or source_row.get("original_url")
             or f"source {sid}")
    return {
        "type": "source",
        "id": _source_node_id(sid),
        "label": str(label)[:300],
        "workspace_id": source_row.get("workspace_id"),
        "props": {
            "source_id": sid,
            "canonical_url": source_row.get("canonical_url"),
            "source_type": source_row.get("source_type"),
            "publisher": source_row.get("publisher"),
            "lifecycle": source_row.get("lifecycle"),
            "fetch_status": source_row.get("fetch_status"),
        },
        "aliases": [str(label)[:300]] if label else [],
    }


def import_web_sources(service: GraphService,
                       sources: str | Path | sqlite3.Connection,
                       *,
                       workspace_id: str | None = None,
                       limit: int = DEFAULT_MAX_SOURCES
                       ) -> dict[str, int]:
    """Import ``v4_web_sources`` rows as ``source`` nodes."""
    conn = _connect(sources)
    if conn is None or not _table_exists(conn, "v4_web_sources"):
        return {"nodes": 0, "edges": 0}
    cols = _columns(conn, "v4_web_sources")
    want = [c for c in ("id", "workspace_id", "canonical_url", "title",
                        "publisher", "source_type", "lifecycle",
                        "fetch_status", "original_url") if c in cols]
    sql = f"SELECT {', '.join(want)} FROM v4_web_sources"
    params: list[Any] = []
    if workspace_id is not None and "workspace_id" in cols:
        sql += " WHERE workspace_id=? OR workspace_id IS NULL"
        params.append(workspace_id)
    sql += " ORDER BY created_at DESC LIMIT ?" if "created_at" in cols \
        else " LIMIT ?"
    params.append(int(limit))
    rows = _rows(conn, sql, params)
    specs = [web_source_node(dict(r)) for r in rows]
    return bulk_upsert(service, specs, [])


def _web_link_relation(link: Mapping[str, Any]) -> str:
    """Map ``v4_web_claim_links`` onto graph relations.

    ``validation_status`` wins (it is the validator's verdict);
    ``support_type`` is the fallback.
    """
    status = str(link.get("validation_status") or "").lower()
    if status in ("contradicts", "refutes"):
        return "contradicts"
    if status in ("supports",):
        return "supports"
    if status in ("partially_supports",):
        return "qualifies"
    support = str(link.get("support_type") or "").lower()
    if support == "contradictory":
        return "contradicts"
    if support == "direct":
        return "supports"
    return "relates_to"


def import_web_claim_links(service: GraphService,
                           sources: str | Path | sqlite3.Connection,
                           *,
                           workspace_id: str | None = None,
                           limit: int = DEFAULT_MAX_SOURCES
                           ) -> dict[str, int]:
    """Import ``v4_web_claim_links`` as claim→source edges.

    Claim nodes are created on demand (``claim:<id>``) so links survive even
    when the claims table lives in a different store; full claim import via
    :func:`import_claims` later enriches the same node ids.
    """
    conn = _connect(sources)
    if conn is None or not _table_exists(conn, "v4_web_claim_links"):
        return {"nodes": 0, "edges": 0}
    cols = _columns(conn, "v4_web_claim_links")
    want = [c for c in ("id", "claim_id", "source_id", "support_type",
                        "validation_status", "snippet", "created_at")
            if c in cols]
    sql = f"SELECT {', '.join(want)} FROM v4_web_claim_links"
    params: list[Any] = []
    if workspace_id is not None and _table_exists(conn, "v4_web_sources"):
        sql += (" WHERE source_id IN (SELECT id FROM v4_web_sources "
                "WHERE workspace_id=? OR workspace_id IS NULL)")
        params.append(workspace_id)
    sql += " LIMIT ?"
    params.append(int(limit))
    rows = _rows(conn, sql, params)

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    for r in rows:
        link = dict(r)
        claim_id = str(link.get("claim_id") or "")
        source_id = str(link.get("source_id") or "")
        if not claim_id or not source_id:
            continue
        cid = _claim_node_id(claim_id)
        sid = _source_node_id(source_id)
        nodes.append({
            "type": "claim", "id": cid,
            "label": f"claim {claim_id[:12]}",
            "props": {"claim_id": claim_id, "stub": True},
        })
        edges.append({
            "src": cid, "dst": sid,
            "relation": _web_link_relation(link),
            "weight": 1.0,
            "evidence_link_id": f"wcl:{link.get('id')}",
            "provenance": {
                "method": "web_claim_link_import",
                "table": "v4_web_claim_links",
                "link_id": link.get("id"),
                "claim_id": claim_id,
                "web_source_id": source_id,
                "support_type": link.get("support_type"),
                "validation_status": link.get("validation_status"),
                "snippet": (link.get("snippet") or "")[:200] or None,
            },
        })
    return bulk_upsert(service, nodes, edges)


# ---------------------------------------------------------------------------
# claims + evidence links
# ---------------------------------------------------------------------------

def claim_node(claim_row: Mapping[str, Any],
               *, extracted: Sequence[Mapping[str, str]] | None = None,
               known_terms: Sequence[str] | None = None
               ) -> tuple[dict[str, Any], list[dict[str, Any]],
                          list[dict[str, Any]]]:
    """Node spec + mention nodes/edges for one ``v4_claims`` row."""
    cid = str(claim_row.get("id"))
    text = str(claim_row.get("claim_text") or "")
    mentions = extracted if extracted is not None else extractor.extract_mentions(
        text, known_terms)
    node = {
        "type": "claim",
        "id": _claim_node_id(cid),
        "label": _claim_label(text),
        "workspace_id": claim_row.get("workspace_id"),
        "props": {
            "claim_id": cid,
            "claim_type": claim_row.get("claim_type"),
            "epistemic_status": claim_row.get("epistemic_status"),
            "review_status": claim_row.get("review_status"),
            "extraction_confidence": claim_row.get("extraction_confidence"),
        },
        "aliases": [_claim_label(text, 80)],
    }
    mention_nodes, mention_edges = extractor.claim_edge_specs(
        node["id"], mentions, workspace_id=claim_row.get("workspace_id"))
    return node, mention_nodes, mention_edges


def import_claims(service: GraphService,
                  evidence: str | Path | sqlite3.Connection,
                  *,
                  workspace_id: str | None = None,
                  tenant_id: str | None = None,
                  known_terms: Sequence[str] | None = None,
                  extract_entities: bool = True,
                  limit: int = DEFAULT_MAX_CLAIMS
                  ) -> dict[str, int]:
    """Import ``v4_claims`` as ``claim`` nodes (+ extracted mention edges)."""
    conn = _connect(evidence)
    if conn is None or not _table_exists(conn, "v4_claims"):
        return {"nodes": 0, "edges": 0}
    cols = _columns(conn, "v4_claims")
    want = [c for c in ("id", "tenant_id", "workspace_id", "claim_text",
                        "claim_type", "epistemic_status",
                        "extraction_confidence", "review_status")
            if c in cols]
    sql = f"SELECT {', '.join(want)} FROM v4_claims"
    clauses: list[str] = []
    params: list[Any] = []
    if workspace_id is not None and "workspace_id" in cols:
        clauses.append("(workspace_id=? OR workspace_id IS NULL)")
        params.append(workspace_id)
    if tenant_id is not None and "tenant_id" in cols:
        clauses.append("tenant_id=?")
        params.append(tenant_id)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " LIMIT ?"
    params.append(int(limit))
    rows = _rows(conn, sql, params)

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    for r in rows:
        row = dict(r)
        extracted = (extractor.extract_mentions(row.get("claim_text") or "",
                                                known_terms)
                     if extract_entities else [])
        node, m_nodes, m_edges = claim_node(row, extracted=extracted,
                                            known_terms=known_terms)
        nodes.append(node)
        nodes.extend(m_nodes)
        edges.extend(m_edges)
    return bulk_upsert(service, nodes, edges)


def import_evidence_links(service: GraphService,
                          evidence: str | Path | sqlite3.Connection,
                          *,
                          workspace_id: str | None = None,
                          limit: int = DEFAULT_MAX_CLAIMS
                          ) -> dict[str, int]:
    """Import ``v4_evidence_links`` as claim→source edges.

    ``relation`` maps through
    :func:`extractor.evidence_relation_to_graph` (``refutes`` →
    ``contradicts`` so contradiction queries surface them). Each edge keeps
    ``evidence_link_id`` = the link row id.
    """
    conn = _connect(evidence)
    if conn is None or not _table_exists(conn, "v4_evidence_links"):
        return {"nodes": 0, "edges": 0}
    cols = _columns(conn, "v4_evidence_links")
    # OWIS schema uses source_id; platform_db variant uses source_version_id.
    src_col = "source_id" if "source_id" in cols else (
        "source_version_id" if "source_version_id" in cols else None)
    if src_col is None or "claim_id" not in cols:
        return {"nodes": 0, "edges": 0}
    want = [c for c in ("id", "claim_id", src_col, "relation",
                        "support_type", "validation_status", "quote_text",
                        "extraction_method", "review_status") if c in cols]
    sql = f"SELECT {', '.join(want)} FROM v4_evidence_links"
    params: list[Any] = []
    if workspace_id is not None and _table_exists(conn, "v4_claims") \
            and "workspace_id" in _columns(conn, "v4_claims"):
        sql += (" WHERE claim_id IN (SELECT id FROM v4_claims "
                "WHERE workspace_id=? OR workspace_id IS NULL)")
        params.append(workspace_id)
    sql += " LIMIT ?"
    params.append(int(limit))
    rows = _rows(conn, sql, params)

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    for r in rows:
        link = dict(r)
        claim_id = str(link.get("claim_id") or "")
        source_id = str(link.get(src_col) or "")
        if not claim_id or not source_id:
            continue
        cid = _claim_node_id(claim_id)
        sid = _source_node_id(source_id)
        nodes.append({
            "type": "claim", "id": cid,
            "label": f"claim {claim_id[:12]}",
            "props": {"claim_id": claim_id, "stub": True},
        })
        relation = extractor.evidence_relation_to_graph(
            link.get("relation"))
        # validator verdict can sharpen the relation (contradicts wins)
        status = str(link.get("validation_status") or "").lower()
        if status in ("contradicts", "refutes"):
            relation = "contradicts"
        elif status == "supports" and relation == "relates_to":
            relation = "supports"
        edges.append({
            "src": cid, "dst": sid,
            "relation": relation,
            "weight": 1.0,
            "evidence_link_id": f"ev:{link.get('id')}",
            "provenance": {
                "method": "evidence_link_import",
                "table": "v4_evidence_links",
                "link_id": link.get("id"),
                "claim_id": claim_id,
                "source_ref": source_id,
                "source_column": src_col,
                "relation": link.get("relation"),
                "support_type": link.get("support_type"),
                "validation_status": link.get("validation_status"),
                "extraction_method": link.get("extraction_method"),
                "review_status": link.get("review_status"),
                "quote_text": (link.get("quote_text") or "")[:200] or None,
            },
        })
    return bulk_upsert(service, nodes, edges)


# ---------------------------------------------------------------------------
# corpus terms + composite import
# ---------------------------------------------------------------------------

def corpus_terms(index_path: str | Path | sqlite3.Connection,
                 *, limit: int = 500) -> list[str]:
    """Known terms from a RAG ``KnowledgeIndex`` sqlite (chunk headings).

    Used as ``known_terms`` for extraction so corpus vocabulary becomes
    ``concept`` nodes. Returns distinct non-empty headings, longest first.
    """
    conn = _connect(index_path)
    if conn is None or not _table_exists(conn, "chunks"):
        return []
    cols = _columns(conn, "chunks")
    term_col = "heading" if "heading" in cols else (
        "question" if "question" in cols else None)
    if term_col is None:
        return []
    rows = _rows(
        conn,
        f"SELECT DISTINCT {term_col} AS t FROM chunks "
        f"WHERE {term_col} IS NOT NULL AND length({term_col})>2 "
        "ORDER BY length(t) DESC LIMIT ?", (int(limit),))
    return [str(r["t"]).strip() for r in rows if r["t"]]


def import_documents(service: GraphService,
                     documents: Iterable[Mapping[str, Any]],
                     *,
                     workspace_id: str | None = None,
                     known_terms: Sequence[str] | None = None
                     ) -> dict[str, int]:
    """Extract+populate graph nodes/edges from document/chunk dicts.

    Each doc: ``{id?, title?/heading?, text, workspace_id?}``. Produces one
    ``source`` node per doc, entity/concept mention nodes, ``mentions``
    edges doc→mention, and ``co_occurs_with`` edges across the batch.
    """
    docs = list(documents)
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    for doc in docs:
        ws = doc.get("workspace_id") or workspace_id
        d = dict(doc)
        if ws:
            d["workspace_id"] = ws
        node_specs, mentions = extractor.extract_document_nodes(d, known_terms)
        for spec in node_specs:
            spec["workspace_id"] = spec.get("workspace_id") or ws
        nodes.extend(node_specs)
        src_id = node_specs[0]["id"] if node_specs else None
        for m in mentions:
            kind = "concept" if m["kind"] == "concept" else "entity"
            nid = extractor.node_id_for(kind, m["label"])
            nodes.append({
                "type": kind, "id": nid, "label": m["label"],
                "props": {"extracted_from": "document"},
                "workspace_id": ws,
                "aliases": [m["label"]],
            })
            edges.append({
                "src": src_id, "dst": nid,
                "relation": "mentions", "weight": 1.0,
                "provenance": {"method": "document_entity_extraction_v1",
                               "doc_id": d.get("id") or d.get("document_id"),
                               "label": m["label"]},
            })
    edges.extend(extractor.cooccurrence_edges(docs, known_terms))
    # stamp workspace on co-occurrence edges' provenance for traceability
    for e in edges:
        e.setdefault("workspace_id", workspace_id)
    return bulk_upsert(service, nodes, edges)


def import_all(service: GraphService, *,
               evidence_path: str | Path | None = None,
               web_sources_path: str | Path | None = None,
               index_path: str | Path | None = None,
               documents: Iterable[Mapping[str, Any]] | None = None,
               workspace_id: str | None = None,
               tenant_id: str | None = None,
               known_terms: Sequence[str] | None = None,
               extract_entities: bool = True
               ) -> dict[str, Any]:
    """Full bridge pass. Order matters: sources before links, claims last
    so real claim labels overwrite stub nodes created by link imports."""
    terms = list(known_terms or [])
    if index_path is not None and not terms:
        terms = corpus_terms(index_path)
    summary: dict[str, Any] = {"workspace_id": workspace_id, "steps": {}}

    if web_sources_path is not None:
        summary["steps"]["web_sources"] = import_web_sources(
            service, web_sources_path, workspace_id=workspace_id)
        summary["steps"]["web_claim_links"] = import_web_claim_links(
            service, web_sources_path, workspace_id=workspace_id)
    if documents is not None:
        summary["steps"]["documents"] = import_documents(
            service, documents, workspace_id=workspace_id,
            known_terms=terms)
    if evidence_path is not None:
        summary["steps"]["evidence_links"] = import_evidence_links(
            service, evidence_path, workspace_id=workspace_id)
        summary["steps"]["claims"] = import_claims(
            service, evidence_path, workspace_id=workspace_id,
            tenant_id=tenant_id, known_terms=terms,
            extract_entities=extract_entities)
    summary["stats"] = service.stats(workspace_id)
    return summary
