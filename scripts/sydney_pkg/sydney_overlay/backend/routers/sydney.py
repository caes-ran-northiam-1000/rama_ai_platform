"""Sydney API router.

This router is intentionally dependency-light. It exposes retrieval planning,
citation validation, conflict review, health, metrics, and job status.

Wire it into the active FastAPI application:

    from rama_server.sydney.routers.sydney import router as sydney_router
    app.include_router(sydney_router, prefix="/api/sydney")
"""
from __future__ import annotations

from typing import Any, Mapping

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...core_rag.sydney_citations import CitationValidator
from ...core_rag.sydney_conflicts import ConflictDetector
from ...core_rag.sydney_query import SydneyQueryPlanner
from ...core_rag.sydney_retrieval import SydneyRetriever
from ...platform_hardening.sydney_health import HealthRegistry
from ...platform_hardening.sydney_metrics import SydneyMetrics

router = APIRouter()
metrics = SydneyMetrics()
health = HealthRegistry()
query_planner = SydneyQueryPlanner(max_expansions=2)
conflict_detector = ConflictDetector()


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=8, ge=1, le=50)
    lexical_limit: int = Field(default=40, ge=1, le=500)
    vector_limit: int = Field(default=40, ge=1, le=500)
    conversation_context: str = Field(default="", max_length=8000)


class RetrieveResponse(BaseModel):
    query_plan: dict[str, Any]
    records: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]


class CitationRequest(BaseModel):
    answer: str = Field(max_length=100000)
    allowed_ids: list[str] = Field(default_factory=list, max_length=200)


@router.post("/retrieve", response_model=RetrieveResponse)
def retrieve(request: RetrieveRequest) -> RetrieveResponse:
    retriever = getattr(router.state, "sydney_retriever", None)
    if retriever is None:
        raise HTTPException(status_code=503, detail="Sydney retriever is not configured")

    plan = query_planner.plan(request.query, request.conversation_context)
    records = retriever.retrieve(
        request.query,
        top_k=request.top_k,
        lexical_limit=request.lexical_limit,
        vector_limit=request.vector_limit,
    )
    metrics.increment("retrievals")
    return RetrieveResponse(
        query_plan=plan.as_dict(),
        records=[record.as_dict() for record in records],
        conflicts=[conflict.as_dict() for conflict in conflict_detector.detect(records)],
    )


@router.post("/citations/validate")
def validate_citations(request: CitationRequest) -> dict:
    validator = CitationValidator(
        allowed_ids=request.allowed_ids,
        require_at_least_one=False,
    )
    report = validator.validate(request.answer)
    return report.as_dict()


@router.get("/health")
def sydney_health() -> dict:
    return health.snapshot()


@router.get("/metrics")
def sydney_metrics() -> dict:
    return metrics.as_dict()
