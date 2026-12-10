"""Job-kind contract for ``v4.graph_rebuild``.

Registration is owned by the composition layer (``sydney.jobs_runtime.
make_handlers`` / ``v4`` wiring) — this module only builds the handler,
mirroring ``v4.owis.monitoring.make_tick_handler``.

Payload contract::

    {"workspace_id": "<id>",          # required
     "clear": true,                    # optional: wipe workspace graph first
     "tenant_id": "<id>",              # optional claim filter
     "documents": [...],               # optional inline docs (see bridge)
     "index_path": "...",              # optional RAG index for corpus terms
     "evidence_path": "...",           # optional override of defaults
     "web_sources_path": "..."}        # optional override of defaults

The handler rebuilds the workspace subgraph: extract entities/relations
from claims + documents and populate via the bridge, preserving provenance.
"""
from __future__ import annotations

from ...data_paths import layout_path, store_path
from pathlib import Path
from typing import Any
from collections.abc import Callable, Mapping

from .bridge import import_all
from .service import GraphService

JOB_KIND = "v4.graph_rebuild"


def default_graph_db_path(data_root: str | Path) -> Path:
    """``<data_root>/v4_graph.sqlite3`` — matches v4/http.py conventions."""
    return store_path(data_root, "v4", "v4_graph.sqlite3")


def default_evidence_db_path(data_root: str | Path) -> Path:
    return layout_path(data_root, "evaluation/owis", "owis") / "evidence.sqlite3"


def default_web_sources_db_path(data_root: str | Path) -> Path:
    return layout_path(data_root, "evaluation/owis", "owis") / "web_sources.sqlite3"


def make_handler(service_factory: Callable[[], GraphService], *,
                 data_root: str | Path | None = None,
                 evidence_path: str | Path | None = None,
                 web_sources_path: str | Path | None = None,
                 index_path: str | Path | None = None,
                 extract_entities: bool = True
                 ) -> Callable[[Mapping[str, Any], Any], Mapping[str, Any]]:
    """Build a ``v4.graph_rebuild`` job handler.

    ``service_factory`` is a zero-arg callable returning a GraphService (or
    anything with the same surface) — keeps the handler decoupled from how
    the app wires sqlite paths. When ``data_root`` is given, the OWIS store
    paths default under ``<data_root>/owis/``.

    Signature matches ``sydney.jobs_runtime`` handlers:
    ``handler(payload: Mapping, ctx: JobContext | None = None) -> Mapping``.
    """
    root = Path(data_root) if data_root is not None else None
    ev_path = evidence_path or (
        default_evidence_db_path(root) if root else None)
    ws_path = web_sources_path or (
        default_web_sources_db_path(root) if root else None)
    idx_path = index_path

    def graph_rebuild(payload: Mapping[str, Any],
                      ctx: Any = None) -> Mapping[str, Any]:
        payload = payload or {}
        workspace_id = str(payload.get("workspace_id") or "").strip()
        if not workspace_id:
            raise ValueError(
                f"{JOB_KIND} payload requires 'workspace_id'")

        service = service_factory()
        try:
            cleared = {"nodes": 0, "edges": 0}
            if payload.get("clear"):
                if ctx is not None and hasattr(ctx, "set_progress"):
                    ctx.set_progress("clearing", None)
                cleared = service.clear_workspace(workspace_id)

            documents = payload.get("documents")
            summary = import_all(
                service,
                evidence_path=(payload.get("evidence_path") or ev_path),
                web_sources_path=(payload.get("web_sources_path") or ws_path),
                index_path=(payload.get("index_path") or idx_path),
                documents=documents,
                workspace_id=workspace_id,
                tenant_id=payload.get("tenant_id"),
                extract_entities=bool(payload.get(
                    "extract_entities", extract_entities)),
            )
            summary["cleared"] = cleared
            return {"kind": JOB_KIND, **summary}
        finally:
            close = getattr(service, "close", None)
            if callable(close):
                close()

    return graph_rebuild
