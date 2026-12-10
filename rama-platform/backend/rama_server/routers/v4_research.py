"""Research HTTP surface — ``/api/v4/research/*`` (v4 deep-research runs).

Thin adapter over the landed ``rama_server.v4.research`` package
(``ResearchPipeline`` 15-stage OWIS pipeline, ``ResearchRunStore`` durable
runs, ``v4.research_run`` job contract) plus the OWIS provider/orchestrator
bundle built by ``routers.v4_owis._owis_state`` (cached on
``app.state.owis_state`` — reused, never rebuilt here).

Gated by ``v4_core_v1`` via ``v4.http`` helpers — 404 while disabled, same
posture as the other ``/api/v4`` routers. All state lives on dedicated
files under ``settings.data_root``: ``v4_research.sqlite3`` for runs (the
store's documented default) — claim persistence reuses the OWIS
``EvidenceService`` sqlite when the OWIS bundle is available.

Execution model
---------------
``POST /runs`` pre-creates the run row + a fresh ``ResearchState``
checkpoint *before* dispatch so the ``run_id`` is known synchronously:

- When the Sydney job runtime is available (``app.state.sydney.jobs``,
  flag-gated by ``sydney_jobs_v1``) the ``v4.research_run`` handler is
  registered into ``jobs.handlers`` (and the live ``WorkerPool`` copies if
  it is already running) and the payload carries ``resume_run_id`` — the
  job handler resumes the pre-seeded checkpoint, so the pipeline never
  double-creates the row.
- Otherwise the pipeline coroutine is scheduled on the app event loop
  (tracked in ``app.state.tasks``) and the run progresses via the same
  per-stage store checkpoints; ``POST /runs/{id}/cancel`` flips a
  cooperative ``threading.Event`` the pipeline polls between stages.

Run status mapping: the store/pipeline speak ``completed``; the HTTP
surface reports ``succeeded`` (the frontend's success token) and keeps the
raw value under ``pipeline_status``. Stage records are presented with
``completed -> done`` for the same reason.

Mount (parent-owned)::

    from .routers import v4_research
    app.include_router(v4_research.research_router)
"""
from __future__ import annotations

from ..data_paths import store_path
import asyncio
import logging
import threading
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..security import Principal
from ..v4 import http as v4http
from ..v4.research import (
    JOB_KIND,
    STAGES,
    ResearchPipeline,
    ResearchRequest,
    ResearchRunStore,
    ResearchState,
    default_store_path,
    make_handler as research_make_handler,
)

log = logging.getLogger(__name__)

research_router = APIRouter(tags=["v4-research"])
# Convention alias so ``include_router(routers.v4_research.router)`` also works.
router = research_router

Auth = Depends(v4http.require_v4_user)

_TERMINAL_STATUSES = frozenset({
    "completed", "succeeded", "failed", "cancelled", "denied",
    "insufficient_evidence",
})
_STAGE_STATUS_MAP = {
    "completed": "done",
    "pending": "pending",
    "running": "running",
    "failed": "failed",
    "skipped": "skipped",
}
_PUBLIC_STATUS = {"completed": "succeeded"}


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------
class ResearchRunCreate(BaseModel):
    """``{query|request, mode, limit?, workspace_id?, target_time?}``.

    ``request`` may be a plain query string or a full request dict (any
    ``ResearchRequest`` field); top-level fields always win. ``options``
    carries extra request fields (unknown keys land in ``ResearchRequest.extra``).
    """
    model_config = ConfigDict(extra="allow")

    query: str | None = Field(default=None, max_length=8000)
    request: str | dict[str, Any] | None = None
    mode: Literal["quick", "deep", "exact", "historical"] = "quick"
    limit: int | None = Field(default=None, ge=1, le=100)
    workspace_id: str | None = Field(default=None, max_length=200)
    target_time: str | None = Field(default=None, max_length=64)
    mission_id: str | None = Field(default=None, max_length=200)
    project_id: str | None = Field(default=None, max_length=200)
    options: dict[str, Any] | None = None


class ResearchResumeBody(BaseModel):
    model_config = ConfigDict(extra="allow")

    note: str | None = Field(default=None, max_length=2000)


