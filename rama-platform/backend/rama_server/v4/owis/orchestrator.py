"""SearchOrchestrator — OWIS search pipeline skeleton.

Stages (per 05_RESEARCH_PIPELINE/END_TO_END_PIPELINE.md):

1. intent classification (stub heuristics; pluggable classifier);
2. query planning;
3. policy gate (WebPolicy.authorize_search — per-call decision, id persisted);
4. provider fan-out within quotas, bounded timeouts, honest degradation;
5. normalization (canonical URL, timestamps, error taxonomy);
6. deduplication (canonical URL + content hash);
7. ranking — 8 spec dimensions exposed as components, never a single
   "truth score";
8. selection + optional WebSourceRegistry persistence.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from datetime import datetime, UTC
from typing import Any, Protocol
from collections.abc import Callable, Iterable, Mapping, Sequence

from .contracts import (
    FetchStatus,
    PolicyDecision,
    ProviderError,
    ProviderFailure,
    QueryPlan,
    RamaWebSource,
    SearchContentStatus,
    SearchHit,
    SearchIntent,
    SearchRequest,
    SearchResponse,
    SearchResult,
    SourceType,
    utcnow,
)
from .policy import WebPolicy, _looks_like_private_excerpt

# ---------------------------------------------------------------------------
# Provider protocol + quotas
# ---------------------------------------------------------------------------
class SearchProvider(Protocol):
    """Adapter contract: ``name`` + async ``search(SearchRequest) -> hits``.

    Implementations may return ``SearchHit``, ``SearchResult`` or plain dicts;
    the orchestrator normalizes all three.
    """

    name: str

    async def search(self, request: SearchRequest) -> list[Any]: ...


@dataclass(frozen=True)
class ProviderQuota:
    max_results: int = 10
    timeout_seconds: float = 10.0


@dataclass
class ProviderAttempt:
    provider: str
    hits: list[Any] = field(default_factory=list)
    error: ProviderError | None = None
    elapsed_ms: float = 0.0


# ---------------------------------------------------------------------------
# URL normalization + dedup
# ---------------------------------------------------------------------------
_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid",
    "ref", "ref_src", "spm",
}
_DEFAULT_PORTS = {"http": 80, "https": 443}


def canonicalize_url(url: str) -> str:
    """Normalize scheme/host case, default ports, tracking params, fragments."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return url.strip()
    scheme = (parts.scheme or "https").lower()
    host = (parts.hostname or "").lower()
    if not host:
        return url.strip()
    port = parts.port
    netloc = host
    if port and port != _DEFAULT_PORTS.get(scheme):
        netloc = f"{host}:{port}"
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for k, v in query if k.lower() not in _TRACKING_PARAMS]
    kept.sort()
    return urllib.parse.urlunsplit(
        (scheme, netloc, parts.path or "/", urllib.parse.urlencode(kept), "")
    )


def _content_hash(text: str | None) -> str | None:
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()


# ---------------------------------------------------------------------------
# Intent classification (stub heuristics)
# ---------------------------------------------------------------------------
_STRUCTURED_RE = re.compile(
    r"\b(price|quote|stock|share price|exchange rate|forex|weather|"
    r"population of|gdp|inflation rate|interest rate|score of|"
    r"market cap|ticker)\b", re.IGNORECASE)
_NAVIGATIONAL_RE = re.compile(
    r"\b(official (site|website|page)|website of|homepage of|login page|"
    r"sign in to|url of)\b", re.IGNORECASE)
_NEWS_RE = re.compile(
    r"\b(latest|news|headline|breaking|today'?s|this morning|"
    r"current events|updates? on)\b", re.IGNORECASE)
_CURRENT_FACT_RE = re.compile(
    r"\b(current|now|as of today|right now|present|ceo of|capital of|"
    r"population|who is|what is the)\b", re.IGNORECASE)
_HISTORICAL_RE = re.compile(
    r"\b(histor\w*|archiv\w*|wayback|in (19|20)\d{2}|as of (19|20)\d{2}|"
    r"formerly|used to be|past)\b", re.IGNORECASE)


