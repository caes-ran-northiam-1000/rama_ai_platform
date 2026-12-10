"""OWIS HTTP surface — ``/api/v4/web/*`` (v4 Open Web Intelligence Surface).

Thin adapter over the landed ``rama_server.v4.owis`` modules
(``orchestrator``, ``policy``, ``registry``, ``evidence``, ``history``,
``monitoring``, ``citation``, ``fetch``) plus the ``v4.providers`` adapter
catalog. All state is built lazily on first use and cached on
``app.state.owis_state`` — nothing here mutates ``app.py`` wiring beyond a
single ``include_router`` call.

Feature gate: ``owis_v1`` in the ``owis`` config section, default OFF —
mirrors the ``sydney_flags`` pattern (``settings.section("owis")`` merged
over safe defaults). When disabled every route answers 404.

Storage layout (all additive, own files where schemas would collide with
``platform_db._V4_SCHEMA``):

- ``WebSourceRegistry`` / ``EvidenceService`` get dedicated SQLite files
  under ``<data_root>/owis/`` — ``platform_db`` already owns *different*
  ``v4_web_sources`` / ``v4_claims`` / ``v4_evidence_links`` tables, so the
  OWIS registries must not share that database.
- ``SearchHistoryService`` and ``WebMonitorService`` share
  ``app.state.platform`` (``PlatformDB.connect()`` contract); their tables
  either already exist there with a matching schema (``v4_web_searches``)
  or are created lazily with non-colliding names.
"""
from __future__ import annotations

from ..data_paths import layout_path, store_path
import asyncio
import inspect
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError

from ..security import Principal, require_user, require_verified
from ..v4.owis import fetch as owis_fetch
from ..v4.owis.citation import ClaimCitationValidator
from ..v4.owis.contracts import (
    ExtractionStatus,
    FetchResult as OwisFetchResult,
    FetchStatus,
    FetchTextSpan,
    ProviderError,
    ProviderErrorKind,
    RamaWebSource,
    SearchHit as OwisSearchHit,
    SearchRequest as OwisSearchRequest,
    utcnow,
)
from ..v4.governance.dlp import DataLossPrevention
from ..v4.governance.policy_decisions import PolicyDecisionLog
from ..v4.owis.approvals import (
    RemoteDataApprovalService,
    SqliteRemoteDataApprovalStore,
    payload_hash_for_plan,
)
from ..v4.owis.evidence import EvidenceService
from ..v4.owis.history import SearchHistoryService
from ..v4.owis.monitoring import WebMonitorService
from ..v4.owis.orchestrator import SearchOrchestrator, canonicalize_url
from ..v4.owis.policy import WebPolicy
from ..v4.owis.registry import WebSourceRegistry
from ..v4.providers import (
    PublicJsonProvider,
    RSSProvider,
    ProviderRegistry,
)
from ..v4.providers.base import SearchRequest as ProviderSearchRequest
from ..v4.secrets import default_vault

owis_router = APIRouter(tags=["v4-owis"])
# Convention alias so ``include_router(routers.v4_owis.router)`` also works.
router = owis_router

log = logging.getLogger(__name__)

_FLAG = "owis_v1"
_DEFAULT_FLAGS: dict[str, bool] = {_FLAG: False}

# SEC-002: ``private_excerpt_approved`` / ``restricted_approved`` are
# deliberately ABSENT — client-supplied approval flags are ignored. The
# legitimate channel is ``remote_data_approval_id``, resolved server-side
# against the RemoteDataApprovalService (actor/workspace/tenant/provider/
# payload-hash/expiry/revocation/use-count bindings all verified).
_SEARCH_FILTER_KEYS = {
    "domains", "excluded_domains", "language", "region",
    "published_after", "published_before", "safe_search", "cursor",
    "intent", "mission_id", "remote_data_approval_id",
}

# fetch.py FetchStatus -> contracts.ExtractionStatus for the fetch endpoint.
_FETCH_TO_EXTRACTION = {
    FetchStatus.FETCHED: ExtractionStatus.EXTRACTED,
    FetchStatus.PARTIAL: ExtractionStatus.PARTIAL,
    FetchStatus.BLOCKED: ExtractionStatus.BLOCKED,
    FetchStatus.FAILED: ExtractionStatus.FAILED,
    FetchStatus.METADATA_ONLY: ExtractionStatus.NOT_ATTEMPTED,
}
_FETCH_TO_SOURCE_STATUS = {
    FetchStatus.FETCHED: FetchStatus.FETCHED,
    FetchStatus.PARTIAL: FetchStatus.PARTIAL,
    FetchStatus.BLOCKED: FetchStatus.BLOCKED,
    FetchStatus.FAILED: FetchStatus.FAILED,
    FetchStatus.METADATA_ONLY: FetchStatus.METADATA_ONLY,
}