# ---------------------------------------------------------------------------
# lazy service bundle (cached on app.state.v4_research_state)
# ---------------------------------------------------------------------------
class _ProviderView:
    """OWIS-search adapter + underlying provider metadata.

    The OWIS ``SearchOrchestrator`` calls ``async search(owis_request)`` —
    satisfied by delegating to the ``_ProviderAdapter`` inside
    ``owis_state["orchestrator"].providers``. The pipeline additionally
    inspects ``provider.category`` for historical-mode archive subsetting,
    which only the raw ``v4.providers`` adapter exposes — so the view
    proxies ``search`` but surfaces ``category``/``name`` from the raw
    provider.
    """

    def __init__(self, adapter: Any, provider: Any | None) -> None:
        self._adapter = adapter
        self._provider = provider
        self.name = str(
            getattr(adapter, "name", None)
            or getattr(provider, "name", None)
            or type(adapter).__name__)
        self.category = (
            getattr(provider, "category", None)
            or getattr(adapter, "category", None))

    async def search(self, request: Any) -> Any:
        return await self._adapter.search(request)


def _make_fetcher(fetch_policy: Any):
    """Async fetcher: OWIS safe-fetch gateway off the event loop."""
    from ..v4.owis import fetch as owis_fetch

    async def _fetch(url: str) -> Any:
        return await asyncio.to_thread(owis_fetch.fetch_url, url, fetch_policy)

    return _fetch


def _make_corpus_search(app_state: Any):
    """RES-002: internal-corpus retriever for the research pipeline.

    Returns ``None`` when no knowledge index/answer pipeline is available.
    The callable receives *already-authorized* ``collection_ids`` (resolved
    per-request by ``_build_request`` via ``visible_collection_ids``) and
    returns knowledge-index record mappings; provenance conversion happens
    inside ``v4.research.corpus``.
    """
    index = getattr(app_state, "index", None)
    answer_pipe = getattr(app_state, "pipeline", None)
    if index is None and not (answer_pipe is not None
                              and hasattr(answer_pipe, "retrieve")):
        return None

    async def _search(query: str, *, collection_ids: list[str],
                      limit: int) -> list[dict[str, Any]]:
        ids = [str(c) for c in (collection_ids or []) if c]
        if not ids:
            return []
        # Prefer the full answer pipeline (hybrid BM25+vector with the
        # relevance gate and diversity selection); fall back to raw
        # index.hybrid (BM25) when it is unavailable.
        if answer_pipe is not None and hasattr(answer_pipe, "retrieve"):
            try:
                records, _info = await answer_pipe.retrieve(
                    query, ids, "standard")
                return [dict(r) for r in (records or [])][:limit]
            except Exception:  # noqa: BLE001 - degrade to index.hybrid
                log.debug("research: answer-pipeline retrieve failed; "
                          "using index.hybrid", exc_info=True)
        if index is not None:
            def _hybrid() -> Any:
                return index.hybrid([query], ids)
            fused, _info = await asyncio.to_thread(_hybrid)
            return [dict(r) for r in (fused or [])][:limit]
        return []

    return _search


def _make_llm(app_state: Any):
    """Model-gateway callable for bounded synthesis, or None.

    Uses ``app.state.models`` (``ModelManager.complete``) when a real
    backend is active; the deterministic echo backend and a missing
    manager both yield ``None`` so the pipeline falls back to the
    template answer honestly (``used_llm=False``).
    """
    models = getattr(app_state, "models", None)
    _gw = getattr(app_state, "v5_gateway", None)
    if _gw is not None:
        models = _gw   # V5 gateway path: policy-enforced completion
    if models is None or not hasattr(models, "complete"):
        return None
    backend_name = str(getattr(getattr(models, "backend", None),
                              "name", "") or "")
    if backend_name in {"", "echo", "base"}:
        return None
    try:
        from ..llm.base import ChatMessage, GenParams
    except Exception:  # noqa: BLE001 - llm is optional
        return None
    params = GenParams(max_new_tokens=2048, temperature=0.3,
                       top_p=0.9, context_length=8192)

    async def _llm(messages: list[dict[str, str]]) -> str:
        chat = [ChatMessage(
            role=str(m.get("role") or "user"),
            content=str(m.get("content") or "")) for m in messages]
        return await models.complete(chat, params)

    return _llm


