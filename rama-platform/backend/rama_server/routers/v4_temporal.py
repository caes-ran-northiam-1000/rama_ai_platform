"""v4 temporal knowledge — ``/api/v4/temporal/*``.

Thin adapter over ``rama_server.v4.temporal``:

- ``TemporalStore`` — bitemporal facts (world time ``valid_from/to`` ×
  system time ``system_from/to``) in ``<data_root>/v4_temporal.sqlite3``.
  Corrections supersede, never delete; every mutation appends a
  ``v4t_revision_log`` audit row.
- ``FreshnessService`` — OWIS per-data-class TTLs, stale labels and
  cache-key policy (stateless; no storage).

All routes require an authenticated principal and 404 while
``v4_core_v1`` is off. Errors use the ``{code, message, request_id}``
envelope via ``v4http.v4_api`` (``KeyError``→404, ``ValueError``→400 —
which also covers malformed ISO-8601 timestamps and bad data classes).

Workspace scoping (F4): facts carry ``workspace_id`` only (no owner
column; NULL = tenant-global/shared). Non-admin principals are confined
to ``v4http.caller_workspaces`` — their own ``user.workspace_id``/
``user_id`` plus the shared ``"default"`` workspace — plus global rows.
Unscoped list/query params are post-filtered to that set, single-row
reads/writes 404 on foreign workspaces, and ``revision_log`` requires a
``fact_id`` the caller may see. Writes by non-admins with no explicit
``workspace_id`` are stamped with the caller's own workspace instead of
leaving them tenant-global.

Mount (parent-owned)::

    app.include_router(v4_temporal.router)
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..security import Principal
from ..v4 import http as v4http
from ..v4.temporal import (
    DATA_CLASSES,
    FreshnessPolicy,
    FreshnessService,
    TemporalRecord,
    TemporalStore,
)

router = APIRouter(tags=["v4-temporal"])

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# service factories (cached — both are safe to share across requests)
# ---------------------------------------------------------------------------

def _store(request: Request) -> TemporalStore:
    store = getattr(request.app.state, "v4_temporal_store", None)
    if store is None:
        path = Path(request.app.state.settings.data_root) / \
            "v4_temporal.sqlite3"
        store = TemporalStore(path)
        request.app.state.v4_temporal_store = store
    return store


def _freshness(request: Request) -> FreshnessService:
    svc = getattr(request.app.state, "v4_freshness_service", None)
    if svc is None:
        svc = FreshnessService()
        request.app.state.v4_freshness_service = svc
    return svc


def _records(records: list[Any]) -> list[dict[str, Any]]:
    return [r.to_dict() if hasattr(r, "to_dict") else dict(r) for r in records]


# ---------------------------------------------------------------------------
# workspace scoping helpers (F4)
# ---------------------------------------------------------------------------

def _fact_ws_visible(workspace_id: str | None, p: Principal) -> bool:
    """NULL = tenant-global shared scope; named workspaces need membership."""
    return (p.is_admin or workspace_id is None
            or workspace_id in v4http.caller_workspaces(p))


def _visible_records(records: list[Any], p: Principal) -> list[Any]:
    """Post-filter query results to the caller's visible workspaces."""
    if p.is_admin:
        return records
    return [r for r in records
            if _fact_ws_visible(getattr(r, "workspace_id", None), p)]


def _fact_or_404(store: TemporalStore, row_id: str,
                 p: Principal) -> TemporalRecord:
    """Fetch a fact row; 404 on missing *or* foreign-workspace (no leak)."""
    rec = store.get(row_id)  # KeyError -> 404 via v4_api
    if not _fact_ws_visible(rec.workspace_id, p):
        raise HTTPException(status_code=404, detail="Not found.")
    return rec