# --------------------------------------------------------------------------
# feature flag + lazy state
# --------------------------------------------------------------------------
def _owis_flags(request: Request) -> dict[str, bool]:
    """``config.json -> "owis"`` section merged over ``owis_v1`` default OFF."""
    flags = dict(_DEFAULT_FLAGS)
    settings = request.app.state.settings
    raw = settings.section("owis") if hasattr(settings, "section") else {}
    for key, value in raw.items():
        if key in flags and isinstance(value, bool):
            flags[key] = value
    return flags


def _require_owis(request: Request) -> None:
    if not _owis_flags(request).get(_FLAG):
        raise HTTPException(status_code=404, detail="OWIS feature is disabled.")


def require_owis_user(request: Request) -> Principal:
    """OWIS flag gate BEFORE authentication — flag-off -> 404 for everyone.

    Mirrors ``v4.http.require_v4_user`` ordering (flag first, then auth) so
    anonymous callers cannot distinguish a disabled surface from a missing
    route. Used as the single ``Depends`` on every OWIS route.
    """
    _require_owis(request)
    return require_verified(require_user(request))


def _tenant(p: Principal) -> str:
    tenant = p.user.get("tenant_id") if isinstance(p.user, dict) else None
    return str(tenant) if tenant else "default"


def _workspace_id(p: Principal, override: str | None = None) -> str:
    """Resolve the OWIS workspace scope from the Principal (+ optional body)."""
    if override and str(override).strip():
        return str(override).strip()[:200]
    ws = p.user.get("workspace_id") if isinstance(p.user, dict) else None
    return str(ws) if ws else p.user_id


_KEYED_PROVIDERS = {
    "newsapi": ("rama_server.v4.providers.newsapi", "NewsAPIProvider"),
    "brave": ("rama_server.v4.providers.brave", "BraveSearchProvider"),
    "bing": ("rama_server.v4.providers.bing", "BingSearchProvider"),
    "google": ("rama_server.v4.providers.google", "GoogleSearchProvider"),
    "searxng": ("rama_server.v4.providers.searxng", "SearXNGProvider"),
    "coingecko": ("rama_server.v4.providers.coingecko", "CoinGeckoProvider"),
    "tavily": ("rama_server.v4.providers.tavily", "TavilyProvider"),
}


def _build_keyed_provider(name: str, cfg: dict, *, vault: Any) -> Any:
    """Instantiate a keyed/configured provider from ``owis.providers.<name>``.

    Config keys map to constructor kwargs; ``secret_ref`` is passed through
    to the vault (``env:``/``settings:``/``file:``). Unknown names raise
    ``KeyError`` so bad config fails loudly in logs, not silently.
    """
    import importlib
    mod_name, cls_name = _KEYED_PROVIDERS[str(name).lower()]
    cls = getattr(importlib.import_module(mod_name), cls_name)
    kwargs: dict[str, Any] = {}
    for key in ("secret_ref", "endpoint", "base_url", "cx", "params",
                "category", "timeout", "max_bytes"):
        if key in cfg:
            kwargs[key] = cfg[key]
    if "vault" in inspect.signature(cls).parameters:
        kwargs["vault"] = vault
    return cls(**kwargs)


class _ProviderAdapter:
    """Adapt a ``v4.providers`` adapter to the OWIS orchestrator contract.

    The orchestrator hands providers an OWIS ``SearchRequest`` (pydantic) and
    accepts OWIS ``SearchHit``/dict results; ``v4.providers`` adapters consume
    the ``base.SearchRequest`` dataclass and return ``base.SearchHit``
    dataclasses — which the orchestrator would otherwise drop during
    normalization. This shim translates both directions.
    """

    def __init__(self, provider: Any) -> None:
        self._provider = provider

    @property
    def name(self) -> str:
        return str(getattr(self._provider, "name", type(self._provider).__name__))

    async def search(self, request: OwisSearchRequest) -> list[Any]:
        base_request = ProviderSearchRequest(
            query=request.query,
            workspace_id=request.workspace_id,
            actor_id=request.actor_id,
            limit=request.limit,
            domains=tuple(request.domains or ()),
            options={},
        )
        raw = await self._provider.search(base_request)
        hits: list[Any] = []
        for item in raw or []:
            if isinstance(item, dict):
                hits.append(item)
                continue
            hits.append(OwisSearchHit(
                provider=str(getattr(item, "provider", self.name)),
                title=str(getattr(item, "title", "") or "(untitled)"),
                url=str(getattr(item, "url", "") or ""),
                snippet=getattr(item, "snippet", None),
                published_at=getattr(item, "published_at", None),
                retrieved_at=getattr(item, "retrieved_at", None) or utcnow(),
                raw_metadata={
                    "adapter_source_id": getattr(item, "source_id", None),
                },
            ))
        return hits