def _research_state(request: Request) -> dict[str, Any]:
    """Build (once) and return the research bundle on ``app.state``.

    Reuses ``routers.v4_owis._owis_state`` for the provider registry /
    orchestrator / policy / evidence service / fetch policy so research
    runs share the exact OWIS wiring the ``/api/v4/web/*`` surface uses.
    """
    cached = getattr(request.app.state, "v4_research_state", None)
    if cached is not None:
        return cached

    settings = request.app.state.settings
    store_path = default_store_path(settings.data_root)
    store = ResearchRunStore(store_path)

    orchestrator = None
    policy = None
    evidence = None
    fetch_policy = None
    providers: dict[str, Any] = {}
    try:
        from . import v4_owis
        owis = v4_owis._owis_state(request)
        orchestrator = owis.get("orchestrator")
        policy = owis.get("policy")
        evidence = owis.get("evidence")
        fetch_policy = owis.get("fetch_policy")
        # Provider views: OWIS-search adapters keyed by name, with the raw
        # v4.providers category metadata the pipeline needs for historical
        # archive subsetting.
        raw_by_name: dict[str, Any] = {}
        registry = owis.get("provider_registry")
        if registry is not None:
            try:
                for prov in registry.providers():
                    raw_by_name[str(getattr(prov, "name", ""))] = prov
            except Exception:  # noqa: BLE001
                log.warning("research: provider registry listing failed",
                            exc_info=True)
        for name, adapter in dict(
                getattr(orchestrator, "providers", {}) or {}).items():
            providers[name] = _ProviderView(adapter, raw_by_name.get(name))
    except Exception:  # noqa: BLE001 - research must degrade, not 500
        log.warning("research: OWIS state unavailable; runs will report "
                    "insufficient evidence", exc_info=True)

    pipeline = ResearchPipeline(
        orchestrator=orchestrator,
        providers=providers,
        policy=policy,
        fetcher=(_make_fetcher(fetch_policy) if fetch_policy is not None
                 else None),
        llm=_make_llm(request.app.state),
        evidence_service=evidence,
        store=store,
        corpus_search=_make_corpus_search(request.app.state),
    )
    state = {
        "store": store,
        "pipeline": pipeline,
        "store_path": store_path,
        "owis_available": orchestrator is not None,
    }
    request.app.state.v4_research_state = state
    return state


def _cancels(request: Request) -> dict[str, threading.Event]:
    cancels = getattr(request.app.state, "v4_research_cancels", None)
    if cancels is None:
        cancels = {}
        request.app.state.v4_research_cancels = cancels
    return cancels


def _jobs_runtime(request: Request) -> Any | None:
    """Sydney job runtime when available (``sydney_jobs_v1`` flag-gated)."""
    sydney = getattr(request.app.state, "sydney", None)
    if sydney is None:
        return None
    try:
        return getattr(sydney, "jobs", None)
    except Exception:  # noqa: BLE001 - runtime build must not break POST
        log.warning("research: sydney job runtime unavailable",
                    exc_info=True)
        return None


def _ensure_job_handler(request: Request, rstate: dict[str, Any]) -> None:
    """Register ``v4.research_run`` on the runtime + live worker pool."""
    jobs = _jobs_runtime(request)
    if jobs is None:
        return
    handler = jobs.handlers.get(JOB_KIND)
    if handler is None:
        handler = research_make_handler(
            jobs, pipeline=rstate["pipeline"], store=rstate["store"])
        jobs.handlers[JOB_KIND] = handler
    # WorkerPool copies the handler map at start(); patch the live copies
    # too when the pool is already running (it is, post-lifespan).
    pool = getattr(jobs, "pool", None)
    if pool is not None:
        pool_handlers = getattr(pool, "handlers", None)
        if isinstance(pool_handlers, dict):
            pool_handlers[JOB_KIND] = handler
        takes_ctx = getattr(pool, "_takes_ctx", None)
        if isinstance(takes_ctx, dict):
            takes_ctx[JOB_KIND] = True  # make_handler(payload, ctx=None)
    # If the runtime was built lazily after lifespan, make sure workers run.
    if getattr(jobs, "pool", None) is None:
        try:
            jobs.start()
        except Exception:  # noqa: BLE001 - enqueue still queues the job
            log.warning("research: sydney job workers failed to start",
                        exc_info=True)
    # V5 mission bridge: register ``v5.research_mission_run`` alongside the
    # v4 kind when the v5 research-missions flag is on (no-op otherwise).
    _ensure_mission_job_handler(request, rstate)


def _mission_flag_enabled(request: Request) -> bool:
    try:
        from ..v5.flags import flag_enabled
        return flag_enabled(request.app.state.settings,
                            "v5.research_missions")
    except Exception:  # noqa: BLE001 - flag lookup must not break dispatch
        return False