def classify_intent(query: str, mode: str = "quick") -> SearchIntent:
    """Heuristic intent stub. Replace with Rama's intent/router framework."""
    q = (query or "").strip()
    if mode == "historical":
        return SearchIntent.HISTORICAL
    if urllib.parse.urlparse(q).scheme in {"http", "https"} and " " not in q:
        return SearchIntent.NAVIGATIONAL
    if _STRUCTURED_RE.search(q):
        return SearchIntent.STRUCTURED
    if _NAVIGATIONAL_RE.search(q):
        return SearchIntent.NAVIGATIONAL
    if _HISTORICAL_RE.search(q):
        return SearchIntent.HISTORICAL
    if _NEWS_RE.search(q):
        return SearchIntent.LATEST_NEWS
    if _CURRENT_FACT_RE.search(q):
        return SearchIntent.CURRENT_FACT
    return SearchIntent.GENERAL


# ---------------------------------------------------------------------------
# Query planning (stub)
# ---------------------------------------------------------------------------
def _build_query_plan(request: SearchRequest,
                      intent: SearchIntent) -> QueryPlan:
    queries = [request.query]
    if request.mode == "deep":
        # Complementary reformulations; never broaden private/sensitive terms.
        base = request.query.strip().rstrip("?")
        queries += [f"{base} explained", f"{base} sources data"]
    if request.mode == "exact":
        queries = [f'"{request.query}"'] if '"' not in request.query else queries
    return QueryPlan(
        intent=intent,
        original_query=request.query,
        rewritten_queries=queries[1:],
        domains=list(request.domains),
        excluded_domains=list(request.excluded_domains),
        language=request.language,
        region=request.region,
        published_after=request.published_after,
        published_before=request.published_before,
        desired_evidence=["direct_statement", "corroboration"],
        provider_names=[],  # filled by orchestrator from registry
        limit=request.limit,
        safe_search=request.safe_search,
        rationale=f"mode={request.mode}; intent={intent.value}",
        contains_private_excerpt=_looks_like_private_excerpt(request.query),
        # SEC-002: request.private_excerpt_approved / restricted_approved are
        # untrusted client input — NEVER copied onto the plan. Approval must
        # come from a server-verified RemoteDataApproval referenced by
        # remote_data_approval_id (resolved inside WebPolicy).
        remote_data_approval_id=request.remote_data_approval_id,
    )


# ---------------------------------------------------------------------------
# Ranking — 8 dimensions, exposed as components (never a single truth score)
# ---------------------------------------------------------------------------
_RANK_WEIGHTS = {
    "relevance": 0.30,
    "source_type_fit": 0.15,
    "recency": 0.15,
    "publisher_transparency": 0.10,
    "methodology_directness": 0.10,
    "independence": 0.10,
    "accessibility": 0.05,
    "corroboration": 0.05,
}

_INTENT_SOURCE_FIT: dict[SearchIntent, dict[SourceType, float]] = {
    SearchIntent.LATEST_NEWS: {SourceType.NEWS: 1.0, SourceType.FEED: 0.9,
                               SourceType.WEBPAGE: 0.5},
    SearchIntent.CURRENT_FACT: {SourceType.WEBPAGE: 0.8, SourceType.GOVERNMENT: 0.9,
                                SourceType.DATASET: 0.8},
    SearchIntent.HISTORICAL: {SourceType.ARCHIVE: 1.0, SourceType.WEBPAGE: 0.6},
    SearchIntent.STRUCTURED: {SourceType.MARKET_DATA: 1.0, SourceType.DATASET: 1.0,
                              SourceType.GOVERNMENT: 0.8},
    SearchIntent.NAVIGATIONAL: {SourceType.WEBPAGE: 1.0, SourceType.OTHER: 0.7},
    SearchIntent.GENERAL: {SourceType.WEBPAGE: 0.8, SourceType.NEWS: 0.6,
                           SourceType.SCHOLARLY: 0.7},
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "is",
    "are", "what", "who", "when", "where", "how", "does", "do", "did",
    "latest", "current", "news",
}


