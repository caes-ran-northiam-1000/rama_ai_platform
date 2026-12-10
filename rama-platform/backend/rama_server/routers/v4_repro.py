"""v4 reproducibility records — ``/api/v4/repro/*``.

Thin adapter over ``rama_server.v4.repro.ReproService`` (record store +
exact-replay / repeat-updated / independent-validation analysis). All
state lives in ``<data_root>/v4_repro.sqlite3``; the service owns a
sqlite connection so it is opened per request (context manager), same
pattern as ``v4http.mission_service``.

Scoping: every record carries ``tenant_id`` — list queries are forced to
``v4_tenant(request)`` and single-record reads/actions 404 when the
record belongs to another tenant (no existence leak). ``owner_id``
defaults to the caller on create and is enforced on every read/action:
non-admins only reach records they own (``owner_id`` NULL — rows
predating owner tracking — stays visible as shared legacy data);
admins see the whole tenant. ``workspace_id`` post-filters lists.

All routes require an authenticated principal and 404 while
``v4_core_v1`` is off. Errors use the ``{code, message, request_id}``
envelope via ``v4http.v4_api`` (``KeyError``→404, ``ValueError``→400).

Mount (parent-owned)::

    app.include_router(v4_repro.router)
"""
from __future__ import annotations

from ..data_paths import store_path
from contextlib import contextmanager
from typing import Any
from collections.abc import Iterator

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..security import Principal
from ..v4 import http as v4http

router = APIRouter(tags=["v4-repro"])

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# service factory
# ---------------------------------------------------------------------------

@contextmanager
def _repro_service(request: Request) -> Iterator[Any]:
    """Per-request ``ReproService`` over ``<data_root>/v4_repro.sqlite3``."""
    from ..v4.repro import ReproService

    path = store_path(request.app.state.settings.data_root, "v4", "v4_repro.sqlite3")
    with ReproService(path) as svc:
        yield svc


def _tenant(request: Request) -> str:
    return v4http.v4_tenant(request)


def _scoped_get(svc: Any, request: Request, record_id: str,
                p: Principal) -> dict[str, Any]:
    """Fetch a record, 404ing on missing, foreign-tenant or
    foreign-owned rows (owner check: F5)."""
    record = svc.get_or_none(record_id)
    if record is None or record.get("tenant_id") != _tenant(request):
        raise HTTPException(status_code=404, detail="Not found.")
    owner = record.get("owner_id")
    if not p.is_admin and owner is not None and owner != p.user_id:
        raise HTTPException(status_code=404, detail="Not found.")
    return record


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class ReproRecordBody(BaseModel):
    """Free-form record payload — ``ReproRecord`` context keys are open."""

    model_config = ConfigDict(extra="allow")


class ReproIntervention(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=20000)
    detail: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# records
# ---------------------------------------------------------------------------

@router.post("/api/v4/repro/records", status_code=201)
@v4http.v4_api
def v4_repro_create(body: ReproRecordBody, request: Request,
                    p: Principal = Auth) -> dict:
    payload = body.model_dump()
    # Server-owned scoping fields: non-admins cannot claim another
    # tenant/owner; admins may record on behalf via explicit owner_id.
    payload["tenant_id"] = _tenant(request)
    if not (p.is_admin and payload.get("owner_id")):
        payload["owner_id"] = p.user_id
    with _repro_service(request) as svc:
        return svc.create(payload)


@router.get("/api/v4/repro/records/diff")
@v4http.v4_api
def v4_repro_diff(request: Request,
                  from_: str | None = Query(default=None, alias="from",
                                            max_length=200),
                  to: str | None = Query(default=None, max_length=200),
                  p: Principal = Auth) -> dict:
    """Section-by-section diff of two stored records (``?from=&to=``)."""
    if not from_ or not to:
        raise HTTPException(status_code=400,
                            detail="Both 'from' and 'to' record ids are required.")
    with _repro_service(request) as svc:
        _scoped_get(svc, request, from_, p)
        _scoped_get(svc, request, to, p)
        return svc.diff(from_, to)


@router.get("/api/v4/repro/records")
@v4http.v4_api
def v4_repro_list(request: Request,
                  kind: str | None = Query(default=None, max_length=80),
                  status: str | None = Query(default=None, max_length=40),
                  correlation_id: str | None = Query(default=None,
                                                     max_length=200),
                  run_ref: str | None = Query(default=None, max_length=200),
                  inputs_hash: str | None = Query(default=None, max_length=128),
                  workspace_id: str | None = Query(default=None,
                                                   max_length=200),
                  cursor: str | None = Query(default=None, max_length=400),
                  limit: int = Query(default=25, ge=1, le=100),
                  p: Principal = Auth) -> dict:
    with _repro_service(request) as svc:
        result = svc.list(kind=kind, tenant_id=_tenant(request),
                          status=status, correlation_id=correlation_id,
                          run_ref=run_ref, inputs_hash=inputs_hash,
                          cursor=cursor, limit=limit)
    if workspace_id is not None:
        result["items"] = [r for r in result.get("items", [])
                           if r.get("workspace_id") == workspace_id]
    if not p.is_admin:
        # owner_id NULL = legacy/shared rows stay visible to all.
        result["items"] = [r for r in result.get("items", [])
                           if r.get("owner_id") in (None, p.user_id)]
    result["count"] = len(result.get("items", []))
    return result


@router.get("/api/v4/repro/records/{record_id}")
@v4http.v4_api
def v4_repro_get(record_id: str, request: Request,
                 p: Principal = Auth) -> dict:
    with _repro_service(request) as svc:
        return _scoped_get(svc, request, record_id, p)


@router.post("/api/v4/repro/records/{record_id}/intervention")
@v4http.v4_api
def v4_repro_intervention(record_id: str, body: ReproIntervention,
                          request: Request, p: Principal = Auth) -> dict:
    """Append a human intervention/edit/approval note to a record."""
    intervention: dict[str, Any] = dict(body.detail or {})
    if body.kind:
        intervention.setdefault("kind", body.kind)
    if body.note:
        intervention.setdefault("note", body.note)
    if not intervention:
        raise HTTPException(status_code=400,
                            detail="Intervention requires kind, note or detail.")
    with _repro_service(request) as svc:
        _scoped_get(svc, request, record_id, p)
        return svc.add_intervention(record_id, intervention,
                                    actor=p.user_id)


@router.post("/api/v4/repro/records/{record_id}/exact_replay")
@v4http.v4_api
def v4_repro_exact_replay(record_id: str, request: Request,
                          run: dict[str, Any] = Body(..., embed=False),
                          p: Principal = Auth) -> dict:
    """Compare a stored record against a fresh run (exact-replay mode)."""
    with _repro_service(request) as svc:
        _scoped_get(svc, request, record_id, p)
        return svc.exact_replay(record_id, run)


@router.post("/api/v4/repro/records/{record_id}/repeat_updated")
@v4http.v4_api
def v4_repro_repeat_updated(record_id: str, request: Request,
                            run: dict[str, Any] = Body(..., embed=False),
                            p: Principal = Auth) -> dict:
    """Diff a stored record against a re-run after source updates."""
    with _repro_service(request) as svc:
        _scoped_get(svc, request, record_id, p)
        return svc.repeat_updated(record_id, run)


@router.get("/api/v4/repro/records/{record_id}/validation")
@v4http.v4_api
def v4_repro_validation(record_id: str, request: Request,
                        p: Principal = Auth) -> dict:
    """Independent-validation checklist for a stored record."""
    with _repro_service(request) as svc:
        _scoped_get(svc, request, record_id, p)
        return svc.validation_checklist(record_id)