def _write_workspace(p: Principal, workspace_id: str | None) -> str | None:
    """Validate a caller-chosen write workspace; ``None`` becomes the
    caller's own workspace for non-admins (never silently tenant-global)."""
    v4http.require_workspace_scope(p, workspace_id)
    if workspace_id is None and not p.is_admin:
        raw = p.user.get("workspace_id") if isinstance(p.user, dict) else None
        return str(raw).strip() if raw else p.user_id
    return workspace_id


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class FactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str = Field(min_length=1, max_length=500)
    predicate: str = Field(min_length=1, max_length=500)
    object: Any = None
    valid_from: str | None = Field(default=None, max_length=64)
    valid_to: str | None = Field(default=None, max_length=64)
    system_from: str | None = Field(default=None, max_length=64)
    source_ref: str | None = Field(default=None, max_length=500)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    data_class: str | None = Field(default=None, max_length=80)
    workspace_id: str | None = Field(default=None, max_length=200)
    extra: dict[str, Any] | None = None
    fact_id: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=2000)


class FactCorrect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    object: Any = None
    valid_from: str | None = Field(default=None, max_length=64)
    valid_to: str | None = Field(default=None, max_length=64)
    system_to: str | None = Field(default=None, max_length=64)
    close_world: bool = True
    close_system: bool = True
    source_ref: str | None = Field(default=None, max_length=500)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str | None = Field(default=None, max_length=2000)


class FactRetract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    system_to: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=2000)


# ===========================================================================
# facts
# ===========================================================================

@router.post("/api/v4/temporal/facts", status_code=201)
@v4http.v4_api
def v4_temporal_fact_add(body: FactCreate, request: Request,
                         p: Principal = Auth) -> dict:
    rec = _store(request).add_fact(
        subject=body.subject, predicate=body.predicate, object=body.object,
        valid_from=body.valid_from, valid_to=body.valid_to,
        system_from=body.system_from, source_ref=body.source_ref,
        confidence=body.confidence, data_class=body.data_class,
        workspace_id=_write_workspace(p, body.workspace_id),
        extra=body.extra,
        fact_id=body.fact_id, actor=p.user_id, reason=body.reason)
    return rec.to_dict()


@router.get("/api/v4/temporal/facts")
@v4http.v4_api
def v4_temporal_facts(request: Request,
                      subject: str | None = Query(default=None,
                                                   max_length=500),
                      predicate: str | None = Query(default=None,
                                                    max_length=500),
                      workspace_id: str | None = Query(default=None,
                                                       max_length=200),
                      source_ref: str | None = Query(default=None,
                                                     max_length=500),
                      data_class: str | None = Query(default=None,
                                                     max_length=80),
                      fact_id: str | None = Query(default=None,
                                                  max_length=200),
                      include_inactive: bool = Query(default=False),
                      p: Principal = Auth) -> dict:
    """Current system-time view of believed facts (workspace-scoped)."""
    v4http.require_workspace_scope(p, workspace_id)
    items = _visible_records(_store(request).facts(
        subject=subject, predicate=predicate, workspace_id=workspace_id,
        source_ref=source_ref, data_class=data_class, fact_id=fact_id,
        include_inactive=include_inactive), p)
    return {"items": _records(items), "count": len(items)}


@router.get("/api/v4/temporal/facts/{row_id}")
@v4http.v4_api
def v4_temporal_fact_get(row_id: str, request: Request,
                         p: Principal = Auth) -> dict:
    return _fact_or_404(_store(request), row_id, p).to_dict()


@router.get("/api/v4/temporal/facts/{row_id}/history")
@v4http.v4_api
def v4_temporal_fact_history(row_id: str, request: Request,
                             p: Principal = Auth) -> dict:
    """Every version of the fact this row belongs to, oldest first."""
    store = _store(request)
    rec = _fact_or_404(store, row_id, p)      # 404 via KeyError/HTTPError
    items = _visible_records(store.history(rec.fact_id or row_id), p)
    return {"items": _records(items), "count": len(items)}