def _research_claim_ledger(request: Request) -> Any | None:
    """Shared research-domain ``ClaimLedgerService`` when flag-enabled.

    Returns ``None`` while ``v5.claim_evidence`` is off (or on any flag
    lookup failure — flags gate availability, never break dispatch). When
    on, reuses ``app.state.v5_claim_ledger`` — the SAME instance the
    ``/api/v5/claims*`` and ``/api/v5/citations`` surfaces lazily create —
    so mission synthesis claims land in ``<data_root>/v5_evidence.sqlite3``
    under the ``research`` domain.
    """
    try:
        from ..v5.flags import flag_enabled
        if not flag_enabled(request.app.state.settings,
                            "v5.claim_evidence"):
            return None
    except Exception:  # noqa: BLE001 - flag lookup must not break wiring
        return None
    try:
        from ..v5.evidence import DOMAIN_RESEARCH, ClaimLedgerService
        ledger = getattr(request.app.state, "v5_claim_ledger", None)
        if ledger is None:
            ledger = ClaimLedgerService(
                store_path(request.app.state.settings.data_root, "v5", "v5_evidence.sqlite3"),
                domain=DOMAIN_RESEARCH)
            request.app.state.v5_claim_ledger = ledger
        return ledger
    except Exception:  # noqa: BLE001 - ledger must not break mission wiring
        log.warning("research: claim ledger unavailable; missions run "
                    "without ledger persistence", exc_info=True)
        return None


def _answer_verifier(request: Request) -> Any | None:
    """WP-17 ``AnswerVerifier`` when ``v5.evidence_verification`` is on.

    Returns ``None`` while the flag is off (or on any flag lookup
    failure — flags gate availability, never break dispatch). The
    verifier is advisory: the mission runner attaches its report to
    ``result["verification"]`` and never rewrites answer text.
    """
    try:
        from ..v5.flags import flag_enabled
        if not flag_enabled(request.app.state.settings,
                            "v5.evidence_verification"):
            return None
    except Exception:  # noqa: BLE001 - flag lookup must not break wiring
        return None
    try:
        from ..v5.verification import AnswerVerifier
        return AnswerVerifier()
    except Exception:  # noqa: BLE001 - verifier must not break wiring
        log.warning("research: AnswerVerifier unavailable; missions run "
                    "with verification disabled", exc_info=True)
        return None


def _mission_state(request: Request,
                   rstate: dict[str, Any]) -> dict[str, Any]:
    """Build (once) the V5 mission service+runner on ``app.state``.

    Reuses this router's research ``pipeline`` as the mission executor
    (``V4PipelineExecutor``) and the SAME ``v4_research_runs`` store for
    run→job linkage; the mission store is the dedicated
    ``v5_research.sqlite3``. The jobs runtime is resolved lazily via a
    callable so a runtime built after this cache still propagates cancels.
    """
    cached = getattr(request.app.state, "v5_research_state", None)
    if cached is not None:
        return cached
    from ..v5.research import (
        ResearchMissionRunner,
        ResearchMissionService,
        ResearchMissionStore,
        V4PipelineExecutor,
        default_store_path,
    )
    settings = request.app.state.settings
    store = ResearchMissionStore(
        default_store_path(getattr(settings, "data_root", None)))
    service = ResearchMissionService(
        store,
        run_store=rstate["store"],
        jobs=lambda: _jobs_runtime(request),
    )
    runner = ResearchMissionRunner(
        service, executor=V4PipelineExecutor(rstate["pipeline"]),
        claim_ledger=_research_claim_ledger(request),
        answer_verifier=_answer_verifier(request))
    state = {"store": store, "service": service, "runner": runner}
    request.app.state.v5_research_state = state
    return state


def _ensure_mission_job_handler(request: Request,
                                rstate: dict[str, Any]) -> bool:
    """Lazily register ``v5.research_mission_run`` on the job runtime.

    Same pattern as :func:`_ensure_job_handler`: patch ``jobs.handlers``
    plus the live ``WorkerPool`` copies, start the pool when needed.
    Returns True when the kind is registered (flag on + runtime up).
    """
    if not _mission_flag_enabled(request):
        return False
    jobs = _jobs_runtime(request)
    if jobs is None:
        return False
    from ..v5.research import jobs as mission_jobs
    mstate = _mission_state(request, rstate)
    handler = jobs.handlers.get(mission_jobs.MISSION_JOB_KIND)
    if handler is None:
        handler = mission_jobs.make_handler(
            mstate["service"], mstate["runner"])
    mission_jobs.register_handler(jobs, handler)
    return True