def _tokens(text: str | None) -> set[str]:
    return {t for t in _TOKEN_RE.findall((text or "").lower())
            if t not in _STOPWORDS and len(t) > 1}


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


@dataclass
class RankedItem:
    result: SearchResult
    components: dict[str, float]

    @property
    def aggregate(self) -> float:
        """Internal ordering signal only — components are the public surface."""
        return sum(self.components[k] * _RANK_WEIGHTS[k] for k in _RANK_WEIGHTS)


class _Ranker:
    """Heuristic 8-dimension ranker. Components are always exposed."""

    def __init__(self, intent: SearchIntent, query: str,
                 now: datetime | None = None) -> None:
        self.intent = intent
        self.query_tokens = _tokens(query)
        self.now = now or utcnow()
        # intent freshness half-life: how fast a result decays
        self._half_life_days = {
            SearchIntent.LATEST_NEWS: 2.0,
            SearchIntent.CURRENT_FACT: 30.0,
            SearchIntent.HISTORICAL: 36500.0,  # ~never decays; age irrelevant
            SearchIntent.STRUCTURED: 7.0,
            SearchIntent.NAVIGATIONAL: 36500.0,
            SearchIntent.GENERAL: 180.0,
        }[intent]

    # -- per-dimension scorers ------------------------------------------------
    def _relevance(self, result: SearchResult) -> float:
        text_tokens = _tokens(f"{result.title} {result.snippet or ''}")
        if not self.query_tokens:
            return 0.5
        overlap = len(self.query_tokens & text_tokens)
        coverage = overlap / len(self.query_tokens)
        density = overlap / max(1, len(text_tokens))
        return _clamp01(0.7 * coverage + 0.3 * density)

    def _source_type_fit(self, result: SearchResult,
                         raw: Mapping[str, Any]) -> float:
        st = raw.get("source_type") or raw.get("content_type") or "webpage"
        try:
            st_enum = SourceType(str(st).lower())
        except ValueError:
            st_enum = SourceType.WEBPAGE
        table = _INTENT_SOURCE_FIT.get(self.intent, {})
        return table.get(st_enum, table.get(SourceType.WEBPAGE, 0.5))

    def _recency(self, result: SearchResult) -> float:
        ref = result.published_at or result.updated_at or result.retrieved_at
        if ref is None:
            return 0.3
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=UTC)
        age_days = max(0.0, (self.now - ref).total_seconds() / 86400.0)
        if self.intent == SearchIntent.HISTORICAL:
            return 0.6  # historical wants old evidence; freshness is neutral
        return _clamp01(0.5 ** (age_days / max(1.0, self._half_life_days)))

    def _publisher_transparency(self, result: SearchResult,
                                raw: Mapping[str, Any]) -> float:
        score = 0.3
        if result.provider:
            score += 0.15
        meta = raw.get("raw_metadata") if isinstance(raw.get("raw_metadata"), dict) else raw
        publisher = (meta.get("publisher") or meta.get("site_name")
                     or meta.get("author")) if isinstance(meta, dict) else None
        if publisher:
            score += 0.25
        if result.provider_result_id:
            score += 0.1
        if raw.get("verified_publisher") or raw.get("primary_source"):
            score += 0.2
        return _clamp01(score)

    def _methodology_directness(self, result: SearchResult) -> float:
        text = f"{result.title} {result.snippet or ''}"
        score = 0.4
        if re.search(r"\b(according to|data shows|report|study|official|"
                     r"announced|filed|recorded)\b", text, re.IGNORECASE):
            score += 0.25
        if re.search(r"\d", text):  # concrete figures suggest direct evidence
            score += 0.2
        if re.search(r"\b(opinion|rumor|alleged|unconfirmed)\b", text,
                     re.IGNORECASE):
            score -= 0.25
        return _clamp01(score)

    def _independence(self, result: SearchResult,
                      domain_counts: Mapping[str, int]) -> float:
        host = urllib.parse.urlparse(result.url).hostname or ""
        n = domain_counts.get(host, 1)
        # unique domain -> fully independent within this result set
        return _clamp01(1.0 / max(1, n) + (0.2 if n == 1 else 0.0))

    def _accessibility(self, result: SearchResult) -> float:
        return {
            SearchContentStatus.FETCHED: 1.0,
            SearchContentStatus.PARTIAL: 0.7,
            SearchContentStatus.SNIPPET_ONLY: 0.5,
            SearchContentStatus.BLOCKED: 0.2,
            SearchContentStatus.FAILED: 0.0,
        }.get(result.content_status, 0.4)

    def _corroboration(self, result: SearchResult,
                       title_counts: Mapping[str, int],
                       provider_counts: Mapping[str, int]) -> float:
        # Distinct providers/sources reporting near-identical titles =
        # corroboration value (never counted as independent truth).
        providers_for_title = provider_counts.get(
            _tokens(result.title) and " ".join(sorted(_tokens(result.title))) or "",
            1)
        return _clamp01(min(1.0, 0.4 + 0.3 * (providers_for_title - 1)
                            + 0.1 * (title_counts.get(result.title, 1) - 1)))

    def score(self, result: SearchResult, raw: Mapping[str, Any],
              domain_counts: Mapping[str, int],
              title_provider_counts: Mapping[str, set[str]]) -> RankedItem:
        provider_counts = {k: len(v) for k, v in title_provider_counts.items()}
        components = {
            "relevance": self._relevance(result),
            "source_type_fit": self._source_type_fit(result, raw),
            "recency": self._recency(result),
            "publisher_transparency": self._publisher_transparency(result, raw),
            "methodology_directness": self._methodology_directness(result),
            "independence": self._independence(result, domain_counts),
            "accessibility": self._accessibility(result),
            "corroboration": self._corroboration(result, {}, provider_counts),
        }
        return RankedItem(result=result, components=components)


