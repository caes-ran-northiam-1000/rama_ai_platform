"""Analysis HTTP surface — ``/api/v4/analysis/*`` + ``/api/v4/analytics/*``.

Thin adapter over ``rama_server.v4.analysis`` (``AnalysisService`` facade:
``CorpusAnalytics`` / ``CitationAnalytics`` read-only analytics, the
template-only ``AnalysisQueryRunner``, and ``SavedAnalysisStore`` for named
saved queries persisted in ``<data_root>/v4_analysis.sqlite3``).

Gated by ``v4_core_v1`` via ``v4.http`` helpers — 404 while disabled.
Analytics reads open the knowledge/projects stores ``mode=ro`` with
``PRAGMA query_only``; the only writes are explicit saved-analysis
create/delete, which are owner-scoped (admins see all).

Error mapping: ``UnknownTemplateError`` is a ``KeyError`` and
``InvalidParamsError`` a ``ValueError`` — both already covered by
``v4http.domain_error`` (404 ``not_found`` / 400 ``bad_request``).

Mount (parent-owned)::

    from .routers import v4_analysis
    app.include_router(v4_analysis.analysis_router)
"""
from __future__ import annotations

from ..data_paths import store_path
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal
from ..data_paths import knowledge_database_path
from ..v4 import http as v4http
from ..v4.analysis import AnalysisService

log = logging.getLogger(__name__)

analysis_router = APIRouter(tags=["v4-analysis"])
# Convention alias so ``include_router(routers.v4_analysis.router)`` also works.
router = analysis_router

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# service factory — cached on app.state (read-mostly + TTL query cache)
# ---------------------------------------------------------------------------

def _analysis_service(request: Request) -> AnalysisService:
    svc = getattr(request.app.state, "v4_analysis_service", None)
    if svc is None:
        root = Path(request.app.state.settings.data_root)
        knowledge_db = knowledge_database_path(root)
        projects_db = store_path(root, "sydney", "sydney_projects.sqlite3")
        svc = AnalysisService(
            # Pass explicit paths only when present — the service falls back
            # to its own platform-data defaults otherwise.
            knowledge_db_path=knowledge_db if knowledge_db.exists() else None,
            projects_db_path=projects_db if projects_db.exists() else None,
            analysis_db_path=store_path(root, "v4", "v4_analysis.sqlite3"),
        )
        request.app.state.v4_analysis_service = svc
    return svc


def _not_found(request: Request):
    """404 envelope — never leak whether a saved id exists for another owner."""
    return v4http.error_response(request, 404, "not_found", "Not found.")


def _visible_saved(request: Request, p: Principal, saved: dict | None):
    """Owner check for saved analyses; returns the dict or None (404)."""
    if saved is None:
        return None
    if p.is_admin:
        return saved
    owner = saved.get("owner_id")
    if owner is not None and owner != p.user_id:
        return None
    return saved


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class AnalysisRunBody(BaseModel):
    template: str = Field(min_length=1, max_length=200)
    params: dict[str, Any] | None = None
    use_cache: bool = True


class SavedCreate(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    template: str = Field(min_length=1, max_length=200)
    params: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# templates + query runner
# ---------------------------------------------------------------------------

@analysis_router.get("/api/v4/analysis/templates")
@v4http.v4_api
def analysis_templates(request: Request,
                       p: Principal = Auth) -> dict:
    return _analysis_service(request).list_templates()


@analysis_router.post("/api/v4/analysis/run")
@v4http.v4_api
def analysis_run(body: AnalysisRunBody, request: Request,
                 p: Principal = Auth) -> dict:
    return _analysis_service(request).run_query(
        body.template, body.params, use_cache=body.use_cache)


# ---------------------------------------------------------------------------
# saved analyses (owner-scoped writes)
# ---------------------------------------------------------------------------

@analysis_router.get("/api/v4/analysis/saved")
@v4http.v4_api
def analysis_saved_list(request: Request,
                        owner_id: str | None = Query(default=None,
                                                     max_length=200),
                        p: Principal = Auth) -> dict:
    # Non-admins only ever see their own saved analyses.
    effective_owner = owner_id if p.is_admin else p.user_id
    return _analysis_service(request).list_saved(owner_id=effective_owner)


@analysis_router.post("/api/v4/analysis/saved", status_code=201)
@v4http.v4_api
def analysis_saved_create(body: SavedCreate, request: Request,
                          p: Principal = Auth):
    saved = _analysis_service(request).save_analysis(
        body.name, body.template, body.params, owner_id=p.user_id)
    return saved


@analysis_router.get("/api/v4/analysis/saved/{analysis_id}")
@v4http.v4_api
def analysis_saved_get(analysis_id: str, request: Request,
                       p: Principal = Auth):
    saved = _visible_saved(request, p,
                           _analysis_service(request).get_saved(analysis_id))
    if saved is None:
        return _not_found(request)
    return saved


@analysis_router.post("/api/v4/analysis/saved/{analysis_id}/run")
@v4http.v4_api
def analysis_saved_run(analysis_id: str, request: Request,
                       use_cache: bool = Query(default=True),
                       p: Principal = Auth):
    svc = _analysis_service(request)
    saved = _visible_saved(request, p, svc.get_saved(analysis_id))
    if saved is None:
        return _not_found(request)
    return svc.run_saved(analysis_id, use_cache=use_cache)


@analysis_router.delete("/api/v4/analysis/saved/{analysis_id}")
@v4http.v4_api
def analysis_saved_delete(analysis_id: str, request: Request,
                          p: Principal = Auth) -> dict:
    svc = _analysis_service(request)
    saved = _visible_saved(request, p, svc.get_saved(analysis_id))
    if saved is None:
        return _not_found(request)
    svc.delete_saved(analysis_id)
    return {"deleted": True, "analysis_id": analysis_id}


# ---------------------------------------------------------------------------
# analytics dashboards — read-only CorpusAnalytics / CitationAnalytics
# ---------------------------------------------------------------------------

@analysis_router.get("/api/v4/analytics/summary")
@v4http.v4_api
def analytics_summary(request: Request, p: Principal = Auth) -> dict:
    svc = _analysis_service(request)
    return {
        "corpus": svc.corpus_summary(),
        "citations": svc.citation_summary(),
    }


@analysis_router.get("/api/v4/analytics/corpus")
@v4http.v4_api
def analytics_corpus(request: Request, p: Principal = Auth) -> dict:
    return _analysis_service(request).corpus_summary()


@analysis_router.get("/api/v4/analytics/citations")
@v4http.v4_api
def analytics_citations(request: Request, p: Principal = Auth) -> dict:
    return _analysis_service(request).citation_summary()


__all__ = ["analysis_router", "router"]
