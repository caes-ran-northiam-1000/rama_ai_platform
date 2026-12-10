"""Knowledge-graph HTTP surface — ``/api/v4/graph/*``.

Thin adapter over ``rama_server.v4.graph`` (``GraphService`` over the
sqlite adjacency store ``<data_root>/v4_graph.sqlite3``) plus the
``v4.graph_rebuild`` job contract (``v4.graph.jobs.make_handler``).

Gated by ``v4_core_v1`` via ``v4.http`` helpers — 404 while disabled,
same posture as ``routers/v4.py`` / ``v4.studio.routers``. All state is
additive: the graph store is its own file and reads never mutate the
OWIS/evidence stores the bridge imports from.

``POST /rebuild`` enqueues ``v4.graph_rebuild`` on the Sydney durable-job
runtime when one is wired (``app.state._runtime.jobs`` /
``app.state.jobs`` — the handler is registered lazily, mirroring
``v4.studio.routers._studio_jobs``); without a runtime it runs the same
handler inline and reports ``mode: "inline"``. Rebuild is admin-only —
it can clear a workspace subgraph.

Mount (parent-owned)::

    from .routers import v4_graph
    app.include_router(v4_graph.graph_router)
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal
from ..data_paths import knowledge_database_path
from ..v4 import http as v4http
from ..v4.graph import (
    JOB_KIND,
    NODE_TYPES,
    GraphService,
    default_graph_db_path,
    make_handler as graph_make_handler,
)

log = logging.getLogger(__name__)

graph_router = APIRouter(tags=["v4-graph"])
# Convention alias so ``include_router(routers.v4_graph.router)`` also works.
router = graph_router

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# service factories
# ---------------------------------------------------------------------------

def _graph_db_path(request: Request) -> Path:
    """``<data_root>/v4_graph.sqlite3`` — matches ``v4.graph.jobs``."""
    return default_graph_db_path(request.app.state.settings.data_root)


@contextmanager
def _graph_service(request: Request) -> Iterator[GraphService]:
    svc = GraphService(_graph_db_path(request))
    try:
        yield svc
    finally:
        svc.close()


def _knowledge_db(request: Request) -> str | None:
    """Corpus index for term extraction during rebuild (optional)."""
    path = knowledge_database_path(request.app.state.settings.data_root)
    return str(path) if path.exists() else None


def _graph_jobs(request: Request) -> Any | None:
    """Sydney job runtime with the ``v4.graph_rebuild`` handler ensured."""
    rt = getattr(request.app.state, "_runtime", None)
    jobs = getattr(rt, "jobs", None) or getattr(request.app.state, "jobs", None)
    if jobs is None or not hasattr(jobs, "enqueue"):
        return None
    if JOB_KIND not in getattr(jobs, "handlers", {}):
        try:
            settings = request.app.state.settings
            db_path = default_graph_db_path(settings.data_root)
            handler = graph_make_handler(
                lambda: GraphService(db_path),
                data_root=settings.data_root,
                index_path=_knowledge_db(request),
            )
            jobs.handlers.update({JOB_KIND: handler})
            pool = getattr(jobs, "pool", None)
            if pool is not None and hasattr(pool, "handlers"):
                pool.handlers.update({JOB_KIND: handler})
        except Exception:  # noqa: BLE001 - enqueue path is best-effort
            log.warning("could not register %s handler", JOB_KIND,
                        exc_info=True)
            return None
    return jobs


def _rebuild_handler(request: Request):
    """Fresh ``v4.graph_rebuild`` handler for the inline fallback path."""
    settings = request.app.state.settings
    db_path = default_graph_db_path(settings.data_root)
    return graph_make_handler(
        lambda: GraphService(db_path),
        data_root=settings.data_root,
        index_path=_knowledge_db(request),
    )


def _not_found(request: Request):
    """404 envelope — never leak whether an id exists in another scope."""
    return v4http.error_response(request, 404, "not_found", "Not found.")


# ---------------------------------------------------------------------------
# workspace scoping (F3)
#
# The graph store has no owner/tenant columns — only ``workspace_id``
# (NULL = shared/global). There is no workspace-membership store, so
# non-admin principals are confined to ``v4http.caller_workspaces``
# (their own ``user.workspace_id``/``user_id`` plus the shared
# ``"default"`` workspace); admins see everything. Unscoped read params
# resolve to ``"default"`` for non-admins (the same default
# ``GET /api/v4/graph`` already applied) — pass ``workspace_id=<own>``
# explicitly to read a personal workspace. Global (NULL) nodes remain
# visible to everyone, matching the service's ``(ws=? OR NULL)`` reads.
# ---------------------------------------------------------------------------

def _graph_forbidden(request: Request):
    return v4http.error_response(
        request, 403, "forbidden", "Access to this workspace is denied.")


def _scoped_workspace(p: Principal, workspace_id: str | None) -> str | None:
    """Effective workspace for read endpoints where ``None`` means
    *unscoped* (search/traverse/path/contradictions/stats).

    Admins keep the existing ``None`` = all-workspaces semantics;
    non-admins get their validated ``workspace_id`` or ``"default"``
    (never unscoped). Raises 403 on a foreign workspace.
    """
    if p.is_admin:
        return workspace_id
    v4http.require_workspace_scope(p, workspace_id)
    return workspace_id or "default"


def _node_visible(node: dict | None, p: Principal) -> bool:
    """Global (NULL) nodes are shared; named workspaces need membership."""
    if p.is_admin or not isinstance(node, dict):
        return True
    ws = node.get("workspace_id")
    return ws is None or ws in v4http.caller_workspaces(p)


def _scope_graph_result(result: dict, p: Principal,
                        workspace_id: str) -> dict:
    """Post-filter a traverse/path payload to the effective workspace.

    ``GraphService.traverse``/``find_path`` only filter the *node* list by
    workspace — edges and BFS ``layers`` still span foreign workspaces.
    For non-admins we drop edges whose endpoints are not visible and
    prune ``layers`` to visible node ids.
    """
    if p.is_admin:
        return result
    allowed = {None, workspace_id}
    nodes = [n for n in (result.get("nodes") or [])
             if n.get("workspace_id") in allowed]
    root = result.get("root")
    if root is not None and root.get("workspace_id") not in allowed:
        return {"root": None, "nodes": [], "edges": [], "layers": []}
    visible = {n.get("id") for n in nodes}
    if root and root.get("id") is not None \
            and root.get("workspace_id") in allowed:
        visible.add(root.get("id"))
    edges = [e for e in (result.get("edges") or [])
             if e.get("src") in visible and e.get("dst") in visible]
    layers = [[i for i in layer if i in visible]
              for layer in (result.get("layers") or [])]
    return {**result, "nodes": nodes, "edges": edges, "layers": layers}


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class GraphRebuildBody(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=200)
    clear: bool = False
    tenant_id: str | None = Field(default=None, max_length=200)
    documents: list[dict[str, Any]] | None = None
    index_path: str | None = Field(default=None, max_length=1000)
    evidence_path: str | None = Field(default=None, max_length=1000)
    web_sources_path: str | None = Field(default=None, max_length=1000)
    extract_entities: bool = True
    enqueue: bool = True


# ---------------------------------------------------------------------------
# reads
# ---------------------------------------------------------------------------

@graph_router.get("/api/v4/graph")
@v4http.v4_api
def graph_overview(request: Request,
                   workspace_id: str | None = Query(default=None,
                                                    max_length=200),
                   type: str | None = Query(default=None, alias="type",
                                            max_length=40),
                   q: str | None = Query(default=None, alias="q",
                                         max_length=300),
                   limit: int = Query(default=500, ge=1, le=2000),
                   p: Principal = Auth) -> dict:
    """Aggregate graph payload for the explorer UI: {nodes, edges}."""
    ws = workspace_id or "default"
    v4http.require_workspace_scope(p, ws)
    node_type = str(type).lower() if type else None
    if node_type is not None and node_type not in NODE_TYPES:
        return v4http.error_response(
            request, 400, "bad_request",
            f"type must be one of {sorted(NODE_TYPES)}")
    with _graph_service(request) as svc:
        data = svc.subgraph(ws, node_type=node_type, limit=limit)
    nodes = data.get("nodes") or []
    if q:
        needle = q.lower()
        nodes = [n for n in nodes
                 if needle in str(n.get("label", "")).lower()
                 or needle in str(n.get("id", "")).lower()]
    return {"nodes": nodes, "edges": data.get("edges") or [],
            "workspace_id": ws}


@graph_router.get("/api/v4/graph/nodes")
@v4http.v4_api
def graph_nodes(request: Request,
                q: str | None = Query(default=None, alias="q",
                                      max_length=300),
                type: str | None = Query(default=None, alias="type",
                                         max_length=40),
                workspace_id: str | None = Query(default=None,
                                                 max_length=200),
                limit: int = Query(default=50, ge=1, le=200),
                p: Principal = Auth) -> dict:
    node_type = str(type).lower() if type else None
    if node_type is not None and node_type not in NODE_TYPES:
        return v4http.error_response(
            request, 400, "bad_request",
            f"type must be one of {sorted(NODE_TYPES)}")
    ws = _scoped_workspace(p, workspace_id)
    with _graph_service(request) as svc:
        items = svc.search_nodes(q or "", node_type=node_type,
                                 workspace_id=ws, limit=limit)
    return {"items": items, "count": len(items)}


@graph_router.get("/api/v4/graph/nodes/{node_id}")
@v4http.v4_api
def graph_node_get(node_id: str, request: Request,
                   p: Principal = Auth):
    with _graph_service(request) as svc:
        node = svc.get_node(node_id)
        if node is None or not _node_visible(node, p):
            return _not_found(request)
        edges = svc.neighbors(node_id, limit=200)
        if not p.is_admin:
            # neighbors() is workspace-unscoped — drop edges whose far
            # endpoint lives in a foreign workspace.
            edges = [e for e in edges if _node_visible(e.get("node"), p)]
    return {"node": node, "neighbors": edges}


@graph_router.get("/api/v4/graph/traverse")
@v4http.v4_api
def graph_traverse(request: Request,
                   node_id: str = Query(min_length=1, max_length=500),
                   depth: int = Query(default=2, ge=1, le=10),
                   relation: str | None = Query(default=None, max_length=60),
                   workspace_id: str | None = Query(default=None,
                                                    max_length=200),
                   p: Principal = Auth) -> dict:
    ws = _scoped_workspace(p, workspace_id)
    with _graph_service(request) as svc:
        result = svc.traverse(node_id, depth=depth, relation=relation,
                              workspace_id=ws)
    if not p.is_admin:
        result = _scope_graph_result(result, p, str(ws))
        if not result.get("root"):
            return _not_found(request)
    if not result.get("root"):
        return _not_found(request)
    return result


@graph_router.get("/api/v4/graph/path")
@v4http.v4_api
def graph_path(request: Request,
               from_id: str = Query(alias="from", min_length=1,
                                    max_length=500),
               to: str = Query(min_length=1, max_length=500),
               max_depth: int = Query(default=6, ge=1, le=10),
               workspace_id: str | None = Query(default=None,
                                                max_length=200),
               p: Principal = Auth):
    ws = _scoped_workspace(p, workspace_id)
    with _graph_service(request) as svc:
        path = svc.find_path(from_id, to, max_depth=max_depth,
                             workspace_id=ws)
    if path is None:
        return _not_found(request)
    if not p.is_admin:
        # find_path resolves labels unscoped; re-check the returned nodes.
        allowed = {None, str(ws)}
        if any(n.get("workspace_id") not in allowed
               for n in (path.get("nodes") or [])):
            return _not_found(request)
    return path


@graph_router.get("/api/v4/graph/contradictions")
@v4http.v4_api
def graph_contradictions(request: Request,
                         workspace_id: str | None = Query(default=None,
                                                          max_length=200),
                         limit: int = Query(default=200, ge=1, le=500),
                         p: Principal = Auth) -> dict:
    ws = _scoped_workspace(p, workspace_id)
    with _graph_service(request) as svc:
        items = svc.contradictions(workspace_id=ws, limit=limit)
        if not p.is_admin:
            # The service's workspace clause is endpoint-OR — an edge
            # qualifies when EITHER endpoint is in scope, inlining the
            # foreign endpoint's node. Keep only pairs where both
            # endpoints are visible.
            allowed = {None, str(ws)}
            items = [i for i in items
                     if (i.get("src") or {}).get("workspace_id") in allowed
                     and (i.get("dst") or {}).get("workspace_id") in allowed]
    return {"items": items, "count": len(items)}


@graph_router.get("/api/v4/graph/stats")
@v4http.v4_api
def graph_stats(request: Request,
                workspace_id: str | None = Query(default=None,
                                                 max_length=200),
                p: Principal = Auth) -> dict:
    ws = _scoped_workspace(p, workspace_id)
    with _graph_service(request) as svc:
        return svc.stats(workspace_id=ws)


# ---------------------------------------------------------------------------
# rebuild (admin-only — may clear a workspace subgraph)
# ---------------------------------------------------------------------------

@graph_router.post("/api/v4/graph/rebuild")
@v4http.v4_api
def graph_rebuild(body: GraphRebuildBody, request: Request,
                  p: Principal = Auth) -> dict:
    if not p.is_admin:
        return v4http.error_response(
            request, 403, "forbidden",
            "Graph rebuild requires an administrator.")
    payload: dict[str, Any] = {
        "workspace_id": body.workspace_id,
        "clear": body.clear,
        "tenant_id": body.tenant_id or v4http.v4_tenant(request),
        "extract_entities": body.extract_entities,
    }
    for key in ("documents", "index_path", "evidence_path",
                "web_sources_path"):
        value = getattr(body, key)
        if value is not None:
            payload[key] = value

    if body.enqueue:
        jobs = _graph_jobs(request)
        if jobs is not None:
            job = jobs.enqueue(JOB_KIND, payload)
            return {"mode": "job", "kind": JOB_KIND, "job": job}
        log.info("v4 graph job runtime unavailable; rebuilding inline")

    summary = _rebuild_handler(request)(payload, None)
    return {"mode": "inline", **summary}


__all__ = ["graph_router", "router"]