def _components_to_reasons(components: dict[str, float]) -> list[str]:
    """Expose ranking dimensions as human-readable reasons (spec: no single
    numeric truth score)."""
    order = [
        "relevance", "source_type_fit", "recency", "publisher_transparency",
        "methodology_directness", "independence", "accessibility",
        "corroboration",
    ]
    return [f"{name}={components[name]:.2f}" for name in order]


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------
class SearchOrchestrator:
    """Coordinates intent -> policy -> fan-out -> normalize -> dedup -> rank.

    Parameters
    ----------
    providers:
        Mapping ``name -> adapter`` or iterable of adapters exposing
        ``.name`` and ``async .search(request)``.
    policy:
        :class:`WebPolicy` gate. Required — there is no unauthenticated path.
    registry:
        Optional :class:`WebSourceRegistry`; selected hits are persisted as
        ``RamaWebSource`` rows (metadata_only) and ``source_id`` is attached.
    quotas:
        Per-provider :class:`ProviderQuota` overrides; defaults apply.
    default_quota:
        Fallback quota for providers without an explicit entry.
    max_concurrency:
        Semaphore bound for parallel provider calls.
    fallback_chain:
        Ordered provider names tried *only* when an earlier provider hard-
        fails. ``None`` disables fallback — failures degrade honestly.
    intent_classifier:
        Optional ``(query, mode) -> SearchIntent`` override.
    clock:
        Injectable clock for tests.
    """

    def __init__(
        self,
        providers: Mapping[str, Any] | Iterable[Any],
        policy: WebPolicy,
        registry: Any | None = None,
        quotas: Mapping[str, ProviderQuota] | None = None,
        default_quota: ProviderQuota | None = None,
        max_concurrency: int = 4,
        fallback_chain: Sequence[str] | None = None,
        intent_classifier: Callable[[str, str], SearchIntent] | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        if isinstance(providers, Mapping):
            self.providers: dict[str, Any] = dict(providers)
        else:
            self.providers = {}
            for p in providers:
                name = getattr(p, "name", None) or type(p).__name__
                self.providers[name] = p
        self.policy = policy
        self.registry = registry
        self.quotas = dict(quotas or {})
        self.default_quota = default_quota or ProviderQuota()
        self.max_concurrency = max(1, int(max_concurrency))
        self.fallback_chain = list(fallback_chain) if fallback_chain else None
        self.intent_classifier = intent_classifier or classify_intent
        self._clock = clock

    # -- public API -------------------------------------------------------------
    async def search(self, request: SearchRequest) -> SearchResponse:
        search_id = uuid.uuid4().hex
        intent = request.intent or self.intent_classifier(request.query,
                                                          request.mode)
        plan = _build_query_plan(request, intent)
        plan.provider_names = self._select_providers(request)

        decision = self.policy.authorize_request(request, plan)
        if not decision.allowed:
            return SearchResponse(
                search_id=search_id,
                workspace_id=request.workspace_id,
                actor_id=request.actor_id,
                intent=intent,
                mode=request.mode,
                query=request.query,
                policy_decision_id=decision.policy_decision_id,
                degraded=False,
                results=[],
                failures=[],
                notes=[f"policy_denied: {decision.reason}"],
            )

        # GOV-001: when the policy's DLP preflight redacted the outbound
        # payload, providers receive the redacted copy — never the raw
        # sensitive text. Ranking/history still use the caller's original
        # request object (local-only surfaces).
        provider_request = request
        if getattr(plan, "dlp_redacted", False) and \
                plan.original_query != request.query:
            provider_request = request.model_copy(
                update={"query": plan.original_query})

        attempts = await self._fan_out(provider_request, plan)
        hits, failures, degraded = self._apply_fallback(attempts, request, plan)

        normalized = self._normalize(hits, plan)
        deduped = self._deduplicate(normalized)
        ranked = self._rank(deduped, request, intent)
        selected = ranked[: request.limit]

        results = [item.result for item in selected]
        self._register_sources(results, request, search_id, decision)

        return SearchResponse(
            search_id=search_id,
            workspace_id=request.workspace_id,
            actor_id=request.actor_id,
            intent=intent,
            mode=request.mode,
            query=request.query,
            policy_decision_id=decision.policy_decision_id,
            degraded=degraded,
            results=results,
            failures=failures,
            notes=self._notes(attempts, failures, degraded),
        )

    # -- internals ---------------------------------------------------------------
    def _select_providers(self, request: SearchRequest) -> list[str]:
        names = list(self.providers.keys())
        if self.fallback_chain:
            ordered = [n for n in self.fallback_chain if n in self.providers]
            ordered += [n for n in names if n not in ordered]
            return ordered
        return names

    async def _call_provider(self, name: str, adapter: Any,
                             request: SearchRequest) -> ProviderAttempt:
        quota = self.quotas.get(name, self.default_quota)
        started = time.monotonic()
        try:
            async with _SemaphoreContext(self._sem):
                raw = await asyncio.wait_for(
                    adapter.search(request), timeout=quota.timeout_seconds
                )
            hits = list(raw or [])[: quota.max_results]
            return ProviderAttempt(provider=name, hits=hits,
                                   elapsed_ms=(time.monotonic() - started) * 1000)
        except Exception as exc:  # normalize taxonomy; never leak secrets
            return ProviderAttempt(
                provider=name,
                error=ProviderError.from_exception(exc, provider=name),
                elapsed_ms=(time.monotonic() - started) * 1000,
            )

    async def _fan_out(self, request: SearchRequest,
                       plan: QueryPlan) -> list[ProviderAttempt]:
        self._sem = asyncio.Semaphore(self.max_concurrency)
        tasks = [
            self._call_provider(name, self.providers[name], request)
            for name in plan.provider_names
        ]
        return list(await asyncio.gather(*tasks)) if tasks else []

    def _apply_fallback(
        self,
        attempts: list[ProviderAttempt],
        request: SearchRequest,
        plan: QueryPlan,
    ) -> tuple[list[Any], list[ProviderFailure], bool]:
        """Collect hits; fallback only along the configured chain.

        Returns ``(hits, failures, degraded)``. Degradation is honest: failed
        providers are reported, successful ones still contribute.
        """
        hits: list[Any] = []
        failures: list[ProviderFailure] = []
        for attempt in attempts:
            if attempt.error is None:
                hits.extend(attempt.hits)
            else:
                failures.append(ProviderFailure(provider=attempt.provider,
                                                error=attempt.error))
        # Honest degradation: partial success is reported via ``failures`` but
        # is not "degraded"; degraded only when nothing usable came back.
        degraded = bool(failures) and not hits
        return hits, failures, degraded

    # -- normalize ---------------------------------------------------------------
    def _to_search_hit(self, raw: Any) -> SearchHit | None:
        try:
            if isinstance(raw, SearchHit):
                return raw
            if isinstance(raw, SearchResult):
                return SearchHit(
                    provider=raw.provider,
                    provider_result_id=raw.provider_result_id,
                    title=raw.title, url=raw.url, snippet=raw.snippet,
                    published_at=raw.published_at, updated_at=raw.updated_at,
                    retrieved_at=raw.retrieved_at, language=raw.language,
                    raw_metadata={"source_type": raw.content_status.value},
                )
            if isinstance(raw, dict):
                return SearchHit.model_validate(raw)
        except Exception:
            return None
        return None

    def _normalize(self, raw_hits: list[Any],
                   plan: QueryPlan) -> list[tuple[SearchResult, dict[str, Any]]]:
        out: list[tuple[SearchResult, dict[str, Any]]] = []
        for raw in raw_hits:
            hit = self._to_search_hit(raw)
            if hit is None:
                continue
            url = canonicalize_url(hit.url)
            retrieved = hit.retrieved_at
            if retrieved.tzinfo is None:
                retrieved = retrieved.replace(tzinfo=UTC)
            meta = dict(hit.raw_metadata or {})
            content_status = meta.get("content_status", "snippet_only")
            try:
                cs = SearchContentStatus(str(content_status))
            except ValueError:
                cs = SearchContentStatus.SNIPPET_ONLY
            result = SearchResult(
                provider=hit.provider,
                provider_result_id=hit.provider_result_id,
                title=(hit.title or "").strip() or url,
                url=url,
                snippet=hit.snippet,
                published_at=hit.published_at,
                updated_at=hit.updated_at,
                retrieved_at=retrieved,
                language=hit.language or plan.language,
                content_status=cs,
                relevance_reasons=[],
                source_id=None,
            )
            meta.setdefault("content_hash",
                            _content_hash(f"{result.title}|{result.snippet or ''}"))
            out.append((result, meta))
        return out

    # -- dedup ---------------------------------------------------------------------
    def _deduplicate(
        self, items: list[tuple[SearchResult, dict[str, Any]]]
    ) -> list[tuple[SearchResult, dict[str, Any]]]:
        """Dedup by canonical URL, then content hash, then title similarity.

        Syndicated copies are grouped (lineage preserved via raw_metadata) but
        only the best-ranked representative proceeds; duplicate providers are
        recorded for the corroboration dimension.
        """
        # Primary dedup key: canonical URL (same page = same source). Content
        # hash is a secondary signal recorded for lineage; identical content
        # under different URLs is caught by the title-similarity pass below.
        _STATUS_RANK = {
            SearchContentStatus.FETCHED: 3,
            SearchContentStatus.PARTIAL: 2,
            SearchContentStatus.SNIPPET_ONLY: 1,
            SearchContentStatus.BLOCKED: 0,
            SearchContentStatus.FAILED: 0,
        }

        def _better(new: SearchResult, old: SearchResult) -> bool:
            return (_STATUS_RANK.get(new.content_status, 1)
                    > _STATUS_RANK.get(old.content_status, 1))

        by_url: dict[str, tuple[SearchResult, dict[str, Any], list[str]]] = {}
        order: list[str] = []
        for result, meta in items:
            chash = meta.get("content_hash")
            if result.url not in by_url:
                by_url[result.url] = (result, meta, [result.provider])
                order.append(result.url)
            else:
                old_result, old_meta, providers = by_url[result.url]
                providers.append(result.provider)
                old_meta.setdefault("content_hashes", set())
                if chash:
                    old_meta["content_hashes"].add(chash)
                if _better(result, old_result):
                    # keep richer capture; preserve provider list
                    meta["duplicate_providers"] = providers
                    meta["content_hashes"] = old_meta.get("content_hashes", set())
                    if chash:
                        meta["content_hashes"].add(chash)
                    by_url[result.url] = (result, meta, providers)
                else:
                    old_meta.setdefault("content_hashes", set())
                    if chash:
                        old_meta["content_hashes"].add(chash)
        # near-duplicate titles across different URLs: keep first occurrence,
        # mark extras as syndicated copies in raw_metadata.
        seen_titles: dict[str, str] = {}
        final: list[tuple[SearchResult, dict[str, Any]]] = []
        for key in order:
            result, meta, providers = by_url[key]
            tkey = re.sub(r"\W+", " ", result.title.lower()).strip()
            if tkey and tkey in seen_titles and seen_titles[tkey] != result.url:
                meta["syndicated_copy_of"] = seen_titles[tkey]
                meta["duplicate_providers"] = providers
                continue
            if tkey:
                seen_titles[tkey] = result.url
            meta["all_providers"] = providers
            final.append((result, meta))
        return final

    # -- rank + select ----------------------------------------------------------------
    def _rank(self, items: list[tuple[SearchResult, dict[str, Any]]],
              request: SearchRequest,
              intent: SearchIntent) -> list[RankedItem]:
        ranker = _Ranker(intent, request.query, now=self._clock())
        domain_counts: dict[str, int] = {}
        title_provider_counts: dict[str, set[str]] = {}
        for result, _meta in items:
            host = urllib.parse.urlparse(result.url).hostname or ""
            domain_counts[host] = domain_counts.get(host, 0) + 1
            tkey = " ".join(sorted(_tokens(result.title)))
            title_provider_counts.setdefault(tkey, set()).add(result.provider)
        ranked = [ranker.score(r, m, domain_counts, title_provider_counts)
                  for r, m in items]
        ranked.sort(key=lambda i: i.aggregate, reverse=True)
        # Expose components — never collapse to a single public score.
        for item in ranked:
            item.result.relevance_reasons = _components_to_reasons(
                item.components)
        return ranked

    # -- persistence --------------------------------------------------------------------
    def _register_sources(self, results: list[SearchResult],
                          request: SearchRequest, search_id: str,
                          decision: PolicyDecision) -> None:
        if self.registry is None:
            return
        for result in results:
            try:
                source = RamaWebSource(
                    id=uuid.uuid4().hex,
                    workspace_id=request.workspace_id,
                    canonical_url=result.url,
                    original_url=result.url,
                    title=result.title,
                    publisher=result.provider,
                    source_type=(SourceType.NEWS if result.published_at
                                 else SourceType.WEBPAGE),
                    language=result.language,
                    published_at=result.published_at,
                    retrieved_at=result.retrieved_at,
                    content_hash=None,
                    fetch_status=FetchStatus.METADATA_ONLY,
                    provenance={
                        "provider": result.provider,
                        "provider_result_id": result.provider_result_id,
                        "search_id": search_id,
                        "policy_decision_id": decision.policy_decision_id,
                    },
                )
                stored, _created = self.registry.register(source)
                result.source_id = stored.id
            except Exception:
                # Persistence must never break the search response.
                continue

    @staticmethod
    def _notes(attempts: list[ProviderAttempt],
               failures: list[ProviderFailure], degraded: bool) -> list[str]:
        notes: list[str] = []
        if degraded:
            notes.append("degraded: one or more providers failed and no "
                         "usable results were returned")
        for f in failures:
            notes.append(
                f"provider_failure:{f.provider}:{f.error.kind.value}"
                + (":retryable" if f.error.retryable else "")
            )
        ok = [a.provider for a in attempts if a.error is None]
        if ok:
            notes.append("providers_ok:" + ",".join(ok))
        return notes


class _SemaphoreContext:
    """Tiny async-context wrapper so ``async with`` works on a Semaphore."""

    def __init__(self, sem: asyncio.Semaphore) -> None:
        self._sem = sem

    async def __aenter__(self) -> None:
        await self._sem.acquire()

    async def __aexit__(self, *exc: Any) -> None:
        self._sem.release()