async def dispatch_mission_run(request: Request, p: Principal,
                               mission_id: str) -> dict[str, Any]:
    """Enqueue a ``v5.research_mission_run`` job for a V5 research mission.

    404 while ``v5.research_missions`` is off; 503 when the Sydney job
    runtime is unavailable. Intended for the ``/api/v5/research/*`` router
    surface — kept here so mission dispatch shares this router's pipeline,
    run store and lazy handler registration (no second research engine).
    """
    if not _mission_flag_enabled(request):
        raise HTTPException(status_code=404, detail="Not found.")
    rstate = _research_state(request)
    if not _ensure_mission_job_handler(request, rstate):
        raise HTTPException(
            status_code=503,
            detail="Mission job runtime unavailable "
                   "(sydney job runtime disabled).")
    jobs = _jobs_runtime(request)
    from ..v5.research.jobs import enqueue_mission
    v4_principal = v4http.scope_principal(p, v4http.v4_tenant(request))
    return enqueue_mission(jobs, mission_id, v4_principal)


def _request_dict(req: ResearchRequest) -> dict[str, Any]:
    """Job/checkpoint-friendly request dict.

    Flattens ``extra`` to top level so ``ResearchRequest.from_payload``
    (which routes unknown keys back into ``extra``) round-trips losslessly —
    the store's nested ``{"extra": {...}}`` shape would otherwise drop
    extra contents on resume.
    """
    data = req.to_dict()
    extra = data.pop("extra", None)
    if isinstance(extra, dict):
        data.update(extra)
    return data


def _payload_request(row_request: Any) -> dict[str, Any]:
    """Normalize a stored ``request`` dict for ``from_payload`` round-trips."""
    data = dict(row_request or {})
    extra = data.pop("extra", None)
    if isinstance(extra, dict):
        data.update(extra)
    return data


# ---------------------------------------------------------------------------
# payload mapping (store row -> frontend contract)
# ---------------------------------------------------------------------------
def _public_status(status: Any) -> str:
    return _PUBLIC_STATUS.get(str(status or ""), str(status or "queued"))


def _progress_and_stage(state: dict[str, Any]) -> tuple[float, str | None]:
    stages = (state or {}).get("stages") or {}
    done = 0
    current: str | None = None
    for name in STAGES:
        rec = stages.get(name) or {}
        st = rec.get("status")
        if st == "completed":
            done += 1
        elif st == "running" and current is None:
            current = name
    if done >= len(STAGES):
        current = None
    elif current is None:
        # first non-completed stage
        for name in STAGES:
            if (stages.get(name) or {}).get("status") != "completed":
                current = name
                break
    return round(done / max(1, len(STAGES)), 3), current


def _run_summary(row: dict[str, Any]) -> dict[str, Any]:
    state = row.get("state") or {}
    progress, stage = _progress_and_stage(state)
    out = {
        "run_id": row.get("id"),
        "id": row.get("id"),
        "job_id": row.get("job_id"),
        "query": row.get("query"),
        "mode": row.get("mode"),
        "status": _public_status(row.get("status")),
        "pipeline_status": row.get("status"),
        "workspace_id": row.get("workspace_id") or "",
        "owner_id": row.get("owner_id") or "",
        "progress": progress,
        "stage": stage,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "finished_at": row.get("completed_at"),
        "error": row.get("error"),
    }
    return out


def _stage_entries(state: dict[str, Any]) -> list[dict[str, Any]]:
    stages = (state or {}).get("stages") or {}
    out = []
    for name in STAGES:
        rec = stages.get(name) or {}
        raw = str(rec.get("status") or "pending")
        artifacts = rec.get("artifacts") or {}
        detail = None
        for key in ("abort_reason", "reason", "note"):
            if artifacts.get(key):
                detail = str(artifacts[key])[:300]
                break
        out.append({
            "name": name,
            "key": name,
            "title": name.replace("_", " ").title(),
            "status": _STAGE_STATUS_MAP.get(raw, "pending"),
            "detail": detail,
            "started_at": rec.get("started_at"),
            "finished_at": rec.get("finished_at"),
            "elapsed_ms": rec.get("elapsed_ms"),
            "error": rec.get("error"),
        })
    return out


