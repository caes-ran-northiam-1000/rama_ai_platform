"""ResearchPipeline — deep-research engine v1.

Drives the 15-stage OWIS research pipeline
(``docs/v4/packages/openweb_owis/05_RESEARCH_PIPELINE``) on top of:

- :class:`rama_server.v4.owis.orchestrator.SearchOrchestrator` for
  intent -> policy -> provider fan-out -> normalize -> dedup -> rank;
- the OWIS safe-fetch gateway (``v4.owis.fetch.fetch_url`` by default,
  injectable for tests);
- an injected model-gateway callable for bounded synthesis (template
  fallback when absent);
- :mod:`.synthesis` for evidence bundles, citation markers and claim
  extraction;
- :class:`.store.ResearchRunStore` for durable, resumable runs.

Modes (QUERY_PLANNING_AND_SEARCH_MODES.md):

- ``quick`` — one focused query, modest limit, low latency;
- ``deep`` — multi-query expansion -> parallel provider searches -> merge/
  dedup -> safe-fetch top sources -> extract -> bounded synthesis;
- ``exact`` — phrase/domain/date constraints enforced verbatim; NO silent
  broadening (no rewrites, constraints copied untouched);
- ``historical`` — requires ``target_time``; only archive/feed-category
  providers are queried and only archive/feed hits are kept. Live results
  are NEVER substituted for missing historical evidence.
"""
from __future__ import annotations

import asyncio
import inspect
import re
import urllib.parse
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from rama_server.v4.owis.contracts import (
    FetchStatus,
    SearchIntent,
    SearchRequest,
    SearchResponse,
    SearchResult,
    SourceType,
    utcnow,
)
from rama_server.v4.owis.orchestrator import (
    SearchOrchestrator,
    canonicalize_url,
    classify_intent,
)

from . import synthesis as syn
from .corpus import corpus_record_to_source, dedupe_corpus_sources
from .stages import (
    PipelineAbort,
    ResearchState,
    StageEngine,
    StageHandler,
    STAGES,
)
from .store import ResearchRunStore

__all__ = [
    "ResearchRequest",
    "ResearchRunResult",
    "ResearchPipeline",
    "ResearchDenied",
    "MODES",
    "DEFAULT_FETCH_LIMITS",
]

MODES = ("quick", "deep", "exact", "historical")

# Per-mode caps (QUERY_PLANNING_AND_SEARCH_MODES: quick=low latency,
# deep=broader, exact=focused, historical=archive-only).
DEFAULT_FETCH_LIMITS = {
    "quick": 2,
    "deep": 8,
    "exact": 3,
    "historical": 5,
}
DEFAULT_SELECT_LIMITS = {
    "quick": 5,
    "deep": 12,
    "exact": 5,
    "historical": 8,
}
MAX_PARALLEL_SEARCHES = 4
HISTORICAL_SOURCE_TYPES = {SourceType.ARCHIVE, SourceType.FEED}


class ResearchDenied(Exception):
    """Policy gate denied the run before any provider call."""


# ---------------------------------------------------------------------------
# Request / result contracts
# ---------------------------------------------------------------------------
@dataclass
class ResearchRequest:
    """Normalized research request (job-payload friendly)."""

    query: str
    mode: str = "quick"
    workspace_id: str = ""
    owner_id: str = ""
    tenant_id: str = "default"
    limit: int = 10
    domains: list[str] = field(default_factory=list)
    excluded_domains: list[str] = field(default_factory=list)
    language: str | None = None
    region: str | None = None
    published_after: datetime | None = None
    published_before: datetime | None = None
    # Historical mode: explicit target time + optional archive/feed hint.
    target_time: datetime | str | None = None
    mission_id: str | None = None
    fetch_limit: int | None = None          # override per-mode default
    select_limit: int | None = None
    safe_search: str = "moderate"
    private_excerpt_approved: bool = False
    restricted_approved: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.mode = (self.mode or "quick").lower()
        if self.mode not in MODES:
            raise ValueError(f"unknown research mode: {self.mode!r}")
        # Coerce ISO strings from job payloads into datetimes.
        for attr in ("published_after", "published_before", "target_time"):
            value = getattr(self, attr)
            if isinstance(value, str):
                parsed = _parse_iso_dt(value)
                if parsed is not None:
                    object.__setattr__(self, attr, parsed)
        if self.mode == "historical" and not self.target_time:
            raise ValueError(
                "historical mode requires an explicit target_time "
                "(archive/feed evidence only; live search is not a substitute)")

    # -- payload interop -----------------------------------------------------
    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "ResearchRequest":
        """Build from the ``v4.research_run`` job payload.

        Payload shape::

            {"request": <str|dict>, "mode": "deep",
             "workspace_id": "...", "owner_id": "...",
             "resume_run_id": "..." (handled by the job layer, not here)}
        """
        raw = payload.get("request")
        if isinstance(raw, str):
            data: dict[str, Any] = {"query": raw}
        elif isinstance(raw, Mapping):
            data = dict(raw)
        else:
            data = {}
        # Top-level payload keys override/augment the request dict.
        for key in ("mode", "workspace_id", "owner_id", "tenant_id",
                    "limit", "domains", "excluded_domains", "language",
                    "region", "published_after", "published_before",
                    "target_time", "mission_id", "fetch_limit",
                    "select_limit", "safe_search",
                    "private_excerpt_approved", "restricted_approved"):
            if key in payload and key not in data:
                data[key] = payload[key]
        if "query" not in data and payload.get("query"):
            data["query"] = payload["query"]
        return cls(**{k: v for k, v in data.items()
                       if k in cls.__dataclass_fields__} |
                   {"extra": {k: v for k, v in data.items()
                              if k not in cls.__dataclass_fields__}})

    def to_dict(self) -> dict[str, Any]:
        def _dt(v: Any) -> Any:
            return v.isoformat() if isinstance(v, datetime) else v
        return {
            "query": self.query,
            "mode": self.mode,
            "workspace_id": self.workspace_id,
            "owner_id": self.owner_id,
            "tenant_id": self.tenant_id,
            "limit": self.limit,
            "domains": list(self.domains),
            "excluded_domains": list(self.excluded_domains),
            "language": self.language,
            "region": self.region,
            "published_after": _dt(self.published_after),
            "published_before": _dt(self.published_before),
            "target_time": _dt(self.target_time),
            "mission_id": self.mission_id,
            "fetch_limit": self.fetch_limit,
            "select_limit": self.select_limit,
            "safe_search": self.safe_search,
            "private_excerpt_approved": self.private_excerpt_approved,
            "restricted_approved": self.restricted_approved,
            "extra": dict(self.extra),
        }


