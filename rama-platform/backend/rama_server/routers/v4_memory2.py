"""v4 decision records — ``/api/v4/memory/decisions*``.

Thin adapter over ``rama_server.v4.memory.decisions.DecisionStore``
(spec: master-v4 §17 — what was considered, evidence, assumptions,
approvers, rationale, outcomes, review dates, reversal conditions).
Decisions share the scoped-memory sqlite file (``v4_memory.sqlite3``)
and the same actor model as ``routers/v4.py`` memory routes: the actor
mapping comes from ``v4.http.memory_actor`` (``user_id``/``org_id``/
``project_id``/``role``), and read/write authorization inside the store
already 404s (never leaks) on out-of-scope access.

All routes require an authenticated principal and 404 while
``v4_core_v1`` is off (``v4http.require_v4_user``). Errors use the
``{code, message, request_id}`` envelope via ``v4http.v4_api`` —
``MemoryNotFoundError``→404, ``MemoryAccessError``→403, ``ValueError``→400
are already mapped there; illegal status transitions surface as 400
``bad_request`` (the store raises ``ValueError`` for those).

MOUNT ORDER WARNING: ``routers/v4.py`` owns ``GET /api/v4/memory/{memory_id}``.
If this router is included *after* ``v4.router``, ``GET
/api/v4/memory/decisions`` is shadowed (``memory_id="decisions"`` → 404).
Mount this router BEFORE ``routers.v4`` (or accept that only the
sub-paths ``/decisions/{id}...`` resolve). Parent-owned mount line::

    app.include_router(v4_memory2.router)   # before v4.router
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..security import Principal
from ..v4 import http as v4http
from ..v4.memory.decisions import DECISION_STATUSES, DecisionStore

router = APIRouter(tags=["v4-memory2"])

Auth = Depends(v4http.require_v4_user)

_SCOPE_PATTERN = "^(personal|project|org)$"


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class DecisionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    question: str = Field(default="", max_length=20000)
    context: str = Field(default="", max_length=100000)
    options: list[Any] | None = None
    evidence: list[Any] | None = None
    tradeoffs: str = Field(default="", max_length=20000)
    recommendation: str = Field(default="", max_length=20000)
    rationale: str = Field(default="", max_length=20000)
    scope: str = Field(default="project", pattern=_SCOPE_PATTERN)
    workspace_id: str | None = Field(default=None, max_length=200)
    org_id: str | None = Field(default=None, max_length=200)
    risks: str = Field(default="", max_length=20000)
    reversal_conditions: str = Field(default="", max_length=20000)
    follow_ups: list[Any] | None = None
    related_mission_id: str | None = Field(default=None, max_length=200)
    related_document_ids: list[str] | None = None
    revisit_date: str | None = Field(default=None, max_length=64)


class DecisionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=300)
    question: str | None = Field(default=None, max_length=20000)
    context: str | None = Field(default=None, max_length=100000)
    options: list[Any] | None = None
    evidence: list[Any] | None = None
    tradeoffs: str | None = Field(default=None, max_length=20000)
    recommendation: str | None = Field(default=None, max_length=20000)
    rationale: str | None = Field(default=None, max_length=20000)
    risks: str | None = Field(default=None, max_length=20000)
    reversal_conditions: str | None = Field(default=None, max_length=20000)
    follow_ups: list[Any] | None = None
    related_mission_id: str | None = Field(default=None, max_length=200)
    related_document_ids: list[str] | None = None
    revisit_date: str | None = Field(default=None, max_length=64)


class DecisionTransition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: str | None = Field(default=None, max_length=40)
    to_status: str | None = Field(default=None, max_length=40)
    decision_text: str | None = Field(default=None, max_length=100000)
    rationale: str | None = Field(default=None, max_length=20000)
    approvers: list[str] | None = None
    outcome: str | None = Field(default=None, max_length=20000)


class DecisionOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: str = Field(min_length=1, max_length=20000)


class DecisionSupersede(BaseModel):
    model_config = ConfigDict(extra="forbid")

    by_decision_id: str = Field(min_length=1, max_length=200)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _store(request: Request) -> DecisionStore:
    """Cached ``DecisionStore`` over the shared ``v4_memory.sqlite3`` file."""
    store = getattr(request.app.state, "v4_decision_store", None)
    if store is None:
        store = DecisionStore(v4http.v4_memory_db_path(request))
        request.app.state.v4_decision_store = store
    return store


def _actor(request: Request, p: Principal, *,
           org_id: str | None = None,
           project_id: str | None = None) -> dict[str, Any]:
    return v4http.memory_actor(p, org_id=org_id, project_id=project_id,
                               request=request)


# ---------------------------------------------------------------------------
# decisions — static sub-paths first (``{decision_id}`` must not shadow them)
# ---------------------------------------------------------------------------

@router.get("/api/v4/memory/decisions/due")
@v4http.v4_api
def v4_decisions_due(request: Request,
                     on_or_before: str | None = Query(default=None,
                                                      max_length=64),
                     org_id: str | None = Query(default=None, max_length=200),
                     project_id: str | None = Query(default=None,
                                                    max_length=200),
                     p: Principal = Auth) -> dict:
    """Decisions whose ``revisit_date`` is due for review."""
    actor = _actor(request, p, org_id=org_id, project_id=project_id)
    items = _store(request).due_for_review(actor, on_or_before=on_or_before)
    return {"items": items, "count": len(items)}


@router.get("/api/v4/memory/decisions/export")
@v4http.v4_api
def v4_decisions_export(request: Request,
                        scope: str | None = Query(default=None,
                                                   pattern=_SCOPE_PATTERN),
                        org_id: str | None = Query(default=None,
                                                   max_length=200),
                        project_id: str | None = Query(default=None,
                                                       max_length=200),
                        p: Principal = Auth) -> dict:
    actor = _actor(request, p, org_id=org_id, project_id=project_id)
    return _store(request).export(actor, scope=scope)


@router.get("/api/v4/memory/decisions")
@v4http.v4_api
def v4_decisions_list(request: Request,
                      scope: str | None = Query(default=None,
                                                 pattern=_SCOPE_PATTERN),
                      status: str | None = Query(default=None, max_length=40),
                      limit: int = Query(default=200, ge=1, le=1000),
                      offset: int = Query(default=0, ge=0),
                      org_id: str | None = Query(default=None, max_length=200),
                      project_id: str | None = Query(default=None,
                                                     max_length=200),
                      p: Principal = Auth) -> dict:
    actor = _actor(request, p, org_id=org_id, project_id=project_id)
    items = _store(request).list(actor, scope=scope, status=status,
                                 limit=limit, offset=offset)
    return {"items": items, "count": len(items)}


@router.post("/api/v4/memory/decisions", status_code=201)
@v4http.v4_api
def v4_decisions_create(body: DecisionCreate, request: Request,
                        p: Principal = Auth) -> dict:
    actor = _actor(request, p, org_id=body.org_id,
                   project_id=body.workspace_id)
    return _store(request).create(
        actor, body.title,
        question=body.question, context=body.context, options=body.options,
        evidence=body.evidence, tradeoffs=body.tradeoffs,
        recommendation=body.recommendation, rationale=body.rationale,
        scope=body.scope, workspace_id=body.workspace_id, org_id=body.org_id,
        risks=body.risks, reversal_conditions=body.reversal_conditions,
        follow_ups=body.follow_ups,
        related_mission_id=body.related_mission_id,
        related_document_ids=body.related_document_ids,
        revisit_date=body.revisit_date,
    )


@router.get("/api/v4/memory/decisions/{decision_id}")
@v4http.v4_api
def v4_decisions_get(decision_id: str, request: Request,
                     org_id: str | None = Query(default=None, max_length=200),
                     project_id: str | None = Query(default=None,
                                                    max_length=200),
                     p: Principal = Auth) -> dict:
    actor = _actor(request, p, org_id=org_id, project_id=project_id)
    return _store(request).get(actor, decision_id)


@router.patch("/api/v4/memory/decisions/{decision_id}")
@v4http.v4_api
def v4_decisions_patch(decision_id: str, body: DecisionPatch,
                       request: Request,
                       org_id: str | None = Query(default=None,
                                                  max_length=200),
                       project_id: str | None = Query(default=None,
                                                      max_length=200),
                       p: Principal = Auth) -> dict:
    actor = _actor(request, p, org_id=org_id, project_id=project_id)
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update.")
    return _store(request).update(actor, decision_id, **fields)


@router.post("/api/v4/memory/decisions/{decision_id}/transition")
@v4http.v4_api
def v4_decisions_transition(decision_id: str, body: DecisionTransition,
                            request: Request,
                            org_id: str | None = Query(default=None,
                                                       max_length=200),
                            project_id: str | None = Query(default=None,
                                                           max_length=200),
                            p: Principal = Auth) -> dict:
    to_status = body.to or body.to_status
    if not to_status:
        raise HTTPException(status_code=400,
                            detail="'to' (or 'to_status') is required.")
    if to_status not in DECISION_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"status must be one of {sorted(DECISION_STATUSES)}")
    actor = _actor(request, p, org_id=org_id, project_id=project_id)
    return _store(request).transition(
        actor, decision_id, to_status,
        decision_text=body.decision_text, rationale=body.rationale,
        approvers=body.approvers, outcome=body.outcome,
    )


@router.post("/api/v4/memory/decisions/{decision_id}/outcome")
@v4http.v4_api
def v4_decisions_outcome(decision_id: str, body: DecisionOutcome,
                         request: Request,
                         org_id: str | None = Query(default=None,
                                                    max_length=200),
                         project_id: str | None = Query(default=None,
                                                        max_length=200),
                         p: Principal = Auth) -> dict:
    actor = _actor(request, p, org_id=org_id, project_id=project_id)
    return _store(request).record_outcome(actor, decision_id,
                                          outcome=body.outcome)


@router.post("/api/v4/memory/decisions/{decision_id}/supersede")
@v4http.v4_api
def v4_decisions_supersede(decision_id: str, body: DecisionSupersede,
                           request: Request,
                           org_id: str | None = Query(default=None,
                                                      max_length=200),
                           project_id: str | None = Query(default=None,
                                                          max_length=200),
                           p: Principal = Auth) -> dict:
    actor = _actor(request, p, org_id=org_id, project_id=project_id)
    return _store(request).supersede(actor, decision_id,
                                     body.by_decision_id)
