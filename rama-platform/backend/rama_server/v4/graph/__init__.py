"""Rama v4 knowledge graph — sqlite adjacency store (ADR-003).

Package layout:

- ``schema``   — ``v4g_nodes`` / ``v4g_edges`` / ``v4g_aliases`` DDL +
  ``GraphStore`` (own file ``data/v4_graph.sqlite3``).
- ``extractor``— heuristic v1 entity/relation extraction (pure functions).
- ``service``  — ``GraphService``: idempotent upserts, BFS traverse,
  subgraph, path finding, contradiction surfacing.
- ``bridge``   — import ``v4_claims`` / ``v4_evidence_links`` /
  ``v4_web_sources`` / ``v4_web_claim_links`` with provenance preserved.
- ``jobs``     — ``v4.graph_rebuild`` job-kind contract + ``make_handler``.
"""
from .bridge import (
    corpus_terms,
    import_all,
    import_claims,
    import_documents,
    import_evidence_links,
    import_web_claim_links,
    import_web_sources,
)
from .extractor import (
    claim_edge_specs,
    cooccurrence_edges,
    evidence_relation_to_graph,
    extract_document_nodes,
    extract_mentions,
    node_id_for,
)
from .jobs import JOB_KIND, default_graph_db_path, make_handler
from .schema import (
    CONTRADICTION_RELATIONS,
    NODE_TYPES,
    RELATIONS,
    GraphStore,
    edge_id,
)
from .service import GraphService, bulk_upsert

__all__ = [
    "CONTRADICTION_RELATIONS",
    "JOB_KIND",
    "NODE_TYPES",
    "RELATIONS",
    "GraphService",
    "GraphStore",
    "bulk_upsert",
    "claim_edge_specs",
    "cooccurrence_edges",
    "corpus_terms",
    "default_graph_db_path",
    "edge_id",
    "evidence_relation_to_graph",
    "extract_document_nodes",
    "extract_mentions",
    "import_all",
    "import_claims",
    "import_documents",
    "import_evidence_links",
    "import_web_claim_links",
    "import_web_sources",
    "make_handler",
    "node_id_for",
]