def _run_detail(row: dict[str, Any]) -> dict[str, Any]:
    state = row.get("state") or {}
    artifacts = state.get("artifacts") or {}
    result = row.get("result") or {}
    request = row.get("request") or {}
    presentation = artifacts.get("presentation") or {}
    synthesis = artifacts.get("synthesis") or {}
    bundle = artifacts.get("evidence_bundle") or {}

    answer = (result.get("answer")
              or presentation.get("markdown")
              or synthesis.get("answer")
              or "")

    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in ("web", "corpus"):
        for item in bundle.get(group) or []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "")
            key = url or str(item.get("marker") or len(sources))
            if key in seen:
                continue
            seen.add(key)
            sources.append({
                "marker": item.get("marker"),
                "title": item.get("title"),
                "url": url,
                "publisher": item.get("publisher"),
                "provenance": item.get("provenance") or group,
                "source_type": item.get("source_type"),
                "snippet_only": item.get("snippet_only"),
                "fetch_status": item.get("fetch_status"),
                "published_at": item.get("published_at"),
                "retrieved_at": item.get("retrieved_at"),
                "source_id": item.get("source_id"),
            })
    if not sources:
        # In-flight runs: selected_results is the freshest source list.
        for r in artifacts.get("selected_results") or []:
            if not isinstance(r, dict):
                continue
            url = str(r.get("canonical_url") or r.get("url") or "")
            sources.append({
                "marker": r.get("marker"),
                "title": r.get("title"),
                "url": url,
                "publisher": r.get("publisher"),
                "provenance": "web",
                "snippet_only": True,
                "published_at": r.get("published_at"),
                "retrieved_at": r.get("retrieved_at"),
                "source_id": r.get("source_id"),
            })

    claims = []
    for c in artifacts.get("claims") or []:
        if not isinstance(c, dict):
            continue
        text = str(c.get("text") or "")
        claims.append({
            "claim_id": c.get("claim_id"),
            "text": text,
            "statement": text,
            "markers": c.get("markers") or [],
            "persisted": bool(c.get("persisted")),
            "validation_status": "unvalidated",
        })

    progress, stage = _progress_and_stage(state)
    out = _run_summary(row)
    out.update({
        "question": row.get("query"),
        "request": request,
        "answer": answer,
        "report": answer,
        "summary": (synthesis.get("answer") or "")[:2000] or None,
        "sources": sources,
        "citations": sources,
        "claims": claims,
        "stages": _stage_entries(state),
        "notes": list(state.get("notes") or []),
        "claims_registered": (result.get("claims_registered")
                              or artifacts.get("claims_registered") or 0),
        "citation_report": artifacts.get("citation_report"),
        "limitations": list(bundle.get("limitations") or []),
        "freshness_label": presentation.get("freshness_label"),
        "used_llm": (synthesis.get("used_llm")
                     if isinstance(synthesis, dict) else None),
        "finished_at": row.get("completed_at"),
    })
    return out