@router.post("/api/v4/temporal/facts/{row_id}/correct")
@v4http.v4_api
def v4_temporal_fact_correct(row_id: str, body: FactCorrect,
                             request: Request, p: Principal = Auth) -> dict:
    """Supersede a fact row with corrected fields (never deletes)."""
    store = _store(request)
    _fact_or_404(store, row_id, p)            # ownership gate first
    rec = store.correct_fact(
        row_id, object=body.object, valid_from=body.valid_from,
        valid_to=body.valid_to, system_to=body.system_to,
        close_world=body.close_world, close_system=body.close_system,
        source_ref=body.source_ref, confidence=body.confidence,
        actor=p.user_id, reason=body.reason)
    return rec.to_dict()


@router.post("/api/v4/temporal/facts/{row_id}/retract")
@v4http.v4_api
def v4_temporal_fact_retract(row_id: str, body: FactRetract,
                             request: Request, p: Principal = Auth) -> dict:
    """Retract a fact: belief withdrawn, world history preserved."""
    store = _store(request)
    _fact_or_404(store, row_id, p)            # ownership gate first
    rec = store.retract_fact(
        row_id, system_to=body.system_to, actor=p.user_id,
        reason=body.reason)
    return rec.to_dict()


@router.get("/api/v4/temporal/revision_log")
@v4http.v4_api
def v4_temporal_revision_log(request: Request,
                             fact_id: str | None = Query(default=None,
                                                          max_length=200),
                             limit: int = Query(default=200, ge=1, le=1000),
                             p: Principal = Auth) -> dict:
    store = _store(request)
    if not p.is_admin:
        # The revision log has no workspace column — non-admins may only
        # audit a fact they can see, identified by fact_id.
        if not fact_id:
            raise HTTPException(
                status_code=403,
                detail="revision_log requires 'fact_id' for non-admin users.")
        versions = store.facts(fact_id=fact_id, include_inactive=True)
        if not versions or not all(
                _fact_ws_visible(v.workspace_id, p) for v in versions):
            raise HTTPException(status_code=404, detail="Not found.")
    items = store.revision_log(fact_id=fact_id, limit=limit)
    return {"items": items, "count": len(items)}


# ===========================================================================
# point-in-time queries
# ===========================================================================

@router.get("/api/v4/temporal/as_of")
@v4http.v4_api
def v4_temporal_as_of(request: Request,
                      world_time: str | None = Query(default=None,
                                                      max_length=64),
                      belief_at: str | None = Query(default=None,
                                                    max_length=64),
                      system_time: str | None = Query(default=None,
                                                      max_length=64),
                      subject: str | None = Query(default=None,
                                                   max_length=500),
                      predicate: str | None = Query(default=None,
                                                    max_length=500),
                      workspace_id: str | None = Query(default=None,
                                                       max_length=200),
                      source_ref: str | None = Query(default=None,
                                                     max_length=500),
                      data_class: str | None = Query(default=None,
                                                     max_length=80),
                      p: Principal = Auth) -> dict:
    """Point-in-time consistent view.

    ``world_time`` (required) selects facts true in the world then;
    ``belief_at`` (alias for ``system_time``) selects what the system
    believed then — default now.
    """
    if not world_time:
        raise HTTPException(status_code=400,
                            detail="'world_time' query parameter is required.")
    v4http.require_workspace_scope(p, workspace_id)
    sys_t = belief_at or system_time
    items = _visible_records(_store(request).as_of(
        world_time, sys_t, subject=subject, predicate=predicate,
        workspace_id=workspace_id, source_ref=source_ref,
        data_class=data_class), p)
    return {"items": _records(items), "count": len(items),
            "world_time": world_time, "belief_at": sys_t}