@dataclass
class ResearchRunResult:
    run_id: str
    status: str
    mode: str
    query: str
    answer: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    evidence_bundle: dict[str, Any] = field(default_factory=dict)
    stages: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    claims_registered: int = 0
    degraded: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "mode": self.mode,
            "query": self.query,
            "answer": self.answer,
            "citations": self.citations,
            "evidence_bundle": self.evidence_bundle,
            "stages": self.stages,
            "notes": self.notes,
            "claims_registered": self.claims_registered,
            "degraded": self.degraded,
            "error": self.error,
        }


# ---------------------------------------------------------------------------
# Query planning per mode
# ---------------------------------------------------------------------------
def _target_time(request: ResearchRequest) -> datetime | None:
    raw = request.target_time
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    text = str(raw).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).replace(
                tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _expand_queries_deep(query: str, *, llm: Any | None = None) -> list[str]:
    """Template-based complementary rewrites for deep mode.

    An injected ``llm`` may later replace this; the template preserves named
    entities/dates verbatim and never drops negations or adds private terms.
    """
    base = query.strip().rstrip("?")
    return [
        query,
        f"{base} explained",
        f"{base} evidence sources data",
        f"{base} recent developments",
    ]


def _exact_query(request: ResearchRequest) -> str:
    """Exact mode: phrase quoting preserved, never broadened."""
    q = request.query.strip()
    if '"' in q or request.domains or request.published_after \
            or request.published_before:
        return q  # user supplied explicit constraints — pass through verbatim
    return f'"{q}"'


def _to_search_request(request: ResearchRequest, query: str,
                       mode: str) -> SearchRequest:
    target = _target_time(request)
    published_before = request.published_before
    if mode == "historical" and target is not None:
        # Evidence must predate (or be captured at) the target time.
        published_before = target
    return SearchRequest(
        query=query,
        workspace_id=request.workspace_id,
        actor_id=request.owner_id,
        intent=(SearchIntent.HISTORICAL if mode == "historical" else None),
        mode=mode if mode in MODES else "quick",
        limit=max(request.limit, 10),
        language=request.language,
        region=request.region,
        domains=list(request.domains),
        excluded_domains=list(request.excluded_domains),
        published_after=request.published_after,
        published_before=published_before,
        safe_search=request.safe_search,  # type: ignore[arg-type]
        mission_id=request.mission_id,
        private_excerpt_approved=request.private_excerpt_approved,
        restricted_approved=request.restricted_approved,
    )


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------
class ResearchPipeline:
    """Coordinates the 15-stage research run.

    Parameters
    ----------
    orchestrator:
        A :class:`SearchOrchestrator` (preferred) or any async callable
        ``(SearchRequest) -> SearchResponse``. For ``historical`` mode the
        orchestrator's provider mapping is inspected for ``archive``-category
        providers; results are additionally filtered to archive/feed source
        types where the metadata allows.
    providers:
        Optional ``name -> provider`` mapping (providers may expose
        ``category``). Used to build an archive-only orchestrator view for
        historical mode when ``orchestrator`` is a SearchOrchestrator.
    policy:
        Optional ``WebPolicy`` used for the early policy-gate stage; the
        orchestrator re-checks per search regardless.
    fetcher:
        ``url -> FetchResult``-ish callable (sync or async). Defaults to the
        OWIS safe-fetch gateway (:func:`rama_server.v4.owis.fetch.fetch_url`)
        run in a worker thread.
    llm:
        Model-gateway callable ``messages -> str|dict`` (sync or async) for
        bounded synthesis. ``None`` -> deterministic template answer.
    evidence_service:
        Optional OWIS ``EvidenceService`` for claim persistence.
    store:
        Optional :class:`ResearchRunStore` for durable/resumable runs.
    """

    def __init__(
        self,
        *,
        orchestrator: Any | None = None,
        providers: Mapping[str, Any] | None = None,
        policy: Any | None = None,
        fetcher: Callable[..., Any] | None = None,
        llm: Callable[..., Any] | None = None,
        evidence_service: Any | None = None,
        store: ResearchRunStore | None = None,
        corpus_search: Callable[..., Any] | None = None,
        max_evidence_chars: int = syn.DEFAULT_MAX_EVIDENCE_CHARS,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.orchestrator = orchestrator
        self.providers = dict(providers or {})
        if orchestrator is None and self.providers:
            if policy is None:
                from rama_server.v4.owis.policy import WebPolicy
                policy = WebPolicy()
            self.orchestrator = SearchOrchestrator(
                self.providers, policy)
        if orchestrator is not None and hasattr(orchestrator, "providers"):
            # Merge provider metadata for category filtering (historical).
            for name, prov in dict(getattr(orchestrator, "providers", {})
                                   or {}).items():
                self.providers.setdefault(name, prov)
        self.policy = policy or getattr(orchestrator, "policy", None)
        self._fetcher = fetcher
        self.llm = llm
        self.evidence_service = evidence_service
        self.store = store
        # RES-002: first-class internal corpus retrieval. Callable shape
        # ``(query, *, collection_ids, limit) -> hits`` (sync or async);
        # hits are knowledge-index/answer-pipeline record mappings. The
        # router wires it to the caller's *authorized* collection ids —
        # carried per-run in ``request.extra["corpus_collection_ids"]``.
        self.corpus_search = corpus_search
        self.max_evidence_chars = max_evidence_chars
        self._clock = clock
        # Historical-mode archive-only provider view (built lazily).
        self._archive_orchestrator: Any | None = None

    # ------------------------------------------------------------------ API
    async def run(
        self,
        request: ResearchRequest | Mapping[str, Any],
        *,
        resume_state: ResearchState | Mapping[str, Any] | None = None,
        job_id: str | None = None,
        progress: Callable[[str, float | None], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> ResearchRunResult:
        if isinstance(request, Mapping):
            payload = dict(request)
            if "request" not in payload and "query" in payload:
                payload = {"request": payload}
            request = ResearchRequest.from_payload(payload)
        run_id = uuid.uuid4().hex

        if resume_state is not None:
            state = (resume_state if isinstance(resume_state, ResearchState)
                     else ResearchState.from_dict(resume_state))
            run_id = state.run_id
        else:
            state = ResearchState(
                run_id=run_id, mode=request.mode,
                request=request.to_dict(),
                workspace_id=request.workspace_id,
                owner_id=request.owner_id,
                tenant_id=request.tenant_id,
                job_id=job_id,
            )
        if self.store is not None and resume_state is None:
            self.store.create_run(
                mode=request.mode, query=request.query,
                request=request.to_dict(),
                workspace_id=request.workspace_id,
                owner_id=request.owner_id,
                tenant_id=request.tenant_id, job_id=job_id, run_id=run_id)
            self._emit("research.run.started", state,
                       {"mode": request.mode})

        engine = StageEngine(self._handlers(request))
        last_stage = [""]

        def _checkpoint(st: ResearchState, name: str) -> None:
            last_stage[0] = name
            if self.store is not None:
                try:
                    self.store.save_state(st.run_id, st.to_dict())
                except Exception:  # noqa: BLE001 - checkpoint is best-effort
                    pass

        status = "failed"
        error: str | None = None
        try:
            status = await engine.run(
                state, progress=progress, should_cancel=should_cancel,
                on_stage=_checkpoint)
        except PipelineAbort as abort:  # defensive; handlers return status
            status = abort.status
        except Exception as exc:  # noqa: BLE001 - recorded then surfaced
            error = f"{type(exc).__name__}: {exc}"[:1000]
            failed = state.stage(last_stage[0]) if last_stage[0] else None
            if failed is not None and failed.error is None:
                failed.error = error
            status = "failed"
        finally:
            if self.store is not None:
                try:
                    if status == "completed":
                        self.store.complete(
                            run_id, self._result_dict(state, request, status),
                            status=status)
                    else:
                        self.store.complete(
                            run_id, self._result_dict(state, request, status),
                            status=status if status in {
                                "denied", "insufficient_evidence",
                                "cancelled"} else "failed",
                            error=error)
                    self._emit(
                        "research.run.completed" if status == "completed"
                        else "research.run.failed",
                        state, {"status": status, "error": error})
                except Exception:  # noqa: BLE001
                    pass

        return self._result(state, request, status, error=error)

    # ------------------------------------------------------------ handlers
    def _handlers(self, request: ResearchRequest) -> dict[str, StageHandler]:
        return {
            "intent_classification": self._h_intent,
            "policy_gate": self._h_policy_gate,
            "query_plan": self._h_query_plan,
            "provider_execution": self._h_provider_execution,
            "normalization": self._h_normalization,
            "deduplication": self._h_dedup,
            "selection": self._h_selection,
            "safe_fetch": self._h_safe_fetch,
            "extraction": self._h_extraction,
            "source_assessment": self._h_source_assessment,
            "evidence_mapping": self._h_evidence_mapping,
            "synthesis": self._h_synthesis,
            "validation": self._h_validation,
            "presentation": self._h_presentation,
            "persistence": self._h_persistence,
        }

    # -- 1. intent ---------------------------------------------------------
    async def _h_intent(self, state: ResearchState) -> None:
        req = self._req(state)
        intent = classify_intent(req.query, req.mode)
        if req.mode == "historical":
            intent = SearchIntent.HISTORICAL
        state.artifacts["intent"] = intent.value
        state.stage("intent_classification").artifacts.update({
            "intent": intent.value, "mode": req.mode,
            "query": req.query,
        })

    # -- 2. policy gate ------------------------------------------------------
    async def _h_policy_gate(self, state: ResearchState) -> None:
        req = self._req(state)
        plan = self._build_plan(state, req)
        state.artifacts["plan"] = plan
        qp = plan.get("_query_plan_obj")
        if self.policy is not None and hasattr(self.policy,
                                               "authorize_request") \
                and qp is not None:
            # Authorize once against the primary planned query.
            primary = self._search_requests_for(req, plan)[0]
            decision = self.policy.authorize_request(primary, qp)
            state.artifacts["policy_decision_id"] = decision.policy_decision_id
            state.stage("policy_gate").artifacts.update({
                "policy_decision_id": decision.policy_decision_id,
                "outcome": decision.outcome.value,
                "data_category": decision.data_category.value,
            })
            if not decision.allowed:
                raise PipelineAbort("denied",
                                    f"policy_denied: {decision.reason}")
        else:
            state.stage("policy_gate").artifacts["note"] = (
                "no standalone policy; orchestrator enforces per-search")

    # -- 3. query plan --------------------------------------------------------
    async def _h_query_plan(self, state: ResearchState) -> None:
        req = self._req(state)
        plan = state.artifacts.get("plan") or self._build_plan(state, req)
        searches = self._search_requests_for(req, plan)
        state.artifacts["search_requests"] = [
            {"query": s.query, "mode": s.mode, "limit": s.limit,
             "domains": list(s.domains),
             "published_before": _dt_iso(s.published_before)}
            for s in searches
        ]
        state.stage("query_plan").artifacts.update({
            "queries": [s.query for s in searches],
            "mode": req.mode,
            "constraints": {
                "domains": list(req.domains),
                "excluded_domains": list(req.excluded_domains),
                "published_after": _dt_iso(req.published_after),
                "published_before": _dt_iso(req.published_before),
                "target_time": _dt_iso(req.target_time),
            },
            "rationale": plan.get("rationale", ""),
        })

    # -- 4. provider execution -------------------------------------------------
    async def _h_provider_execution(self, state: ResearchState) -> None:
        req = self._req(state)
        if self._sources_mode(req) == "corpus":
            # Corpus-only research: no web provider fan-out. Corpus hits
            # are gathered in the evidence-mapping stage instead.
            state.artifacts["search_responses"] = []
            state.artifacts["raw_results"] = []
            state.artifacts["provider_failures"] = []
            state.stage("provider_execution").artifacts.update({
                "searches": 0, "results": 0, "failures": 0,
                "note": "corpus-only mode: web providers skipped",
            })
            return
        searches = self._searches_from_artifacts(state)
        orchestrator = self._orchestrator_for(req.mode)
        if orchestrator is None:
            raise PipelineAbort(
                "insufficient_evidence",
                "no search orchestrator/providers configured")
        sem = asyncio.Semaphore(MAX_PARALLEL_SEARCHES)

        async def _one(sr: SearchRequest) -> SearchResponse:
            async with sem:
                return await self._call_search(orchestrator, sr)

        responses = list(await asyncio.gather(*[_one(s) for s in searches]))
        state.artifacts["search_responses"] = [
            _response_to_dict(r) for r in responses]
        all_results = [res for r in responses for res in r.results]
        state.artifacts["raw_results"] = [
            _result_to_dict(r) for r in all_results]
        failures = [f for r in responses for f in r.failures]
        state.artifacts["provider_failures"] = [
            {"provider": f.provider,
             "kind": f.error.kind.value if hasattr(f.error.kind, "value")
             else str(f.error.kind),
             "retryable": f.error.retryable} for f in failures]
        state.artifacts["policy_decision_ids"] = [
            r.policy_decision_id for r in responses if r.policy_decision_id]
        state.stage("provider_execution").artifacts.update({
            "searches": len(searches),
            "results": len(all_results),
            "failures": len(failures),
            "degraded": any(r.degraded for r in responses),
        })
        if not all_results:
            raise PipelineAbort(
                "insufficient_evidence",
                "no usable search results returned by providers")

    # -- 5. normalization -------------------------------------------------------
    async def _h_normalization(self, state: ResearchState) -> None:
        results = state.artifacts.get("raw_results") or []
        # Orchestrator already canonicalized URLs; ensure it here too for
        # merged multi-query sets and record per-query provenance.
        seen_queries: dict[str, list[str]] = {}
        normalized = []
        for r in results:
            r = dict(r)
            r["canonical_url"] = canonicalize_url(str(r.get("url") or ""))
            normalized.append(r)
            prov = r.get("provider") or "unknown"
            seen_queries.setdefault(r["canonical_url"], []).append(prov)
        state.artifacts["normalized_results"] = normalized
        state.stage("normalization").artifacts.update({
            "count": len(normalized),
            "providers": sorted({r.get("provider") for r in normalized
                                 if r.get("provider")}),
        })

    # -- 6. deduplication ---------------------------------------------------------
    async def _h_dedup(self, state: ResearchState) -> None:
        results = state.artifacts.get("normalized_results") or []
        by_url: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        for r in results:
            key = r.get("canonical_url") or r.get("url") or ""
            if not key:
                continue
            if key not in by_url:
                by_url[key] = dict(r)
                by_url[key]["providers"] = [r.get("provider")]
                by_url[key].setdefault("lineage", {})
                order.append(key)
            else:
                existing = by_url[key]
                existing["providers"].append(r.get("provider"))
                # Keep the richer capture (fetched > partial > snippet).
                rank = {"fetched": 3, "partial": 2, "snippet_only": 1,
                        "blocked": 0, "failed": 0}
                if rank.get(str(r.get("content_status")), 1) > \
                        rank.get(str(existing.get("content_status")), 1):
                    merged = dict(r)
                    merged["providers"] = existing["providers"]
                    merged["lineage"] = {**(existing.get("lineage") or {}),
                                         **(r.get("lineage") or {})}
                    by_url[key] = merged
                # lineage: syndicated copies never counted as independent
                t_new = _norm_title(r.get("title"))
                t_old = _norm_title(existing.get("title"))
                if t_new and t_new == t_old:
                    by_url[key].setdefault("lineage", {})[
                        "near_duplicate_titles"] = True
        deduped = [by_url[k] for k in order]
        state.artifacts["deduped_results"] = deduped
        state.stage("deduplication").artifacts.update({
            "before": len(results), "after": len(deduped),
            "duplicates_removed": len(results) - len(deduped),
        })

    # -- 7. selection --------------------------------------------------------------
    async def _h_selection(self, state: ResearchState) -> None:
        req = self._req(state)
        results = list(state.artifacts.get("deduped_results") or [])
        mode = req.mode
        # Historical: keep ONLY archive/feed evidence. Live/webpage hits are
        # dropped here — never substituted (spec hard rule). A result counts
        # as historical when it came from an archive-category provider or its
        # metadata declares an archive/feed source type.
        if mode == "historical":
            archive_providers = {
                n for n, p in self.providers.items()
                if getattr(p, "category", None) == "archive"
            }
            def _hist_ok(r: dict[str, Any]) -> bool:
                if archive_providers and r.get("provider") in archive_providers:
                    return True
                return _is_historical_source(r)
            kept = [r for r in results if _hist_ok(r)]
            dropped = len(results) - len(kept)
            if dropped:
                state.notes.append(
                    f"historical: dropped {dropped} non-archive/feed result(s); "
                    "live sources are never substituted for historical evidence")
            results = kept
        # Diversity pass: cap per-domain then global cap.
        per_domain_cap = 2 if mode == "deep" else 3
        domain_counts: dict[str, int] = {}
        selected: list[dict[str, Any]] = []
        select_limit = req.select_limit or DEFAULT_SELECT_LIMITS.get(
            mode, 8)
        for r in results:
            host = urllib.parse.urlparse(
                str(r.get("canonical_url") or r.get("url") or "")
            ).hostname or ""
            if domain_counts.get(host, 0) >= per_domain_cap:
                continue
            domain_counts[host] = domain_counts.get(host, 0) + 1
            selected.append(r)
            if len(selected) >= select_limit:
                break
        for i, r in enumerate(selected, 1):
            r["marker"] = f"S{i}"
        state.artifacts["selected_results"] = selected
        state.stage("selection").artifacts.update({
            "selected": len(selected), "dropped_for_diversity":
                len(results) - len(selected),
        })
        if not selected and not self._expect_corpus(req):
            raise PipelineAbort(
                "insufficient_evidence",
                "no selectable evidence remained after filtering")

    # -- 8. safe fetch ---------------------------------------------------------------
    async def _h_safe_fetch(self, state: ResearchState) -> None:
        req = self._req(state)
        selected = state.artifacts.get("selected_results") or []
        fetch_limit = req.fetch_limit or DEFAULT_FETCH_LIMITS.get(
            req.mode, 5)
        targets = selected[:fetch_limit]
        fetcher = self._get_fetcher()
        sem = asyncio.Semaphore(4)
        results: dict[str, Any] = {}

        async def _fetch_one(r: dict[str, Any]) -> None:
            url = str(r.get("canonical_url") or r.get("url") or "")
            if not url:
                return
            async with sem:
                try:
                    out = fetcher(url)
                    if inspect.isawaitable(out):
                        out = await out
                    results[url] = out
                except Exception as exc:  # noqa: BLE001 - honest failure
                    results[url] = {"status": FetchStatus.FAILED,
                                    "error": f"{type(exc).__name__}: {exc}"}

        await asyncio.gather(*[_fetch_one(r) for r in targets])
        # Normalize fetch results to plain dicts for JSON-safe artifacts.
        clean: dict[str, Any] = {}
        for url, res in results.items():
            clean[url] = _fetch_result_to_dict(res)
        state.artifacts["fetches"] = clean
        fetched = sum(1 for v in clean.values()
                      if str(v.get("status")) in
                      {"fetched", "partial", "FetchStatus.FETCHED"})
        state.stage("safe_fetch").artifacts.update({
            "attempted": len(targets), "succeeded": fetched,
            "statuses": {u: v.get("status") for u, v in clean.items()},
        })
        state.notes.append(
            f"safe_fetch: {fetched}/{len(targets)} sources fetched; "
            "remainder remain snippet/metadata-only")

    # -- 9. extraction ------------------------------------------------------------------
    async def _h_extraction(self, state: ResearchState) -> None:
        fetches = state.artifacts.get("fetches") or {}
        spans_total = 0
        for rec in fetches.values():
            text = str(rec.get("text") or "")
            if text:
                spans_total += len(syn._make_spans(text))
        state.stage("extraction").artifacts.update({
            "sources_with_text": sum(1 for v in fetches.values()
                                     if v.get("text")),
            "spans_extracted": spans_total,
            "note": "headings/paragraphs preserved as labelled spans; "
                    "no active content executed",
        })

    # -- 10. source assessment ------------------------------------------------------------
    async def _h_source_assessment(self, state: ResearchState) -> None:
        selected = state.artifacts.get("selected_results") or []
        fetches = state.artifacts.get("fetches") or {}
        assessments = []
        for r in selected:
            url = str(r.get("canonical_url") or r.get("url") or "")
            fetch = fetches.get(url) or {}
            host = urllib.parse.urlparse(url).hostname or ""
            publisher = r.get("publisher") or host
            primary = bool(re.search(
                r"\.(gov|mil|edu)(\.|$)|^www\.(who|un|europa)\.",
                host, re.IGNORECASE))
            snippet_only = str(fetch.get("status") or "") not in {
                "fetched", "partial"} and not fetch.get("text")
            assessments.append({
                "marker": r.get("marker"), "url": url,
                "publisher": publisher,
                "source_type": r.get("source_type") or "webpage",
                "likely_primary": primary,
                "independent_domain": host,
                "snippet_only": bool(snippet_only),
                "published_at": _dt_iso(r.get("published_at")),
                "retrieved_at": _dt_iso(r.get("retrieved_at")),
                "limitations": (["snippet_only"] if snippet_only else [])
                + (["syndicated_or_duplicate_group"]
                   if (r.get("lineage") or {}).get("near_duplicate_titles")
                   else []),
            })
        state.artifacts["source_assessments"] = assessments
        state.stage("source_assessment").artifacts.update({
            "assessed": len(assessments),
            "snippet_only": sum(1 for a in assessments if a["snippet_only"]),
        })

    # -- 11. evidence mapping ----------------------------------------------------------------
    async def _h_evidence_mapping(self, state: ResearchState) -> None:
        req = self._req(state)
        selected = state.artifacts.get("selected_results") or []
        fetches = state.artifacts.get("fetches") or {}
        # RES-002: query the internal corpus through the wired retriever
        # (authorized collection ids only) and merge with any manually
        # supplied corpus_sources — web and corpus stay separate groups.
        corpus_sources = await self._corpus_sources(state, req)
        web_sources = [] if self._sources_mode(req) == "corpus" else [
            {
                "url": str(r.get("canonical_url") or r.get("url") or ""),
                "title": r.get("title"),
                "publisher": r.get("publisher"),
                "source_type": r.get("source_type") or "webpage",
                "published_at": r.get("published_at"),
                "retrieved_at": r.get("retrieved_at"),
                "content_status": r.get("content_status"),
                "source_id": r.get("source_id"),
                "content_hash": r.get("content_hash"),
                "lineage": r.get("lineage") or {},
                "snippet": r.get("snippet"),
                "marker": r.get("marker"),
            } for r in selected]
        bundle = syn.build_evidence_bundle(
            req.query, req.mode,
            web_sources=web_sources,
            fetches=fetches,
            corpus_sources=corpus_sources,
        )
        if not bundle.all_items:
            raise PipelineAbort(
                "insufficient_evidence",
                "no web or corpus evidence was retrieved")
        # Re-key fetch dict: build_evidence_bundle looks up by url.
        state.artifacts["evidence_bundle"] = bundle.to_dict()
        state.artifacts["_bundle_obj"] = bundle  # replaced before persist
        state.stage("evidence_mapping").artifacts.update({
            "web_sources": len(bundle.web),
            "corpus_sources": len(bundle.corpus),
            "corpus_retrieved": int(
                state.artifacts.get("corpus_hits") or 0),
            "fetched": sum(1 for i in bundle.all_items
                           if not i.snippet_only),
            "provenance_groups": "web and corpus kept separate",
        })

    # -- 12. synthesis -------------------------------------------------------------------------
    async def _h_synthesis(self, state: ResearchState) -> None:
        req = self._req(state)
        bundle = state.artifacts.get("_bundle_obj")
        if bundle is None:
            bundle = syn.EvidenceBundle(question=req.query, mode=req.mode,
                                        generated_at=_utcnow_iso())
        synth = await syn.synthesize_answer(
            bundle, llm=self.llm,
            max_evidence_chars=self.max_evidence_chars,
            extra_instructions=(
                f"Research mode: {req.mode}. "
                + ("Target time for historical evidence: "
                   f"{_dt_iso(req.target_time)}. "
                   if req.mode == "historical" else "")))
        state.artifacts["synthesis"] = {
            "answer": synth.answer,
            "used_llm": synth.used_llm,
            "truncated_evidence": synth.truncated_evidence,
        }
        state.stage("synthesis").artifacts.update({
            "used_llm": synth.used_llm,
            "answer_chars": len(synth.answer),
        })

    # -- 13. validation ------------------------------------------------------------------------------
    async def _h_validation(self, state: ResearchState) -> None:
        req = self._req(state)
        bundle = state.artifacts.get("_bundle_obj")
        answer = (state.artifacts.get("synthesis") or {}).get("answer", "")
        if bundle is None:
            bundle = syn.EvidenceBundle(question=req.query, mode=req.mode,
                                        generated_at=_utcnow_iso())
        report = syn.validate_citations(answer, bundle)
        state.artifacts["citation_report"] = report.to_dict()
        state.stage("validation").artifacts.update(report.to_dict())
        if not report.valid:
            state.notes.append(
                f"validation: unresolved citation markers "
                f"{report.unresolved}; answer kept but flagged")
        if report.snippet_only_markers:
            state.notes.append(
                "validation: claims cite snippet-only sources "
                f"{report.snippet_only_markers}; support is limited")
        # RES-001: claim-level support heuristic — a resolved marker does
        # not prove the source supports the claim.
        summary = report.support_summary or {}
        if summary.get("total"):
            state.artifacts["claim_support"] = dict(summary)
            if report.unsupported_claims:
                bad = [c.get("claim", "")[:80] for c in report.claim_checks
                       if str(c.get("verdict", "")).endswith("unsupported")
                       or str(c.get("verdict", "")).endswith("unverifiable")]
                state.notes.append(
                    "validation: "
                    f"{report.unsupported_claims}/{summary['total']} claim(s) "
                    "lack heuristic support in their cited sources "
                    f"(unrelated-source check, not entailment): "
                    + "; ".join(bad[:3]))
            if not report.all_claims_supported:
                state.notes.append(
                    "validation: answer is NOT fully claim-verified; "
                    "citation existence != source support")

    # -- 14. presentation --------------------------------------------------------------------------------
    async def _h_presentation(self, state: ResearchState) -> None:
        req = self._req(state)
        bundle = state.artifacts.get("_bundle_obj")
        synth = state.artifacts.get("synthesis") or {}
        report = state.artifacts.get("citation_report") or {}
        if bundle is None:
            bundle = syn.EvidenceBundle(question=req.query, mode=req.mode,
                                        generated_at=_utcnow_iso())
        freshness = self._freshness_label(req, bundle)
        limitations = list(bundle.limitations)
        if report.get("snippet_only_markers"):
            limitations.append(
                "Some claims rest on snippet/metadata-only sources.")
        _sup = report.get("support_summary") or {}
        if _sup.get("unsupported") or _sup.get("unverifiable"):
            limitations.append(
                f"{_sup.get('unsupported', 0) + _sup.get('unverifiable', 0)} "
                "claim(s) could not be matched to their cited sources "
                "(lexical support check — not entailment; human/model "
                "review recommended before relying on them).")
        if req.mode == "historical":
            limitations.append(
                f"Historical evidence target: {_dt_iso(req.target_time)}; "
                "only archive/feed sources were used.")
        markdown = syn.render_markdown(
            synth.get("answer", ""), bundle,
            freshness_label=freshness, limitations=limitations)
        state.artifacts["presentation"] = {
            "markdown": markdown,
            "freshness_label": freshness,
        }
        state.stage("presentation").artifacts.update({
            "answer_chars": len(markdown), "freshness": freshness,
        })

    # -- 15. persistence ------------------------------------------------------------------------------------
    async def _h_persistence(self, state: ResearchState) -> None:
        # Claims -> v4_claims via evidence service (best-effort).
        req = self._req(state)
        bundle = state.artifacts.get("_bundle_obj")
        answer = (state.artifacts.get("synthesis") or {}).get("answer", "")
        registered = 0
        if self.evidence_service is not None and bundle is not None:
            claims = syn.extract_claims(
                answer, bundle,
                evidence_service=self.evidence_service,
                tenant_id=req.tenant_id, workspace_id=req.workspace_id,
                run_id=state.run_id)
            registered = sum(1 for c in claims if c.get("persisted"))
            state.artifacts["claims"] = [
                {"text": c["text"], "markers": c["markers"],
                 "claim_id": c["claim_id"], "persisted": c["persisted"]}
                for c in claims]
        state.artifacts["claims_registered"] = registered
        # The store row is finalized by run(); keep artifacts JSON-safe.
        state.artifacts.pop("_bundle_obj", None)
        state.stage("persistence").artifacts.update({
            "claims_registered": registered,
            "store": "v4_research_runs" if self.store else "none",
        })

    # ------------------------------------------------------------ internals
    @staticmethod
    def _req(state: ResearchState) -> ResearchRequest:
        # ``to_dict()`` nests caller extras under ``"extra"``; flatten them
        # back to top level so ``from_payload`` routes them into
        # ``ResearchRequest.extra`` again (same convention as the router's
        # ``_payload_request``).
        stored = dict(state.request or {})
        nested = stored.pop("extra", None)
        if isinstance(nested, dict):
            for key, value in nested.items():
                stored.setdefault(key, value)
        return ResearchRequest.from_payload(
            {"request": stored,
             "mode": state.mode,
             "workspace_id": state.workspace_id,
             "owner_id": state.owner_id,
             "tenant_id": state.tenant_id})

    # -- corpus retrieval (RES-002) -----------------------------------------
    @staticmethod
    def _sources_mode(req: ResearchRequest) -> str:
        """``extra["sources"]``: ``web`` | ``corpus`` | ``hybrid`` (default)."""
        mode = str(req.extra.get("sources") or "hybrid").lower()
        return mode if mode in {"web", "corpus", "hybrid"} else "hybrid"

    def _expect_corpus(self, req: ResearchRequest) -> bool:
        """True when corpus evidence may satisfy the run without web hits."""
        return self._sources_mode(req) != "web" and (
            self.corpus_search is not None
            or bool(req.extra.get("corpus_sources")))

    async def _corpus_sources(self, state: ResearchState,
                              req: ResearchRequest) -> list[dict[str, Any]]:
        """Authorized corpus hits + caller-supplied corpus_sources.

        Order: manual ``extra["corpus_sources"]`` first (explicit caller
        intent), then retriever hits per planned query. Dedup is per
        provenance class — corpus keys never collide with web URLs.
        """
        manual = [
            dict(s) for s in (req.extra.get("corpus_sources") or [])
            if isinstance(s, Mapping)
        ]
        if self.corpus_search is None or self._sources_mode(req) == "web":
            return dedupe_corpus_sources(manual)
        collection_ids = [
            str(c) for c in (
                req.extra.get("corpus_collection_ids")
                or req.extra.get("collection_ids") or [])
            if c
        ]
        if not collection_ids:
            state.notes.append(
                "corpus retrieval skipped: no authorized collection ids")
            return dedupe_corpus_sources(manual)
        plan = state.artifacts.get("plan") or {}
        queries = [str(q) for q in (plan.get("queries") or [req.query])
                   if str(q or "").strip()][:4]
        per_query = max(3, (req.select_limit
                            or DEFAULT_SELECT_LIMITS.get(req.mode, 8)) // 2)
        hits_out: list[dict[str, Any]] = []
        total_hits = 0
        errors = 0
        for query in queries:
            try:
                hits = await self._call_corpus_search(
                    query, collection_ids=collection_ids, limit=per_query)
            except Exception as exc:  # noqa: BLE001 - honest degradation
                errors += 1
                state.notes.append(
                    f"corpus retrieval failed for {query!r}: "
                    f"{type(exc).__name__}: {exc}"[:300])
                continue
            if not hits:
                continue
            total_hits += len(hits)
            for hit in hits:
                if isinstance(hit, Mapping):
                    hits_out.append(corpus_record_to_source(hit))
        state.artifacts["corpus_hits"] = total_hits
        state.artifacts["corpus_queries"] = queries
        if errors:
            state.artifacts["corpus_errors"] = errors
        if total_hits:
            state.notes.append(
                f"corpus retrieval: {total_hits} internal hit(s) across "
                f"{len(queries)} quer(ies) "
                f"({len(collection_ids)} authorized collection(s))")
        return dedupe_corpus_sources(manual + hits_out)

    async def _call_corpus_search(self, query: str, *,
                                  collection_ids: list[str],
                                  limit: int) -> Any:
        """Invoke the corpus_search callable (sync or async)."""
        fn = self.corpus_search
        assert fn is not None
        try:
            out = fn(query, collection_ids=collection_ids, limit=limit)
        except TypeError:
            out = fn(query, limit)
        if inspect.isawaitable(out):
            out = await out
        return out or []

    def _build_plan(self, state: ResearchState,
                    req: ResearchRequest) -> dict[str, Any]:
        intent = state.artifacts.get("intent") or classify_intent(
            req.query, req.mode).value
        if req.mode == "deep":
            queries = _expand_queries_deep(req.query, llm=self.llm)
        elif req.mode == "exact":
            queries = [_exact_query(req)]
        elif req.mode == "historical":
            queries = [req.query]
        else:
            queries = [req.query]
        qp = None
        try:
            from rama_server.v4.owis.contracts import QueryPlan
            target = _target_time(req)
            qp = QueryPlan(
                intent=SearchIntent(intent),
                original_query=req.query,
                rewritten_queries=queries[1:],
                domains=list(req.domains),
                excluded_domains=list(req.excluded_domains),
                language=req.language,
                region=req.region,
                published_after=req.published_after,
                published_before=(req.published_before
                                  or (target if req.mode == "historical"
                                      else None)),
                desired_evidence=["direct_statement", "corroboration"],
                provider_names=self._provider_names_for(req.mode),
                limit=req.limit,
                safe_search=req.safe_search,
                rationale=f"mode={req.mode}; intent={intent}; "
                          f"queries={len(queries)}",
                private_excerpt_approved=req.private_excerpt_approved,
                restricted_approved=req.restricted_approved,
            )
        except Exception:  # noqa: BLE001 - plan record is best-effort
            qp = None
        return {
            "intent": intent,
            "queries": queries,
            # JSON-safe record for checkpoints; live model kept under an
            # underscore key (excluded from serialization) for the policy gate.
            "query_plan": (qp.model_dump(mode="json")
                           if qp is not None else None),
            "_query_plan_obj": qp,
            "rationale": f"mode={req.mode}; {len(queries)} planned quer(ies)",
        }

    def _provider_names_for(self, mode: str) -> list[str]:
        if not self.providers:
            orch = self.orchestrator
            if orch is not None and hasattr(orch, "providers"):
                return list(getattr(orch, "providers", {}).keys())
            return []
        if mode == "historical":
            names = [n for n, p in self.providers.items()
                     if getattr(p, "category", None) == "archive"]
            return names or list(self.providers.keys())
        return list(self.providers.keys())

    def _search_requests_for(self, req: ResearchRequest,
                             plan: Mapping[str, Any]) -> list[SearchRequest]:
        queries = list(plan.get("queries") or [req.query])
        mode = req.mode if req.mode in MODES else "quick"
        out = []
        for q in queries:
            effective_mode = mode
            if mode == "deep" and q != req.query:
                effective_mode = "deep"
            out.append(_to_search_request(req, q, effective_mode))
        return out

    def _searches_from_artifacts(self, state: ResearchState
                                 ) -> list[SearchRequest]:
        """Rebuild SearchRequest objects persisted in stage 3 artifacts."""
        req = self._req(state)
        plan = state.artifacts.get("plan") or self._build_plan(state, req)
        return self._search_requests_for(req, plan)

    def _orchestrator_for(self, mode: str) -> Any | None:
        if mode != "historical":
            return self.orchestrator
        return self._historical_orchestrator()

    def _historical_orchestrator(self) -> Any | None:
        """Archive-only view for historical mode.

        Only providers whose ``category == "archive"`` are used. If none are
        configured the run proceeds with an empty provider set — the
        selection stage then yields ``insufficient_evidence`` rather than
        substituting live results.
        """
        if self._archive_orchestrator is not None:
            return self._archive_orchestrator
        archive_providers = {
            n: p for n, p in self.providers.items()
            if getattr(p, "category", None) == "archive"
        }
        if not archive_providers:
            # Fall back to the full orchestrator but mark all results as
            # suspect — selection still filters to archive/feed source types.
            return self.orchestrator
        if isinstance(self.orchestrator, SearchOrchestrator):
            self._archive_orchestrator = SearchOrchestrator(
                archive_providers, self.policy or self.orchestrator.policy,
                registry=getattr(self.orchestrator, "registry", None),
                quotas=getattr(self.orchestrator, "quotas", None),
                default_quota=getattr(self.orchestrator, "default_quota", None),
                max_concurrency=getattr(self.orchestrator,
                                        "max_concurrency", 4),
                intent_classifier=getattr(self.orchestrator,
                                          "intent_classifier", None),
            )
        else:
            # Callable orchestrator: cannot subset providers; rely on the
            # selection-stage archive/feed filter instead.
            return self.orchestrator
        return self._archive_orchestrator

    async def _call_search(self, orchestrator: Any,
                           request: SearchRequest) -> SearchResponse:
        result = orchestrator.search(request)
        if inspect.isawaitable(result):
            return await result
        return result

    def _get_fetcher(self) -> Callable[..., Any]:
        if self._fetcher is not None:
            return self._fetcher
        from rama_server.v4.owis.fetch import FetchPolicy, fetch_url
        policy = FetchPolicy()

        async def _default(url: str) -> Any:
            # Blocking SSRF-hardened fetcher runs off the event loop.
            return await asyncio.to_thread(fetch_url, url, policy)
        return _default

    # ------------------------------------------------------------ results
    def _result(self, state: ResearchState, request: ResearchRequest,
                status: str, *, error: str | None = None
                ) -> ResearchRunResult:
        presentation = state.artifacts.get("presentation") or {}
        bundle = state.artifacts.get("evidence_bundle") or {}
        synth = state.artifacts.get("synthesis") or {}
        citations = []
        for group in ("web", "corpus"):
            for item in bundle.get(group) or []:
                citations.append({
                    "marker": item.get("marker"),
                    "title": item.get("title"),
                    "url": item.get("url"),
                    "provenance": item.get("provenance"),
                    "snippet_only": item.get("snippet_only"),
                    "fetch_status": item.get("fetch_status"),
                })
        stages = [state.stages[n].to_dict() for n in STAGES]
        return ResearchRunResult(
            run_id=state.run_id, status=status, mode=request.mode,
            query=request.query,
            answer=presentation.get("markdown") or synth.get("answer", ""),
            citations=citations,
            evidence_bundle={k: v for k, v in bundle.items()
                             if k in {"groups", "limitations"}},
            stages=stages, notes=list(state.notes),
            claims_registered=int(state.artifacts.get(
                "claims_registered") or 0),
            degraded=bool(state.artifacts.get("provider_failures")),
            error=error,
        )

    def _result_dict(self, state: ResearchState, request: ResearchRequest,
                     status: str) -> dict[str, Any]:
        # JSON-safe subset persisted on the run row.
        presentation = state.artifacts.get("presentation") or {}
        return {
            "run_id": state.run_id, "status": status, "mode": request.mode,
            "query": request.query,
            "answer": presentation.get("markdown", "")[:50_000],
            "notes": list(state.notes),
            "claims_registered": state.artifacts.get("claims_registered", 0),
        }

    def _freshness_label(self, req: ResearchRequest,
                         bundle: Any) -> str:
        """Freshness label per FRESHNESS_AND_CACHE_POLICY (task-specific)."""
        if req.mode == "historical":
            return (f"historical evidence; target time "
                    f"{_dt_iso(req.target_time) or 'unset'}")
        stamps = [
            str(i.retrieved_at or i.published_at or "")
            for i in getattr(bundle, "all_items", [])
        ]
        stamps = [s for s in stamps if s]
        newest = max(stamps) if stamps else None
        base = f"retrieved evidence as of {newest}" if newest else \
            "freshness unknown (no timestamps)"
        if req.mode == "quick":
            base += "; quick-mode snapshot"
        return base

    # ------------------------------------------------------------ events
    def _emit(self, event_type: str, state: ResearchState,
              payload: Mapping[str, Any]) -> None:
        """Emit a v4 domain event via the shared emitter when available."""
        try:
            from rama_server.v4.events import emitter as _emitter
            conn = getattr(self.store, "connection", None) \
                if self.store is not None else None
            if conn is None:
                return
            _emitter.emit(
                conn, tenant_id=state.tenant_id or "default",
                event_type=event_type,
                object_type="research_run", object_id=state.run_id,
                actor={"kind": "service", "id": "v4.research"},
                payload=dict(payload),
                correlation_id=state.job_id or state.run_id,
            )
            conn.commit()
        except Exception:  # noqa: BLE001 - events must not break the run
            pass


# ---------------------------------------------------------------------------
# Module helpers
# ---------------------------------------------------------------------------
def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_dt(value: str) -> datetime | None:
    text = value.strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).replace(
                tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _dt_iso(value: Any) -> str | None:
    if value is None:
        return None
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        return isoformat()
    return str(value)


def _norm_title(title: Any) -> str:
    return re.sub(r"\W+", " ", str(title or "").lower()).strip()


def _is_historical_source(result: Mapping[str, Any]) -> bool:
    """True when the result metadata marks archive/feed provenance."""
    meta = result.get("raw_metadata") or {}
    if isinstance(meta, str):
        return False
    st = str(meta.get("source_type") or result.get("source_type")
             or "").lower()
    if st in {"archive", "feed"}:
        return True
    # Provider-declared archive category on the hit.
    prov = str(result.get("provider") or "")
    return bool(re.search(r"archive|wayback|archive\.org", prov, re.I))


def _response_to_dict(resp: SearchResponse) -> dict[str, Any]:
    return {
        "search_id": resp.search_id,
        "mode": resp.mode,
        "query": resp.query,
        "intent": resp.intent.value if hasattr(resp.intent, "value")
        else str(resp.intent),
        "policy_decision_id": resp.policy_decision_id,
        "degraded": resp.degraded,
        "results": len(resp.results),
        "failures": [{"provider": f.provider,
                      "kind": (f.error.kind.value
                               if hasattr(f.error.kind, "value")
                               else str(f.error.kind))}
                     for f in resp.failures],
        "notes": list(resp.notes),
    }


def _result_to_dict(res: SearchResult) -> dict[str, Any]:
    return {
        "provider": res.provider,
        "provider_result_id": res.provider_result_id,
        "title": res.title,
        "url": res.url,
        "snippet": res.snippet,
        "published_at": _dt_iso(res.published_at),
        "updated_at": _dt_iso(res.updated_at),
        "retrieved_at": _dt_iso(res.retrieved_at),
        "language": res.language,
        "content_status": (res.content_status.value
                           if hasattr(res.content_status, "value")
                           else str(res.content_status)),
        "source_id": res.source_id,
        "relevance_reasons": list(res.relevance_reasons),
    }


def _fetch_result_to_dict(res: Any) -> dict[str, Any]:
    """Normalize owis FetchResult / mapping / arbitrary object to a dict."""
    if isinstance(res, Mapping):
        status = res.get("status")
        return {
            "status": getattr(status, "value", status),
            "final_url": res.get("final_url"),
            "requested_url": res.get("requested_url"),
            "status_code": res.get("status_code"),
            "mime": res.get("mime") or res.get("mime_type"),
            "text": res.get("text"),
            "sha256": res.get("sha256") or res.get("content_hash"),
            "error": res.get("error"),
        }
    status = getattr(res, "status", None)
    return {
        "status": getattr(status, "value", status),
        "final_url": getattr(res, "final_url", None),
        "requested_url": getattr(res, "requested_url", None),
        "status_code": getattr(res, "status_code", None),
        "mime": getattr(res, "mime", None),
        "text": getattr(res, "text", None),
        "sha256": getattr(res, "sha256", None),
        "error": getattr(res, "error", None),
    }
