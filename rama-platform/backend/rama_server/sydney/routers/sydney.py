"""Sydney API router — /api/sydney/*

Feature-flagged overlay routes. All handlers resolve services from
``request.app.state.sydney`` (a ``RamaSydneyRuntime``); nothing here replaces
the existing chat/knowledge paths. Mutating routes require authentication and
CSRF like the rest of the API.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...security import Principal, require_admin, require_user
from ..integration import RamaSydneyRuntime

router = APIRouter()


def _runtime(request: Request) -> RamaSydneyRuntime:
    rt = getattr(request.app.state, "sydney", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="Sydney overlay is not enabled.")
    return rt


def _flag(rt: RamaSydneyRuntime, name: str) -> None:
    if not rt.flags.get(name):
        raise HTTPException(status_code=404, detail="Sydney feature is disabled.")


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=8, ge=1, le=50)
    collection_ids: list[str] = Field(default_factory=list, max_length=50)


class RetrieveResponse(BaseModel):
    query_plan: dict[str, Any]
    records: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    source_ids: list[str]


class CitationRequest(BaseModel):
    answer: str = Field(max_length=100000)
    allowed_ids: list[str] = Field(default_factory=list, max_length=200)


@router.post("/retrieve", response_model=RetrieveResponse)
async def retrieve(body: RetrieveRequest, request: Request,
                   p: Principal = Depends(require_user)) -> RetrieveResponse:
    rt = _runtime(request)
    _flag(rt, "sydney_rag_v1")
    _sydney_rate_limit(request, p)
    collections = _scoped_collections(request, p, body.collection_ids)
    result = await rt.shadow_retrieve(body.query, collections, top_k=body.top_k)
    rt.metrics.increment("retrievals")
    return RetrieveResponse(**{k: result[k] for k in
                               ("query_plan", "records", "conflicts", "source_ids")})


def _scoped_collections(request: Request, p: Principal, requested: list[str]) -> list[str]:
    from ...routers.chat import visible_collection_ids  # reuse authz scoping
    return visible_collection_ids(request, p, requested or None)


def _sydney_rate_limit(request: Request, p: Principal) -> None:
    """Persistent limiter for /api/sydney/* when the flag is on."""
    rt = getattr(request.app.state, "sydney", None)
    if rt is None:
        return
    if not rt.rate_limit_allow(p.user_id, request.url.path, 120):
        raise HTTPException(status_code=429, detail="Rate limit exceeded.")


@router.post("/citations/validate")
def validate_citations(body: CitationRequest, request: Request,
                       p: Principal = Depends(require_user)) -> dict:
    rt = _runtime(request)
    _flag(rt, "sydney_rag_v1")
    return rt.validate_answer_citations(body.answer, body.allowed_ids)


class JobEnqueueRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=200)


@router.get("/jobs")
def sydney_jobs_status(request: Request,
                       p: Principal = Depends(require_admin)) -> dict:
    rt = _runtime(request)
    _flag(rt, "sydney_jobs_v1")
    _sydney_rate_limit(request, p)
    jobs = rt.jobs
    if jobs is None:
        raise HTTPException(status_code=503, detail="Sydney job runtime unavailable.")
    return jobs.status()


@router.post("/jobs")
def sydney_jobs_enqueue(body: JobEnqueueRequest, request: Request,
                        p: Principal = Depends(require_admin)) -> dict:
    rt = _runtime(request)
    _flag(rt, "sydney_jobs_v1")
    _sydney_rate_limit(request, p)
    jobs = rt.jobs
    if jobs is None:
        raise HTTPException(status_code=503, detail="Sydney job runtime unavailable.")
    try:
        return jobs.enqueue(body.kind, body.payload,
                            idempotency_key=body.idempotency_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/jobs/{job_id}/cancel")
def sydney_job_cancel(job_id: str, request: Request,
                      p: Principal = Depends(require_admin)) -> dict:
    """Cancel a QUEUED sydney job. Running jobs are not interruptible."""
    rt = _runtime(request)
    _flag(rt, "sydney_jobs_v1")
    _sydney_rate_limit(request, p)
    jobs = rt.jobs
    if jobs is None:
        raise HTTPException(status_code=503, detail="Sydney job runtime unavailable.")
    try:
        return jobs.cancel(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/config")
def sydney_config(request: Request) -> dict:
    """Public flag map + overlay version (no secrets, no auth required)."""
    rt = _runtime(request)
    return {"version": "sydney-1",
            "flags": {k: bool(v) for k, v in rt.flags.items()}}


@router.get("/health")
def sydney_health(request: Request) -> dict:
    rt = _runtime(request)
    if not rt.flags.get("sydney_health_v1", True):
        raise HTTPException(status_code=404, detail="Sydney health is disabled.")
    snapshot = rt.health.snapshot()
    return {"sydney": True, "version": "sydney-1",
            "ready": snapshot.get("status") == "healthy",
            **snapshot}


@router.get("/metrics")
def sydney_metrics(request: Request) -> dict:
    rt = _runtime(request)
    if not rt.flags.get("sydney_metrics_v1", True):
        raise HTTPException(status_code=404, detail="Sydney metrics are disabled.")
    body = {"sydney": True, **rt.metrics.as_dict()}
    # additive: per-kind succeeded/failed job counters over the last 24h
    try:
        body["jobs_window"] = rt.job_metrics_window(24)
    except Exception:  # noqa: BLE001 - metrics must never 500 on probe failure
        body["jobs_window"] = {"window_hours": 24, "kinds": {}}
    return body
