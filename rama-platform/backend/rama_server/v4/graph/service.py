"""GraphService — query/mutation API over the v4g_* adjacency tables.

All writes are idempotent:

- ``upsert_node`` keys on the deterministic node id; re-upserts refresh
  label/props/``updated_at`` but never duplicate rows.
- ``upsert_edge`` keys on :func:`schema.edge_id` (src|dst|relation|
  evidence_link_id|valid_from); re-upserts take ``weight = MAX(old, new)``
  and refresh provenance, so re-running extraction converges.

Traversal is application-side BFS over the sqlite adjacency (ADR-003 — no
graph DB). ``traverse``/``find_path`` are depth-limited and workspace-scoped
via the endpoint nodes' ``workspace_id``.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from .schema import (
    CONTRADICTION_RELATIONS,
    NODE_TYPES,
    RELATIONS,
    GraphStore,
    dumps_json,
    edge_id,
    loads_json,
    utcnow_iso,
)

MAX_DEPTH = 6
MAX_NODES = 2000


def _node_public(row: sqlite3.Row | Mapping[str, Any]) -> dict[str, Any]:
    get = row.get if isinstance(row, Mapping) else (lambda k, d=None: row[k])
    return {
        "id": get("id"),
        "type": get("type"),
        "label": get("label"),
        "props": loads_json(get("props_json"), {}) or {},
        "workspace_id": get("workspace_id"),
        "created_at": get("created_at"),
        "updated_at": get("updated_at"),
    }


def _edge_public(row: sqlite3.Row | Mapping[str, Any]) -> dict[str, Any]:
    get = row.get if isinstance(row, Mapping) else (lambda k, d=None: row[k])
    return {
        "id": get("id"),
        "src": get("src"),
        "dst": get("dst"),
        "relation": get("relation"),
        "weight": get("weight"),
        "provenance": loads_json(get("provenance_json"), {}) or {},
        "evidence_link_id": get("evidence_link_id"),
        "valid_from": get("valid_from"),
        "valid_to": get("valid_to"),
        "created_at": get("created_at"),
    }


class GraphService:
    """CRUD + traversal over the knowledge graph."""

    def __init__(self, path: str | Path, *, store: GraphStore | None = None
                 ) -> None:
        self._own_store = store is None
        self.store = store or GraphStore(path)
        self.path = self.store.path

    def close(self) -> None:
        if self._own_store:
            self.store.close()

    def __enter__(self) -> GraphService:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # writes (idempotent)
    # ------------------------------------------------------------------

    def upsert_node(self, *, node_id: str, node_type: str, label: str,
                    props: Mapping[str, Any] | None = None,
                    workspace_id: str | None = None,
                    aliases: Iterable[str] | None = None) -> dict[str, Any]:
        node_type = str(node_type or "").lower()
        if node_type not in NODE_TYPES:
            raise ValueError(
                f"node type must be one of {sorted(NODE_TYPES)}")
        label = (label or "").strip()
        if not label:
            raise ValueError("node label is required")
        now = utcnow_iso()
        with self.store._lock:
            c = self.store._conn
            c.execute(
                """INSERT INTO v4g_nodes
                   (id, type, label, props_json, workspace_id,
                    created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     label=excluded.label,
                     props_json=excluded.props_json,
                     workspace_id=COALESCE(excluded.workspace_id,
                                           v4g_nodes.workspace_id),
                     updated_at=excluded.updated_at""",
                (node_id, node_type, label[:500],
                 dumps_json(props or {}), workspace_id, now, now))
            for alias in {a.strip() for a in (aliases or []) if a and a.strip()}:
                c.execute(
                    """INSERT INTO v4g_aliases(node_id, alias, workspace_id)
                       VALUES (?,?,?)
                       ON CONFLICT(node_id, alias) DO UPDATE SET
                         workspace_id=COALESCE(excluded.workspace_id,
                                               v4g_aliases.workspace_id)""",
                    (node_id, alias[:300], workspace_id))
            c.commit()
            row = c.execute("SELECT * FROM v4g_nodes WHERE id=?",
                            (node_id,)).fetchone()
        return _node_public(row)

    def upsert_edge(self, *, src: str, dst: str, relation: str,
                    weight: float = 1.0,
                    provenance: Mapping[str, Any] | None = None,
                    evidence_link_id: str | None = None,
                    valid_from: str | None = None,
                    valid_to: str | None = None,
                    edge_key: str | None = None) -> dict[str, Any]:
        relation = str(relation or "").lower()
        if relation not in RELATIONS:
            raise ValueError(
                f"relation must be one of {sorted(RELATIONS)}")
        if src == dst:
            raise ValueError("self-edges are not allowed")
        eid = edge_key or edge_id(src, dst, relation, evidence_link_id,
                                  valid_from)
        now = utcnow_iso()
        with self.store._lock:
            c = self.store._conn
            # ensure endpoints exist (defensive; bridge always upserts first)
            for nid in (src, dst):
                if not c.execute("SELECT 1 FROM v4g_nodes WHERE id=?",
                                 (nid,)).fetchone():
                    c.execute(
                        """INSERT INTO v4g_nodes
                           (id, type, label, props_json, created_at,
                            updated_at)
                           VALUES (?,?,?,?,?,?)""",
                        (nid, "entity", nid, "{}", now, now))
            c.execute(
                """INSERT INTO v4g_edges
                   (id, src, dst, relation, weight, provenance_json,
                    evidence_link_id, valid_from, valid_to, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     weight=MAX(v4g_edges.weight, excluded.weight),
                     provenance_json=excluded.provenance_json,
                     valid_to=COALESCE(excluded.valid_to, v4g_edges.valid_to)""",
                (eid, src, dst, relation, float(weight),
                 dumps_json(provenance or {}), evidence_link_id,
                 valid_from, valid_to, now))
            c.commit()
            row = c.execute("SELECT * FROM v4g_edges WHERE id=?",
                            (eid,)).fetchone()
        return _edge_public(row)

    def add_alias(self, node_id: str, alias: str,
                  workspace_id: str | None = None) -> None:
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO v4g_aliases(node_id, alias, workspace_id)
                   VALUES (?,?,?)
                   ON CONFLICT(node_id, alias) DO UPDATE SET
                     workspace_id=COALESCE(excluded.workspace_id,
                                           v4g_aliases.workspace_id)""",
                (node_id, alias[:300], workspace_id))
            self.store._conn.commit()

    def delete_node(self, node_id: str) -> bool:
        with self.store._lock:
            c = self.store._conn
            cur = c.execute("DELETE FROM v4g_nodes WHERE id=?", (node_id,))
            c.commit()
            return cur.rowcount > 0

    def clear_workspace(self, workspace_id: str) -> dict[str, int]:
        """Remove all nodes (and their edges/aliases) for a workspace.

        Nodes with ``workspace_id IS NULL`` are shared/global and are never
        touched. Used by ``v4.graph_rebuild`` before repopulating.
        """
        with self.store._lock:
            c = self.store._conn
            ids = [r[0] for r in c.execute(
                "SELECT id FROM v4g_nodes WHERE workspace_id=?",
                (workspace_id,)).fetchall()]
            if not ids:
                c.commit()
                return {"nodes": 0, "edges": 0}
            marks = ",".join("?" * len(ids))
            edges = c.execute(
                f"SELECT COUNT(*) FROM v4g_edges WHERE src IN ({marks}) "
                f"OR dst IN ({marks})", (*ids, *ids)).fetchone()[0]
            c.execute(f"DELETE FROM v4g_edges WHERE src IN ({marks}) "
                      f"OR dst IN ({marks})", (*ids, *ids))
            c.execute(f"DELETE FROM v4g_aliases WHERE node_id IN ({marks})",
                      ids)
            c.execute(f"DELETE FROM v4g_nodes WHERE id IN ({marks})", ids)
            c.commit()
        return {"nodes": len(ids), "edges": edges}

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------

    def get_node(self, node_id: str) -> dict[str, Any] | None:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM v4g_nodes WHERE id=?", (node_id,)).fetchone()
        return _node_public(row) if row else None

    def find_node(self, label_or_id: str,
                  workspace_id: str | None = None) -> dict[str, Any] | None:
        """Resolve by node id, exact label, or registered alias."""
        value = (label_or_id or "").strip()
        if not value:
            return None
        node = self.get_node(value)
        if node:
            return node
        with self.store._lock:
            c = self.store._conn
            row = c.execute(
                "SELECT n.* FROM v4g_nodes n "
                "JOIN v4g_aliases a ON a.node_id=n.id "
                "WHERE a.alias=? "
                "ORDER BY (n.workspace_id IS NULL) LIMIT 1",
                (value,)).fetchone()
            if row is None:
                row = c.execute(
                    "SELECT * FROM v4g_nodes WHERE label=? "
                    "ORDER BY (workspace_id IS NULL) LIMIT 1",
                    (value,)).fetchone()
        return _node_public(row) if row else None

    def search_nodes(self, query: str = "", *,
                     node_type: str | None = None,
                     workspace_id: str | None = None,
                     limit: int = 50) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        q = (query or "").strip()
        if q:
            clauses.append("(n.label LIKE ? OR a.alias LIKE ?)")
            like = f"%{q}%"
            params.extend([like, like])
        if node_type:
            clauses.append("n.type=?")
            params.append(str(node_type).lower())
        if workspace_id is not None:
            clauses.append("(n.workspace_id=? OR n.workspace_id IS NULL)")
            params.append(workspace_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT DISTINCT n.* FROM v4g_nodes n "
            "LEFT JOIN v4g_aliases a ON a.node_id=n.id "
            f"{where} ORDER BY n.updated_at DESC LIMIT ?")
        params.append(int(limit))
        with self.store._lock:
            rows = self.store._conn.execute(sql, params).fetchall()
        return [_node_public(r) for r in rows]

    def neighbors(self, node_id: str, *,
                  relation: str | None = None,
                  direction: str = "both",
                  workspace_id: str | None = None,
                  limit: int = 200) -> list[dict[str, Any]]:
        """Adjacent edges + the node on the other side.

        ``direction``: ``out`` (src=node), ``in`` (dst=node), ``both``.
        Returns ``[{edge, node}]`` sorted by weight desc.
        """
        direction = direction if direction in ("out", "in", "both") \
            else "both"
        clauses = ["e.relation IS NOT NULL"]
        params: list[Any] = []
        if direction in ("out", "both"):
            out = "e.src=?"
        else:
            out = "1=0"
        if direction in ("in", "both"):
            inn = "e.dst=?"
        else:
            inn = "1=0"
        clauses.append(f"({out} OR {inn})")
        params.extend([node_id, node_id])
        if relation:
            clauses.append("e.relation=?")
            params.append(str(relation).lower())
        if workspace_id is not None:
            clauses.append(
                "(sn.workspace_id=? OR sn.workspace_id IS NULL OR "
                "dn.workspace_id=? OR dn.workspace_id IS NULL)")
            params.extend([workspace_id, workspace_id])
        sql = (
            "SELECT e.*, sn.label AS src_label, dn.label AS dst_label "
            "FROM v4g_edges e "
            "JOIN v4g_nodes sn ON sn.id=e.src "
            "JOIN v4g_nodes dn ON dn.id=e.dst "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY e.weight DESC, e.created_at DESC LIMIT ?")
        params.append(int(limit))
        with self.store._lock:
            rows = self.store._conn.execute(sql, params).fetchall()
        out_rows = []
        for r in rows:
            edge = _edge_public(r)
            other_id = r["dst"] if r["src"] == node_id else r["src"]
            other = self.get_node(other_id)
            if other is None:
                continue
            out_rows.append({"edge": edge, "node": other})
        return out_rows

    def traverse(self, node_id: str, *, depth: int = 2,
                 relation: str | None = None,
                 workspace_id: str | None = None,
                 max_nodes: int = MAX_NODES) -> dict[str, Any]:
        """Depth-limited BFS. Returns ``{root, nodes, edges, layers}``.

        ``layers[i]`` lists node ids exactly ``i`` hops from the root.
        Edges are undirected for traversal unless ``relation`` filters.
        """
        depth = max(1, min(int(depth), MAX_DEPTH))
        with self.store._lock:
            c = self.store._conn
            root = c.execute("SELECT * FROM v4g_nodes WHERE id=?",
                             (node_id,)).fetchone()
            if root is None:
                return {"root": None, "nodes": [], "edges": [], "layers": []}
            seen = {node_id}
            frontier = [node_id]
            layers: list[list[str]] = [[node_id]]
            edge_ids: set[str] = set()
            for _ in range(depth):
                if not frontier or len(seen) >= max_nodes:
                    break
                marks = ",".join("?" * len(frontier))
                rel_clause = "AND e.relation=?" if relation else ""
                params: list[Any] = []
                if relation:
                    params.append(str(relation).lower())
                params.extend(frontier + frontier)
                rows = c.execute(
                    "SELECT e.id, e.src, e.dst FROM v4g_edges e "
                    "WHERE (e.src IN (%s) OR e.dst IN (%s)) %s" % (
                        marks, marks, rel_clause),
                    params).fetchall()
                nxt: list[str] = []
                for r in rows:
                    edge_ids.add(r["id"])
                    other = r["dst"] if r["src"] in frontier else r["src"]
                    if other not in seen:
                        seen.add(other)
                        nxt.append(other)
                        if len(seen) >= max_nodes:
                            break
                frontier = nxt
                if frontier:
                    layers.append(list(frontier))
            id_list = list(seen)
            marks = ",".join("?" * len(id_list))
            node_rows = c.execute(
                f"SELECT * FROM v4g_nodes WHERE id IN ({marks})",
                id_list).fetchall() if id_list else []
            if edge_ids:
                emarks = ",".join("?" * len(edge_ids))
                edge_rows = c.execute(
                    f"SELECT * FROM v4g_edges WHERE id IN ({emarks})",
                    list(edge_ids)).fetchall()
            else:
                edge_rows = []
        nodes = [_node_public(r) for r in node_rows]
        if workspace_id is not None:
            nodes = [n for n in nodes
                     if n["workspace_id"] in (None, workspace_id)]
        return {
            "root": _node_public(root),
            "nodes": nodes,
            "edges": [_edge_public(r) for r in edge_rows],
            "layers": layers,
        }

    def subgraph(self, workspace_id: str, *,
                 node_type: str | None = None,
                 relation: str | None = None,
                 limit: int = 1000) -> dict[str, Any]:
        """All nodes in a workspace (+ edges among them).

        Global nodes (``workspace_id IS NULL``) are included as context but
        flagged; pass ``include_global=False``… (kept simple: always
        included — they are shared vocabulary).
        """
        clauses = ["(n.workspace_id=? OR n.workspace_id IS NULL)"]
        params: list[Any] = [workspace_id]
        if node_type:
            clauses.append("n.type=?")
            params.append(str(node_type).lower())
        node_sql = ("SELECT n.* FROM v4g_nodes n WHERE "
                    + " AND ".join(clauses) + " LIMIT ?")
        params.append(int(limit))
        with self.store._lock:
            c = self.store._conn
            node_rows = c.execute(node_sql, params).fetchall()
            ids = [r["id"] for r in node_rows]
            if ids:
                marks = ",".join("?" * len(ids))
                edge_clauses = [f"e.src IN ({marks}) AND e.dst IN ({marks})"]
                edge_params: list[Any] = list(ids) + list(ids)
                if relation:
                    edge_clauses.append("e.relation=?")
                    edge_params.append(str(relation).lower())
                edge_rows = c.execute(
                    "SELECT e.* FROM v4g_edges e WHERE "
                    + " AND ".join(edge_clauses)
                    + " ORDER BY e.weight DESC LIMIT 5000",
                    edge_params).fetchall()
            else:
                edge_rows = []
        return {"workspace_id": workspace_id,
                "nodes": [_node_public(r) for r in node_rows],
                "edges": [_edge_public(r) for r in edge_rows]}

    def find_path(self, src: str, dst: str, *,
                  max_depth: int = MAX_DEPTH,
                  workspace_id: str | None = None) -> dict[str, Any] | None:
        """Shortest undirected path between two nodes (BFS)."""
        src_id = self._resolve_id(src)
        dst_id = self._resolve_id(dst)
        if not src_id or not dst_id:
            return None
        if src_id == dst_id:
            node = self.get_node(src_id)
            return {"nodes": [node] if node else [], "edges": []} \
                if node else None
        max_depth = max(1, min(int(max_depth), MAX_DEPTH))
        with self.store._lock:
            c = self.store._conn
            prev: dict[str, tuple[str | None, str | None]] = {src_id: (None, None)}
            frontier = [src_id]
            found = False
            for _ in range(max_depth):
                if not frontier or dst_id in prev:
                    break
                marks = ",".join("?" * len(frontier))
                rows = c.execute(
                    "SELECT id, src, dst, relation FROM v4g_edges "
                    f"WHERE src IN ({marks}) OR dst IN ({marks})",
                    frontier + frontier).fetchall()
                nxt = []
                for r in rows:
                    a, b = r["src"], r["dst"]
                    if a in frontier and b not in prev:
                        prev[b] = (a, r["id"])
                        nxt.append(b)
                    elif b in frontier and a not in prev:
                        prev[a] = (b, r["id"])
                        nxt.append(a)
                if dst_id in prev:
                    found = True
                    break
                frontier = nxt
            if not found and dst_id not in prev:
                return None
            # reconstruct
            node_ids: list[str] = []
            edge_ids: list[str] = []
            cur = dst_id
            while cur is not None:
                node_ids.append(cur)
                p, eid = prev.get(cur, (None, None))
                if eid:
                    edge_ids.append(eid)
                cur = p
            node_ids.reverse()
            edge_ids.reverse()
            node_rows = c.execute(
                "SELECT * FROM v4g_nodes WHERE id IN (%s)" %
                ",".join("?" * len(node_ids)), node_ids).fetchall()
            edge_rows = c.execute(
                "SELECT * FROM v4g_edges WHERE id IN (%s)" %
                ",".join("?" * len(edge_ids)), edge_ids).fetchall() \
                if edge_ids else []
        if workspace_id is not None and any(
                n["workspace_id"] not in (None, workspace_id)
                for n in (_node_public(r) for r in node_rows)):
            return None
        return {"nodes": [_node_public(r) for r in node_rows],
                "edges": [_edge_public(r) for r in edge_rows]}

    def _resolve_id(self, value: str) -> str | None:
        node = self.find_node(value)
        return node["id"] if node else None

    def contradictions(self, workspace_id: str | None = None, *,
                       limit: int = 200) -> list[dict[str, Any]]:
        """Edges whose relation contradicts (``contradicts``/``refutes``).

        Each row: ``{edge, src, dst}`` with endpoint nodes inlined — the
        "which sources contradict this claim?" query from §13.1.
        """
        marks = ",".join("?" * len(CONTRADICTION_RELATIONS))
        params: list[Any] = sorted(CONTRADICTION_RELATIONS)
        ws = ""
        if workspace_id is not None:
            ws = (" AND (sn.workspace_id=? OR sn.workspace_id IS NULL "
                  "OR dn.workspace_id=? OR dn.workspace_id IS NULL)")
            params.extend([workspace_id, workspace_id])
        sql = (
            "SELECT e.*, sn.label AS s_label, dn.label AS d_label "
            "FROM v4g_edges e "
            "JOIN v4g_nodes sn ON sn.id=e.src "
            "JOIN v4g_nodes dn ON dn.id=e.dst "
            f"WHERE e.relation IN ({marks}){ws} "
            "ORDER BY e.weight DESC LIMIT ?")
        params.append(int(limit))
        with self.store._lock:
            rows = self.store._conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            edge = _edge_public(r)
            out.append({
                "edge": edge,
                "src": self.get_node(r["src"]),
                "dst": self.get_node(r["dst"]),
            })
        return out

    def stats(self, workspace_id: str | None = None) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if workspace_id is not None:
            clauses.append("(workspace_id=? OR workspace_id IS NULL)")
            params.append(workspace_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.store._lock:
            c = self.store._conn
            nodes = c.execute(
                f"SELECT type, COUNT(*) n FROM v4g_nodes {where} "
                "GROUP BY type", params).fetchall()
            total_nodes = (sum(r["n"] for r in nodes) if workspace_id
                           else c.execute(
                               "SELECT COUNT(*) FROM v4g_nodes"
                           ).fetchone()[0])
            edge_total = c.execute("SELECT COUNT(*) FROM v4g_edges"
                                   ).fetchone()[0]
            by_rel = c.execute(
                "SELECT relation, COUNT(*) n FROM v4g_edges "
                "GROUP BY relation ORDER BY n DESC").fetchall()
            contradictions = c.execute(
                "SELECT COUNT(*) FROM v4g_edges WHERE relation IN (%s)" %
                ",".join("?" * len(CONTRADICTION_RELATIONS)),
                sorted(CONTRADICTION_RELATIONS)).fetchone()[0]
        return {
            "workspace_id": workspace_id,
            "nodes_by_type": {r["type"]: r["n"] for r in nodes},
            "total_nodes": total_nodes,
            "total_edges": edge_total,
            "edges_by_relation": {r["relation"]: r["n"] for r in by_rel},
            "contradictions": contradictions,
        }


def bulk_upsert(service: GraphService,
                nodes: Iterable[Mapping[str, Any]],
                edges: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """Convenience for extractors/bridges: apply node+edge spec lists.

    Node spec keys: ``id`` (or derived via extractor.node_id_for),
    ``type``, ``label``, ``props``, ``workspace_id``, ``aliases``.
    Edge spec keys: ``src``, ``dst``, ``relation``, ``weight``,
    ``provenance``, ``evidence_link_id``, ``valid_from``, ``valid_to``.
    """
    n_count = e_count = 0
    for spec in nodes:
        service.upsert_node(
            node_id=str(spec.get("id") or spec.get("node_id")),
            node_type=str(spec.get("type") or spec.get("node_type")),
            label=str(spec.get("label") or spec.get("name") or ""),
            props=spec.get("props") or spec.get("properties"),
            workspace_id=spec.get("workspace_id"),
            aliases=spec.get("aliases"))
        n_count += 1
    for spec in edges:
        service.upsert_edge(
            src=str(spec.get("src")),
            dst=str(spec.get("dst")),
            relation=str(spec.get("relation")),
            weight=float(spec.get("weight") or 1.0),
            provenance=spec.get("provenance"),
            evidence_link_id=spec.get("evidence_link_id"),
            valid_from=spec.get("valid_from"),
            valid_to=spec.get("valid_to"),
            edge_key=spec.get("edge_key"))
        e_count += 1
    return {"nodes": n_count, "edges": e_count}