def _get_run_or_404(request: Request, rstate: dict[str, Any],
                    run_id: str, p: Principal) -> dict[str, Any]:
    row = rstate["store"].get(run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Research run not found.")
    # Owner-scoped: non-admins only see their own runs (404, not 403 —
    # do not leak existence across owners).
    if not p.is_admin and str(row.get("owner_id") or "") != p.user_id:
        raise HTTPException(status_code=404, detail="Research run not found.")
    return row


def _build_request(body: ResearchRunCreate, request: Request,
                   p: Principal) -> ResearchRequest:
    merged: dict[str, Any] = {}
    if isinstance(body.options, dict):
        merged.update(body.options)
    if isinstance(body.request, str):
        merged["query"] = body.request
    elif isinstance(body.request, dict):
        merged.update(body.request)
    if body.query:
        merged["query"] = body.query
    merged["mode"] = body.mode
    if body.limit is not None:
        merged["limit"] = body.limit
    workspace = body.workspace_id
    if not workspace and isinstance(p.user, dict):
        workspace = p.user.get("workspace_id")
    merged["workspace_id"] = str(workspace or "")[:200]
    merged["owner_id"] = p.user_id
    merged["tenant_id"] = v4http.v4_tenant(request)
    if body.target_time:
        merged["target_time"] = body.target_time
    if body.mission_id:
        merged["mission_id"] = body.mission_id
    if body.project_id:
        merged["project_id"] = body.project_id
    # extra="allow" body keys also fold into the request extras.
    for key, value in (body.model_extra or {}).items():
        merged.setdefault(key, value)

    # RES-002: resolve the caller's *authorized* corpus collection ids once,
    # at request time — the pipeline/job worker then queries only these.
    # ``sources=web`` opts out of corpus retrieval entirely.
    sources_mode = str(merged.get("sources") or "hybrid").lower()
    if sources_mode != "web":
        requested = merged.get("corpus_collection_ids")
        if requested is None:
            requested = merged.get("collection_ids")
        try:
            from .chat import visible_collection_ids
            merged["corpus_collection_ids"] = visible_collection_ids(
                request, p,
                [str(c) for c in requested] if isinstance(requested, list)
                else None)
        except HTTPException:
            raise
        except Exception:  # noqa: BLE001 - corpus is best-effort
            log.debug("research: corpus collection resolution failed",
                      exc_info=True)
            merged["corpus_collection_ids"] = []

    query = merged.get("query")
    if not isinstance(query, str) or not query.strip():
        raise HTTPException(status_code=400,
                            detail="'query' (or request.query) is required.")
    try:
        return ResearchRequest.from_payload({"request": merged})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except TypeError as exc:
        raise HTTPException(status_code=400,
                            detail=f"Invalid research request: {exc}") from None


async def _dispatch(request: Request, rstate: dict[str, Any], *,
                    run_id: str, req_dict: dict[str, Any],
                    resume_state: dict[str, Any] | None) -> dict[str, Any]:
    """Enqueue on the Sydney runtime when available, else run inline."""
    store = rstate["store"]
    jobs = _jobs_runtime(request)
    if jobs is not None:
        _ensure_job_handler(request, rstate)
        try:
            job = jobs.enqueue(
                JOB_KIND,
                {"request": req_dict, "resume_run_id": run_id},
                # Unique per dispatch: JobStore returns the *existing* job on
                # idempotency-key collision, which would silently swallow a
                # resume re-dispatch under the same run_id.
                idempotency_key=f"v4.research_run:{run_id}:{uuid.uuid4().hex}",
            )
        except Exception as exc:  # noqa: BLE001 - fall back to inline
            log.warning("research: job enqueue failed (%s); running inline",
                        exc)
            jobs = None
        else:
            job_id = job.get("job_id") or job.get("id")
            if job_id:
                store.set_job_id(run_id, str(job_id))
            return {"run_id": run_id, "status": "queued",
                    "job_id": job_id, "mode": req_dict.get("mode"),
                    "queued_via": "job"}

    # Inline async execution on the app loop (tracked in app.state.tasks).
    req = ResearchRequest.from_payload({"request": req_dict})
    pipeline = rstate["pipeline"]
    cancel = threading.Event()
    _cancels(request)[run_id] = cancel

    async def _execute() -> None:
        try:
            await pipeline.run(req, resume_state=resume_state,
                               should_cancel=cancel.is_set)
        except Exception as exc:  # noqa: BLE001 - pipeline records its own
            log.exception("research run %s crashed", run_id)
            try:
                store.fail(run_id, f"{type(exc).__name__}: {exc}")
            except Exception:  # noqa: BLE001
                pass
        finally:
            _cancels(request).pop(run_id, None)

    task = asyncio.create_task(_execute())
    tasks = getattr(request.app.state, "tasks", None)
    if isinstance(tasks, set):
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    return {"run_id": run_id, "status": "queued", "mode": req.mode,
            "queued_via": "inline"}


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------
@research_router.post("/api/v4/research/runs", status_code=201)
async def v4_research_run_create(body: ResearchRunCreate, request: Request,
                                 p: Principal = Auth) -> dict:
    rstate = _research_state(request)
    store = rstate["store"]
    req = _build_request(body, request, p)

    run_id = uuid.uuid4().hex
    state = ResearchState(
        run_id=run_id,
        mode=req.mode,
        request=req.to_dict(),
        workspace_id=req.workspace_id,
        owner_id=req.owner_id or p.user_id,
        tenant_id=req.tenant_id or v4http.v4_tenant(request),
    )
    # Pre-create the row + checkpoint so run_id is known before dispatch and
    # both the job handler (via resume_run_id) and the inline path share the
    # exact same resumable state.
    store.create_run(
        mode=req.mode, query=req.query, request=req.to_dict(),
        workspace_id=state.workspace_id, owner_id=state.owner_id,
        tenant_id=state.tenant_id, run_id=run_id)
    store.save_state(run_id, state.to_dict(), status="queued")

    out = await _dispatch(request, rstate, run_id=run_id,
                          req_dict=_request_dict(req),
                          resume_state=state.to_dict())
    return out


@research_router.get("/api/v4/research/runs")
@v4http.v4_api
def v4_research_run_list(request: Request,
                         cursor: str | None = Query(default=None, max_length=64),
                         limit: int = Query(default=25, ge=1, le=100),
                         workspace_id: str | None = Query(default=None, max_length=200),
                         status: str | None = Query(default=None, max_length=40),
                         owner_id: str | None = Query(default=None, max_length=200),
                         p: Principal = Auth) -> dict:
    rstate = _research_state(request)
    offset = 0
    if cursor:
        try:
            offset = max(0, int(cursor))
        except ValueError:
            raise HTTPException(status_code=400,
                                detail="Malformed cursor.") from None
    # Owner/workspace scoping: non-admins always see only their own runs;
    # admins may filter by owner_id explicitly.
    owner_filter = owner_id if p.is_admin else p.user_id
    fetch = min(offset + limit + 1, 500)
    rows = rstate["store"].list_runs(
        workspace_id=workspace_id, owner_id=owner_filter,
        tenant_id=v4http.v4_tenant(request), status=status, limit=fetch)
    page = rows[offset:offset + limit]
    next_cursor = (str(offset + limit)
                   if len(rows) > offset + limit else None)
    runs = [_run_summary(r) for r in page]
    return {"runs": runs, "items": runs, "count": len(runs),
            "next_cursor": next_cursor}


@research_router.get("/api/v4/research/runs/{run_id}")
@v4http.v4_api
def v4_research_run_get(run_id: str, request: Request,
                        p: Principal = Auth) -> dict:
    rstate = _research_state(request)
    row = _get_run_or_404(request, rstate, run_id, p)
    return _run_detail(row)


@research_router.get("/api/v4/research/runs/{run_id}/report")
@v4http.v4_api
def v4_research_run_report(run_id: str, request: Request,
                           p: Principal = Auth) -> dict:
    rstate = _research_state(request)
    row = _get_run_or_404(request, rstate, run_id, p)
    detail = _run_detail(row)
    return {
        "run_id": run_id,
        "status": detail.get("status"),
        "pipeline_status": detail.get("pipeline_status"),
        "mode": detail.get("mode"),
        "query": detail.get("query"),
        "report": detail.get("report") or "",
        "format": "markdown",
        "sources": detail.get("sources") or [],
        "claims": detail.get("claims") or [],
        "error": detail.get("error"),
    }


@research_router.post("/api/v4/research/runs/{run_id}/resume")
async def v4_research_run_resume(run_id: str, request: Request,
                                 body: ResearchResumeBody | None = None,
                                 p: Principal = Auth) -> dict:
    rstate = _research_state(request)
    store = rstate["store"]
    row = _get_run_or_404(request, rstate, run_id, p)
    status = str(row.get("status") or "")
    if status in {"running", "queued"}:
        raise HTTPException(status_code=409,
                            detail="Run is already queued or running.")
    state_dict = store.get_state(run_id)
    if not state_dict:
        return v4http.error_response(
            request, 409, "invalid_state",
            "Run has no checkpoint to resume.")
    req_dict = _payload_request(row.get("request"))
    # Refresh status to queued; checkpoints flip it back to running.
    store.save_state(run_id, state_dict, status="queued")
    return await _dispatch(request, rstate, run_id=run_id,
                           req_dict=req_dict, resume_state=state_dict)


@research_router.post("/api/v4/research/runs/{run_id}/cancel")
async def v4_research_run_cancel(run_id: str, request: Request,
                                 p: Principal = Auth) -> dict:
    """Cooperatively cancel a queued/running run (frontend contract)."""
    rstate = _research_state(request)
    store = rstate["store"]
    row = _get_run_or_404(request, rstate, run_id, p)
    status = str(row.get("status") or "")
    if status in _TERMINAL_STATUSES:
        return _run_detail(store.get(run_id) or row)

    signalled = False
    job_id = row.get("job_id")
    if job_id:
        jobs = _jobs_runtime(request)
        if jobs is not None:
            try:
                jobs.cancel(str(job_id))
                signalled = True
            except Exception:  # noqa: BLE001 - fall through to inline flag
                log.debug("research: job cancel failed for %s", job_id,
                          exc_info=True)
    cancel = _cancels(request).get(run_id)
    if cancel is not None:
        cancel.set()
        signalled = True
    if not signalled or status == "queued":
        # Never dispatched (or dispatch signal lost): close the row
        # honestly instead of leaving it stuck in queued/running.
        try:
            store.complete(
                run_id,
                {"run_id": run_id, "status": "cancelled",
                 "mode": row.get("mode"), "query": row.get("query")},
                status="cancelled")
        except Exception:  # noqa: BLE001
            log.warning("research: cancel finalize failed for %s", run_id,
                        exc_info=True)
    return _run_detail(store.get(run_id) or row)