@router.get("/api/v4/temporal/belief_at")
@v4http.v4_api
def v4_temporal_belief_at(request: Request,
                          system_time: str = Query(min_length=1,
                                                   max_length=64),
                          subject: str | None = Query(default=None,
                                                   max_length=500),
                          predicate: str | None = Query(default=None,
                                                    max_length=500),
                          workspace_id: str | None = Query(default=None,
                                                           max_length=200),
                          source_ref: str | None = Query(default=None,
                                                         max_length=500),
                          data_class: str | None = Query(default=None,
                                                         max_length=80),
                          p: Principal = Auth) -> dict:
    """"What did we know at system time T?" — belief reconstruction."""
    v4http.require_workspace_scope(p, workspace_id)
    items = _visible_records(_store(request).belief_at(
        system_time, subject=subject, predicate=predicate,
        workspace_id=workspace_id, source_ref=source_ref,
        data_class=data_class), p)
    return {"items": _records(items), "count": len(items),
            "system_time": system_time}


@router.get("/api/v4/temporal/dependents")
@v4http.v4_api
def v4_temporal_dependents(request: Request,
                           source_ref: str = Query(min_length=1,
                                                   max_length=500),
                           p: Principal = Auth) -> dict:
    """All fact versions citing ``source_ref`` (impact-traversal seed)."""
    items = _visible_records(
        _store(request).dependent_facts(source_ref), p)
    return {"items": _records(items), "count": len(items)}


# ===========================================================================
# freshness (OWIS data-class TTLs / stale labels / cache keys)
# ===========================================================================

@router.get("/api/v4/temporal/freshness/check")
@v4http.v4_api
def v4_freshness_check(request: Request,
                       data_class: str = Query(min_length=1, max_length=80),
                       retrieved_at: str | None = Query(default=None,
                                                         max_length=64),
                       observed_at: str | None = Query(default=None,
                                                        max_length=64),
                       now: str | None = Query(default=None, max_length=64),
                       allow_stale: bool = Query(default=True),
                       max_stale_factor: float = Query(default=2.0, gt=0.0),
                       p: Principal = Auth) -> dict:
    """Freshness verdict for one datum (fresh/stale + stale label)."""
    policy = FreshnessPolicy(allow_stale=allow_stale,
                             max_stale_factor=max_stale_factor)
    verdict = _freshness(request).check(
        data_class, retrieved_at=retrieved_at, observed_at=observed_at,
        now=now, policy=policy)
    return verdict.to_dict()


@router.get("/api/v4/temporal/freshness/ttls")
@v4http.v4_api
def v4_freshness_ttls(request: Request, p: Principal = Auth) -> dict:
    svc = _freshness(request)
    return {"data_classes": list(DATA_CLASSES),
            "ttls": {c: svc.ttl_for(c) for c in DATA_CLASSES}}


@router.get("/api/v4/temporal/freshness/cache_key")
@v4http.v4_api
def v4_freshness_cache_key(request: Request,
                           provider: str = Query(min_length=1, max_length=200),
                           query: str = Query(min_length=1, max_length=4000),
                           locale: str | None = Query(default=None,
                                                      max_length=40),
                           scope: str = Query(default="public",
                                              max_length=200),
                           data_class: str | None = Query(default=None,
                                                          max_length=80),
                           filters: str | None = Query(default=None,
                                                       max_length=8000),
                           p: Principal = Auth) -> dict:
    """OWIS cache key: provider+query+filters+locale+scope(+class).

    ``scope`` MUST be the workspace/tenant id for private data — the key
    never crosses workspaces. ``filters`` accepts a JSON object string.
    """
    parsed_filters: Any = None
    if filters:
        try:
            parsed_filters = json.loads(filters)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400,
                                detail="'filters' must be a JSON object.") \
                from None
    svc = _freshness(request)
    return {
        "cache_key": svc.cache_key(
            provider=provider, query=query, filters=parsed_filters,
            locale=locale, scope=scope, data_class=data_class),
        "parts": svc.cache_key_parts(
            provider=provider, query=query, filters=parsed_filters,
            locale=locale, scope=scope, data_class=data_class),
    }