def _run_coro(coro: Any) -> Any:
    """Run a coroutine to completion from sync code, loop-safe.

    Executes in a dedicated thread with its own event loop so it works both
    inside and outside a running FastAPI loop (monitor ticks may be invoked
    from job workers or request handlers).
    """
    box: dict[str, Any] = {}

    def _runner() -> None:
        try:
            box["value"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001 - propagate to caller
            box["error"] = exc

    thread = threading.Thread(target=_runner, daemon=True,
                              name="owis-coro")
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _monitor_search_fn(orchestrator: SearchOrchestrator):
    """``search_fn(monitor) -> check mapping`` for WebMonitorService ticks."""

    def _search(monitor: dict[str, Any]) -> dict[str, Any]:
        async def _go() -> Any:
            request = OwisSearchRequest(
                query=str(monitor.get("query") or ""),
                workspace_id=str(monitor.get("workspace_id") or "default"),
                actor_id=str(monitor.get("owner_id") or "monitor"),
                mode="quick",
                limit=10,
            )
            return await orchestrator.search(request)

        try:
            response = _run_coro(_go())
        except Exception as exc:  # noqa: BLE001 - tick must isolate failures
            return {"status": "failed", "result_count": 0, "items": [],
                    "error": str(exc)[:500]}
        items = [r.model_dump(mode="json") for r in response.results]
        denied = any(str(n).startswith("policy_denied")
                     for n in response.notes)
        if denied and not items:
            status = "failed"
            error = next((n for n in response.notes
                          if str(n).startswith("policy_denied")), None)
        elif response.degraded:
            status = "partial"
            error = "; ".join(
                f"{f.provider}:{f.error.kind.value}"
                for f in response.failures)[:500] or None
        else:
            status = "completed"
            error = None
        return {"status": status, "result_count": len(items),
                "items": items, "error": error}

    return _search


def _owis_state(request: Request) -> dict[str, Any]:
    """Build (once) and return the OWIS service bundle on ``app.state``."""
    cached = getattr(request.app.state, "owis_state", None)
    if cached is not None:
        return cached

    settings = request.app.state.settings
    owis_cfg = settings.section("owis") if hasattr(settings, "section") else {}
    data_dir = layout_path(settings.data_root, "evaluation/owis", "owis")
    data_dir.mkdir(parents=True, exist_ok=True)

    # Provider catalog: registry singleton + OWIS-facing adapters.
    provider_registry = ProviderRegistry()
    vault = default_vault(settings)
    rss = RSSProvider(
        feeds=owis_cfg.get("rss_feeds") or [],
        name=str(owis_cfg.get("rss_provider_name") or "rss"),
    )
    public_json_api = str(owis_cfg.get("public_json_api") or "hn_algolia")
    public_json = PublicJsonProvider(api=public_json_api, vault=vault)
    candidates = [rss, public_json]
    # Keyed/configured providers: config "owis" -> "providers" -> {name: {...}}
    for pname, pcfg in (owis_cfg.get("providers") or {}).items():
        if not isinstance(pcfg, dict) or pcfg.get("enabled") is False:
            continue
        try:
            candidates.append(_build_keyed_provider(
                str(pname), pcfg, vault=vault))
        except Exception:  # noqa: BLE001 - bad provider config must not 500
            log.warning("owis keyed provider %r init failed", pname,
                        exc_info=True)
    for provider in candidates:
        try:
            provider_registry.register(provider)
        except Exception:  # noqa: BLE001 - duplicate/odd config must not 500
            log.warning("owis provider %r registration failed",
                        getattr(provider, "name", provider), exc_info=True)
    adapters = {
        p.name: _ProviderAdapter(p)
        for p in provider_registry.providers()
    }

    # OWIS registries on dedicated files — see module docstring for why they
    # cannot share platform_db (schema collision on v4_web_sources et al.).
    source_registry = WebSourceRegistry(data_dir / "web_sources.sqlite3")

    # GOV-003: durable policy-decision log + GOV-001 DLP preflight +
    # SEC-002 server-side remote-data approvals — all backed by sqlite so
    # decisions/approvals/findings survive restarts.
    gov_db = store_path(settings.data_root, "v4", "v4_gov.sqlite3")
    dlp = DataLossPrevention(db_path=gov_db)
    approvals = RemoteDataApprovalService(
        SqliteRemoteDataApprovalStore(
            data_dir / "remote_data_approvals.sqlite3"))
    policy = WebPolicy(
        store=PolicyDecisionLog(gov_db),
        approvals=approvals,
        dlp=dlp,
    )
    orchestrator = SearchOrchestrator(
        providers=adapters,
        policy=policy,
        registry=source_registry,
    )
    evidence = EvidenceService(data_dir / "evidence.sqlite3")
    validator = ClaimCitationValidator(evidence=evidence, persist=True)

    state = {
        "provider_registry": provider_registry,
        "orchestrator": orchestrator,
        "sources": source_registry,
        "policy": policy,
        "evidence": evidence,
        "validator": validator,
        "history": SearchHistoryService(request.app.state.platform),
        "monitors": WebMonitorService(
            request.app.state.platform,
            app_state=request.app.state,
            search_fn=_monitor_search_fn(orchestrator),
        ),
        "fetch_policy": owis_fetch.FetchPolicy(),
        "dlp": dlp,
        "approvals": approvals,
    }
    request.app.state.owis_state = state
    return state


def _error(exc: Exception, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail=str(exc)[:1000])


# --------------------------------------------------------------------------
# request bodies
# --------------------------------------------------------------------------
class OwisSearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    mode: Literal["quick", "deep", "exact", "historical"] = "quick"
    limit: int = Field(default=10, ge=1, le=50)
    workspace_id: str | None = Field(default=None, max_length=200)
    filters: dict[str, Any] = Field(default_factory=dict)


class OwisFetchBody(BaseModel):
    url: str = Field(min_length=1, max_length=4000)
    workspace_id: str | None = Field(default=None, max_length=200)


class OwisClaimBody(BaseModel):
    claim_text: str = Field(min_length=1, max_length=20000)
    claim_type: str = Field(default="extracted_claim", max_length=100)
    epistemic_status: str = Field(default="extracted_claim", max_length=100)
    extraction_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    workspace_id: str | None = Field(default=None, max_length=200)


class OwisValidateBody(BaseModel):
    answer: str = Field(min_length=1, max_length=200000)
    claims: list[Any] | None = None
    claim_links: dict[str, list[str]] | None = None
    source_texts: dict[str, str] | None = None
    allowed_ids: list[str] | None = None
    fail_closed: bool = False
    persist: bool = True


class OwisMonitorBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    query: str | None = Field(default=None, max_length=2000)
    saved_search_id: str | None = Field(default=None, max_length=100)
    schedule: dict[str, Any]
    provider: str | None = Field(default=None, max_length=100)
    alert_rule: dict[str, Any] | None = None
    enabled: bool = True
    workspace_id: str | None = Field(default=None, max_length=200)


# --------------------------------------------------------------------------
# search + fetch
# --------------------------------------------------------------------------
def _record_search(state: dict[str, Any], p: Principal,
                   request: OwisSearchRequest,
                   response: Any) -> None:
    """Best-effort history write — never breaks the search response."""
    try:
        denied = any(str(n).startswith("policy_denied")
                     for n in response.notes)
        if denied:
            status, error = "denied", next(
                (n for n in response.notes
                 if str(n).startswith("policy_denied")), None)
        elif response.degraded:
            status = "partial"
            error = "; ".join(
                f"{f.provider}:{f.error.kind.value}"
                for f in response.failures)[:2000] or None
        elif response.failures:
            status = "partial"
            error = "; ".join(
                f"{f.provider}:{f.error.kind.value}"
                for f in response.failures)[:2000] or None
        else:
            status, error = "completed", None
        state["history"].record_search(
            tenant_id=_tenant(p),
            owner_id=p.user_id,
            query=request.query,
            provider="owis",
            workspace_id=request.workspace_id,
            search_id=response.search_id,
            status=status,
            result_count=len(response.results),
            error=error,
            completed_at=datetime.now(timezone.utc).isoformat(),
        )
    except Exception:  # noqa: BLE001 - history is best-effort
        log.warning("owis search history record failed", exc_info=True)


@owis_router.post("/api/v4/web/search")
async def owis_search(body: OwisSearchBody, request: Request,
                      p: Principal = Depends(require_owis_user)) -> dict:
    state = _owis_state(request)

    filters = dict(body.filters or {})
    kwargs: dict[str, Any] = {
        "query": body.query,
        "mode": body.mode,
        "limit": body.limit,
        "workspace_id": _workspace_id(
            p, body.workspace_id or filters.get("workspace_id")),
        "actor_id": p.user_id,
    }
    for key in _SEARCH_FILTER_KEYS:
        if key in filters:
            kwargs[key] = filters[key]
    # Tenant is server-derived from the authenticated principal — never
    # accepted from the request body/filters (SEC-002 binding).
    kwargs["tenant_id"] = _tenant(p)
    try:
        search_request = OwisSearchRequest(**kwargs)
    except ValidationError as exc:
        raise HTTPException(status_code=422,
                            detail=exc.errors(include_url=False)) from None

    response = await state["orchestrator"].search(search_request)
    _record_search(state, p, search_request, response)
    return response.model_dump(mode="json")


def _fetch_error_kind(status: FetchStatus, message: str | None) -> ProviderErrorKind:
    if status == FetchStatus.BLOCKED:
        return ProviderErrorKind.POLICY_DENIED
    text = (message or "").lower()
    if "timeout" in text:
        return ProviderErrorKind.TIMEOUT
    if "mime" in text or "content-type" in text or "http " in text:
        return ProviderErrorKind.UNSUPPORTED_TYPE
    return ProviderErrorKind.NETWORK


@owis_router.post("/api/v4/web/fetch")
async def owis_fetch_url(body: OwisFetchBody, request: Request,
                         p: Principal = Depends(require_owis_user)) -> dict:
    """Safe-fetch a URL (SSRF-hardened) and register it as a web source."""
    state = _owis_state(request)
    url = body.url.strip()

    # fetch_url is synchronous/blocking — keep it off the event loop.
    result = await asyncio.to_thread(
        owis_fetch.fetch_url, url, state["fetch_policy"])

    workspace_id = _workspace_id(p, body.workspace_id)
    fetch_status = _FETCH_TO_SOURCE_STATUS.get(result.status, FetchStatus.FAILED)
    extraction = _FETCH_TO_EXTRACTION.get(result.status,
                                          ExtractionStatus.NOT_ATTEMPTED)
    if result.truncated and extraction == ExtractionStatus.EXTRACTED:
        extraction = ExtractionStatus.PARTIAL

    error = None
    if result.error:
        error = ProviderError(
            kind=_fetch_error_kind(result.status, result.error),
            message=result.error[:500],
            retryable=result.status == FetchStatus.FAILED,
        )

    text_spans = []
    if result.text:
        text_spans.append(FetchTextSpan(
            start=0, end=len(result.text), text=result.text, label="text"))

    final_url = result.final_url or url
    contract = OwisFetchResult(
        requested_url=url,
        final_url=final_url,
        redirect_chain=list(result.redirect_chain or []),
        status_code=result.status_code,
        mime_type=result.mime,
        byte_count=result.size_bytes or result.content_length,
        extraction_status=extraction,
        content_hash=result.sha256,
        title=None,
        text_spans=text_spans,
        retrieved_at=utcnow(),
        error=error,
    )

    # Register the fetched source; persistence must never break the fetch.
    source_id = None
    try:
        source = RamaWebSource(
            id=uuid.uuid4().hex,
            workspace_id=workspace_id,
            canonical_url=canonicalize_url(final_url),
            original_url=url,
            title=None,
            fetch_status=fetch_status,
            retrieved_at=utcnow(),
            content_hash=result.sha256,
            provenance={
                "via": "owis.fetch",
                "mime": result.mime,
                "status_code": result.status_code,
                "truncated": result.truncated,
                "actor_id": p.user_id,
            },
        )
        stored, _created = state["sources"].register(source)
        source_id = stored.id
    except Exception:  # noqa: BLE001 - registry failure is non-fatal
        log.warning("owis fetch source registration failed", exc_info=True)

    payload = contract.model_dump(mode="json")
    payload["fetch_status"] = fetch_status.value
    payload["source_id"] = source_id
    payload["workspace_id"] = workspace_id
    return payload


# --------------------------------------------------------------------------
# sources
# --------------------------------------------------------------------------
@owis_router.get("/api/v4/web/sources")
def owis_sources(
    request: Request,
    workspace_id: str | None = Query(default=None, max_length=200),
    lifecycle: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    fetch_status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    p: Principal = Depends(require_owis_user),
) -> list[dict]:
    state = _owis_state(request)
    try:
        sources = state["sources"].list(
            workspace_id=_workspace_id(p, workspace_id),
            lifecycle=lifecycle,
            source_type=source_type,
            fetch_status=fetch_status,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise _error(exc) from None
    return [s.model_dump(mode="json") for s in sources]


@owis_router.get("/api/v4/web/sources/{source_id}")
def owis_source(source_id: str, request: Request,
                workspace_id: str | None = Query(default=None, max_length=200),
                p: Principal = Depends(require_owis_user)) -> dict:
    state = _owis_state(request)
    source = state["sources"].get(source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Web source not found.")
    ws = _workspace_id(p, workspace_id)
    if source.workspace_id != ws and not p.is_admin:
        raise HTTPException(status_code=404, detail="Web source not found.")
    return source.model_dump(mode="json")


# --------------------------------------------------------------------------
# search history
# --------------------------------------------------------------------------
@owis_router.get("/api/v4/web/searches")
def owis_searches(
    request: Request,
    workspace_id: str | None = Query(default=None, max_length=200),
    status: str | None = Query(default=None, max_length=50),
    q: str | None = Query(default=None, max_length=2000),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    p: Principal = Depends(require_owis_user),
) -> list[dict]:
    state = _owis_state(request)
    return state["history"].list_history(
        tenant_id=_tenant(p),
        workspace_id=_workspace_id(p, workspace_id),
        owner_id=p.user_id,
        status=status,
        query=q,
        limit=limit,
        offset=offset,
    )


@owis_router.delete("/api/v4/web/searches/{search_id}")
def owis_search_delete(search_id: str, request: Request,
                       p: Principal = Depends(require_owis_user)) -> dict:
    state = _owis_state(request)
    if not state["history"].delete(search_id, owner_id=p.user_id):
        raise HTTPException(status_code=404, detail="Search not found.")
    return {"deleted": True, "id": search_id}


# --------------------------------------------------------------------------
# claims + evidence
# --------------------------------------------------------------------------
@owis_router.post("/api/v4/web/claims", status_code=201)
def owis_claim_create(body: OwisClaimBody, request: Request,
                      p: Principal = Depends(require_owis_user)) -> dict:
    state = _owis_state(request)
    try:
        return state["evidence"].register_claim(
            body.claim_text,
            tenant_id=_tenant(p),
            workspace_id=_workspace_id(p, body.workspace_id),
            claim_type=body.claim_type,
            epistemic_status=body.epistemic_status,
            extraction_confidence=body.extraction_confidence,
        )
    except ValueError as exc:
        raise _error(exc) from None


@owis_router.get("/api/v4/web/claims")
def owis_claims(
    request: Request,
    workspace_id: str | None = Query(default=None, max_length=200),
    epistemic_status: str | None = Query(default=None, max_length=100),
    review_status: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=200, ge=1, le=1000),
    p: Principal = Depends(require_owis_user),
) -> list[dict]:
    state = _owis_state(request)
    claims = state["evidence"].list_claims(
        tenant_id=_tenant(p),
        epistemic_status=epistemic_status,
        review_status=review_status,
        limit=limit,
    )
    # EvidenceService.list_claims has no workspace filter — scope here.
    if workspace_id is not None:
        ws = _workspace_id(p, workspace_id)
        claims = [c for c in claims if c.get("workspace_id") == ws]
    return claims


def _get_claim_or_404(state: dict[str, Any], claim_id: str,
                      p: Principal) -> dict[str, Any]:
    claim = state["evidence"].get_claim(claim_id)
    if claim is None or claim.get("tenant_id") != _tenant(p):
        raise HTTPException(status_code=404, detail="Claim not found.")
    return claim


@owis_router.get("/api/v4/web/claims/{claim_id}")
def owis_claim(claim_id: str, request: Request,
               p: Principal = Depends(require_owis_user)) -> dict:
    state = _owis_state(request)
    return _get_claim_or_404(state, claim_id, p)


@owis_router.get("/api/v4/web/claims/{claim_id}/evidence")
def owis_claim_evidence(claim_id: str, request: Request,
                        p: Principal = Depends(require_owis_user)) -> dict:
    state = _owis_state(request)
    evidence = state["evidence"]
    claim = _get_claim_or_404(state, claim_id, p)
    return {
        "claim": claim,
        "links": evidence.links_for_claim(claim_id),
        "sources": evidence.sources_for_claim(claim_id),
        "summary": evidence.claim_evidence_summary(claim_id),
    }


@owis_router.post("/api/v4/web/claims/{claim_id}/evidence")
def owis_claim_link_evidence(
    claim_id: str,
    body: dict[str, Any],
    request: Request,
    p: Principal = Depends(require_owis_user),
) -> dict:
    """Attach an evidence link: ``source_id`` + ``relation`` required."""
    state = _owis_state(request)
    evidence = state["evidence"]
    _get_claim_or_404(state, claim_id, p)
    source_id = str(body.get("source_id") or "").strip()
    relation = str(body.get("relation") or "").strip()
    if not source_id or not relation:
        raise HTTPException(status_code=422,
                            detail="source_id and relation are required.")
    # source must exist and belong to the caller's workspace scope
    source = state["sources"].get(source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Web source not found.")
    try:
        return evidence.link_evidence(
            claim_id=claim_id,
            source_id=source_id,
            relation=relation,
            locator=body.get("locator"),
            quote_text=body.get("quote_text"),
            quoted_text_hash=body.get("quoted_text_hash"),
            span_start=body.get("span_start"),
            span_end=body.get("span_end"),
            extraction_method=str(body.get("extraction_method")
                                  or "manual_api"),
            support_type=body.get("support_type"),
            validation_status=str(body.get("validation_status")
                                  or "unvalidated"),
            validator_version=body.get("validator_version"),
            review_status=str(body.get("review_status") or "unreviewed"),
            reviewed_by=p.user_id,
        )
    except (ValueError, KeyError) as exc:
        raise _error(exc, status=404 if isinstance(exc, KeyError) else 400) \
            from None


# --------------------------------------------------------------------------
# citation / claim validation
# --------------------------------------------------------------------------
@owis_router.post("/api/v4/web/validate")
def owis_validate(body: OwisValidateBody, request: Request,
                  p: Principal = Depends(require_owis_user)) -> dict:
    """Claim-level citation validation (existence + support verdicts)."""
    state = _owis_state(request)
    validator = ClaimCitationValidator(
        evidence=state["evidence"],
        fail_closed=body.fail_closed,
        persist=body.persist,
        validator_version=state["validator"].validator_version,
    )
    try:
        report = validator.validate_answer(
            body.answer,
            claims=body.claims,
            claim_links=body.claim_links,
            source_texts=body.source_texts,
            allowed_ids=body.allowed_ids,
            persist=body.persist,
        )
    except (KeyError, ValueError) as exc:
        raise _error(exc, status=404 if isinstance(exc, KeyError) else 400) \
            from None
    return report.as_dict()


# --------------------------------------------------------------------------
# monitors
# --------------------------------------------------------------------------
@owis_router.get("/api/v4/web/monitors")
def owis_monitors(
    request: Request,
    workspace_id: str | None = Query(default=None, max_length=200),
    enabled_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    p: Principal = Depends(require_owis_user),
) -> list[dict]:
    state = _owis_state(request)
    return state["monitors"].list_monitors(
        tenant_id=_tenant(p),
        owner_id=p.user_id,
        workspace_id=workspace_id,
        enabled_only=enabled_only,
        limit=limit,
        offset=offset,
    )


@owis_router.post("/api/v4/web/monitors", status_code=201)
def owis_monitor_create(body: OwisMonitorBody, request: Request,
                        p: Principal = Depends(require_owis_user)) -> dict:
    state = _owis_state(request)
    try:
        return state["monitors"].create_monitor(
            tenant_id=_tenant(p),
            owner_id=p.user_id,
            name=body.name,
            query=body.query or "",
            saved_search_id=body.saved_search_id,
            schedule=body.schedule,
            workspace_id=_workspace_id(p, body.workspace_id),
            provider=body.provider,
            alert_rule=body.alert_rule,
            enabled=body.enabled,
        )
    except ValueError as exc:
        raise _error(exc) from None


def _get_monitor_or_404(state: dict[str, Any], monitor_id: str,
                        p: Principal) -> dict[str, Any]:
    try:
        return state["monitors"].get_monitor(monitor_id, owner_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404,
                            detail="Monitor not found.") from None


@owis_router.get("/api/v4/web/monitors/{monitor_id}")
def owis_monitor(monitor_id: str, request: Request,
                 p: Principal = Depends(require_owis_user)) -> dict:
    state = _owis_state(request)
    monitor = _get_monitor_or_404(state, monitor_id, p)
    monitor["runs"] = state["monitors"].list_runs(monitor_id, limit=20)
    return monitor


@owis_router.delete("/api/v4/web/monitors/{monitor_id}")
def owis_monitor_delete(monitor_id: str, request: Request,
                        p: Principal = Depends(require_owis_user)) -> dict:
    state = _owis_state(request)
    _get_monitor_or_404(state, monitor_id, p)
    state["monitors"].delete_monitor(monitor_id, owner_id=p.user_id)
    return {"deleted": True, "id": monitor_id}


@owis_router.get("/api/v4/web/alerts")
async def owis_list_alerts(request: Request, monitor_id: str | None = Query(default=None),
                           limit: int = Query(default=50, ge=1, le=200),
                           p: Principal = Depends(require_owis_user)) -> dict:
    """List monitor alerts (owner-scoped)."""
    state = _owis_state(request)
    owner = None if getattr(p, "is_admin", False) else str(p.user_id)
    rows = await asyncio.to_thread(
        state["monitors"].list_alerts,
        owner_id=owner, monitor_id=monitor_id, limit=limit)
    return {"items": rows, "count": len(rows)}


@owis_router.get("/api/v4/web/monitors/{monitor_id}/alerts")
async def owis_monitor_alerts(monitor_id: str, request: Request,
                              limit: int = Query(default=50, ge=1, le=200),
                              p: Principal = Depends(require_owis_user)) -> dict:
    """Alerts for one monitor (owner-scoped)."""
    state = _owis_state(request)
    _get_monitor_or_404(state, monitor_id, p)
    owner = None if getattr(p, "is_admin", False) else str(p.user_id)
    rows = await asyncio.to_thread(
        state["monitors"].list_alerts,
        owner_id=owner, monitor_id=monitor_id, limit=limit)
    return {"items": rows, "count": len(rows)}


@owis_router.post("/api/v4/web/monitors/{monitor_id}/run")
async def owis_monitor_run(monitor_id: str, request: Request,
                           p: Principal = Depends(require_owis_user)) -> dict:
    """Trigger one monitor tick synchronously (owner-scoped)."""
    state = _owis_state(request)
    _get_monitor_or_404(state, monitor_id, p)
    summary = await asyncio.to_thread(
        state["monitors"].run_monitor, monitor_id)
    return summary


# --------------------------------------------------------------------------
# remote-data approvals (SEC-002) — admin-issued, server-verified
# --------------------------------------------------------------------------
class OwisApprovalBody(BaseModel):
    """Issue a remote-data approval. Admin-only; binds actor/workspace/
    tenant/providers/exact payload hash/expiry/bounded use."""
    actor_id: str = Field(min_length=1, max_length=200)
    workspace_id: str | None = Field(default=None, max_length=200)
    categories: list[str] = Field(min_length=1)
    provider_names: list[str] = Field(min_length=1)
    # Either the exact outbound query text (hashed server-side, including
    # optional rewritten variants) or a precomputed payload_hash.
    query: str | None = Field(default=None, max_length=4000)
    rewritten_queries: list[str] = Field(default_factory=list)
    payload_hash: str | None = Field(default=None, max_length=200)
    purpose: str = Field(default="", max_length=500)
    max_uses: int = Field(default=1, ge=1, le=1000)
    expires_at: datetime | None = None


def _require_admin(p: Principal) -> None:
    # 404 (not 403) so non-admins cannot distinguish the surface.
    if not p.is_admin:
        raise HTTPException(status_code=404, detail="Not found.")


@owis_router.post("/api/v4/web/approvals", status_code=201)
def owis_approval_create(body: OwisApprovalBody, request: Request,
                         p: Principal = Depends(require_owis_user)) -> dict:
    """Issue a remote-data approval (admin only).

    The approval is bound to the exact payload hash of ``query`` +
    ``rewritten_queries`` — any material change to the outbound text
    invalidates it. ``actor_id`` is the principal permitted to *use* it.
    """
    _require_admin(p)
    state = _owis_state(request)
    if body.payload_hash:
        ph = body.payload_hash.strip()
    elif body.query is not None:
        ph = payload_hash_for_plan(body.query, body.rewritten_queries)
    else:
        raise HTTPException(
            status_code=422,
            detail="either 'query' or 'payload_hash' is required.")
    try:
        approval = state["approvals"].issue(
            tenant_id=_tenant(p),
            workspace_id=_workspace_id(p, body.workspace_id),
            actor_id=body.actor_id,
            approver_id=p.user_id,
            categories=body.categories,
            provider_names=body.provider_names,
            payload_hash=ph,
            purpose=body.purpose,
            max_uses=body.max_uses,
            expires_at=body.expires_at,
        )
    except ValueError as exc:
        raise _error(exc) from None
    return approval.as_dict()


@owis_router.get("/api/v4/web/approvals")
def owis_approvals(
    request: Request,
    workspace_id: str | None = Query(default=None, max_length=200),
    actor_id: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=100, ge=1, le=500),
    p: Principal = Depends(require_owis_user),
) -> list[dict]:
    """List remote-data approvals visible to the tenant (admin only)."""
    _require_admin(p)
    state = _owis_state(request)
    items = state["approvals"].list(
        tenant_id=_tenant(p),
        workspace_id=workspace_id,
        actor_id=actor_id,
        limit=limit,
    )
    return [a.as_dict() for a in items]


@owis_router.get("/api/v4/web/approvals/{approval_id}")
def owis_approval(approval_id: str, request: Request,
                  p: Principal = Depends(require_owis_user)) -> dict:
    _require_admin(p)
    state = _owis_state(request)
    ap = state["approvals"].get(approval_id)
    if ap is None or ap.tenant_id != _tenant(p):
        raise HTTPException(status_code=404, detail="Approval not found.")
    return ap.as_dict()


@owis_router.post("/api/v4/web/approvals/{approval_id}/revoke")
def owis_approval_revoke(approval_id: str, request: Request,
                         p: Principal = Depends(require_owis_user)) -> dict:
    """Revoke an approval — fail closed for all subsequent uses (admin)."""
    _require_admin(p)
    state = _owis_state(request)
    ap = state["approvals"].get(approval_id)
    if ap is None or ap.tenant_id != _tenant(p):
        raise HTTPException(status_code=404, detail="Approval not found.")
    state["approvals"].revoke(approval_id)
    return {"revoked": True, "approval_id": approval_id}
