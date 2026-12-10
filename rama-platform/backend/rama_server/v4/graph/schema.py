"""Knowledge graph v1 — sqlite adjacency store (ADR-003).

Per ADR-003 the graph is plain SQLite tables in a dedicated file
(``data/v4_graph.sqlite3`` under the app data root) — NOT a graph database.
Adjacency is queried with indexed ``src``/``dst`` lookups; traversal is
application-side BFS. All DDL is additive ``CREATE TABLE IF NOT EXISTS``.

Node types (master_v4 §13.2 collapsed to the v1 set):
``entity | concept | claim | source | mission``.

Edges carry ``relation`` from the master_v4 relationship vocabulary
(``mentions``, ``supports``, ``contradicts``, ``cites``, ``depends_on``,
``relates_to``, ``co_occurs_with``, ``supersedes``, ``qualifies``), a
``weight``, ``provenance_json`` (always populated — graph extraction is a
proposal, not truth), an optional ``evidence_link_id`` back-reference into
``v4_evidence_links`` / ``v4_web_claim_links``, and ``valid_from``/``valid_to``
temporal bounds.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from ... import dbutil

NODE_TYPES = frozenset({"entity", "concept", "claim", "source", "mission"})

#: master_v4 §13.3 relationship vocabulary + v1 extraction relations.
RELATIONS = frozenset({
    "mentions", "supports", "contradicts", "cites", "depends_on",
    "caused", "participated_in", "owns", "approves", "supersedes",
    "relates_to", "co_occurs_with", "qualifies",
})

CONTRADICTION_RELATIONS = frozenset({"contradicts", "refutes"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4g_nodes (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    label TEXT NOT NULL,
    props_json TEXT NOT NULL DEFAULT '{}',
    workspace_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4g_nodes_type ON v4g_nodes(type);
CREATE INDEX IF NOT EXISTS idx_v4g_nodes_workspace ON v4g_nodes(workspace_id);
CREATE INDEX IF NOT EXISTS idx_v4g_nodes_label ON v4g_nodes(label);

CREATE TABLE IF NOT EXISTS v4g_edges (
    id TEXT PRIMARY KEY,
    src TEXT NOT NULL REFERENCES v4g_nodes(id),
    dst TEXT NOT NULL REFERENCES v4g_nodes(id),
    relation TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    provenance_json TEXT NOT NULL DEFAULT '{}',
    evidence_link_id TEXT,
    valid_from TEXT,
    valid_to TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4g_edges_src ON v4g_edges(src);
CREATE INDEX IF NOT EXISTS idx_v4g_edges_dst ON v4g_edges(dst);
CREATE INDEX IF NOT EXISTS idx_v4g_edges_relation ON v4g_edges(relation);
CREATE INDEX IF NOT EXISTS idx_v4g_edges_src_rel ON v4g_edges(src, relation);
CREATE INDEX IF NOT EXISTS idx_v4g_edges_dst_rel ON v4g_edges(dst, relation);

CREATE TABLE IF NOT EXISTS v4g_aliases (
    node_id TEXT NOT NULL REFERENCES v4g_nodes(id),
    alias TEXT NOT NULL,
    workspace_id TEXT,
    PRIMARY KEY (node_id, alias)
);
CREATE INDEX IF NOT EXISTS idx_v4g_aliases_alias ON v4g_aliases(alias);
CREATE INDEX IF NOT EXISTS idx_v4g_aliases_node ON v4g_aliases(node_id);
"""


def utcnow_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def dumps_json(value: Any) -> str:
    return json.dumps(value if value is not None else {},
                      ensure_ascii=False, sort_keys=True, default=str)


def loads_json(raw: Any, default: Any = None) -> Any:
    if raw in (None, ""):
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def edge_id(src: str, dst: str, relation: str,
            evidence_link_id: str | None = None,
            valid_from: str | None = None) -> str:
    """Deterministic edge identity → idempotent upserts.

    Two edges are the same edge when they share endpoints, relation, the
    evidence link they came from, and the validity start. Re-running an
    extraction therefore converges instead of duplicating rows.
    """
    key = "|".join([
        str(src), str(dst), str(relation),
        str(evidence_link_id or ""), str(valid_from or ""),
    ])
    return "e_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:24]


class GraphStore:
    """Thin sqlite wrapper owning the ``v4g_*`` tables.

    Follows the ``EvidenceService`` pattern: one connection guarded by an
    ``RLock``, schema applied at construction, additive migrations only.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = dbutil.open_store(
            self.path, store="v4.graph", schema_version=1,
            check_same_thread=False, row_factory=sqlite3.Row, wal=True)
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> GraphStore:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Raw connection for read-only bridge/extractor queries."""
        with self._lock:
            yield self._conn

    def commit(self) -> None:
        with self._lock:
            self._conn.commit()
