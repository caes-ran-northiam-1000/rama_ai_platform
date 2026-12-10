"""OWIS (Open Web Intelligence Surface) contracts.

Pydantic models mirroring the JSON schemas under
``docs/v4/packages/openweb_owis/04_DATA_CONTRACTS/`` plus the provider-adapter
contract types from ``03_PROVIDER_ECOSYSTEM/PROVIDER_ADAPTER_CONTRACTS.md``.

Canonical enums are imported from ``rama_server.v4.contracts.enums`` when that
package exists; otherwise a local compat shim defines the same string values so
this module stays importable standalone.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

try:  # canonical v4 enums package (owned by another agent; may grow over time)
    from rama_server.v4.contracts import enums as _canon  # type: ignore
except Exception:  # pragma: no cover
    _canon = None  # type: ignore


class SourceType(str, Enum):
    WEBPAGE = "webpage"
    NEWS = "news"
    FEED = "feed"
    DATASET = "dataset"
    MARKET_DATA = "market_data"
    ARCHIVE = "archive"
    SCHOLARLY = "scholarly"
    GOVERNMENT = "government"
    OTHER = "other"


class FetchStatus(str, Enum):
    METADATA_ONLY = "metadata_only"
    FETCHED = "fetched"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    FAILED = "failed"


class SourceLifecycle(str, Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    PENDING_DELETION = "pending_deletion"
    DELETED = "deleted"


class SearchContentStatus(str, Enum):
    SNIPPET_ONLY = "snippet_only"
    FETCHED = "fetched"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    FAILED = "failed"


class ClaimSupportType(str, Enum):
    DIRECT = "direct"
    CONTEXTUAL = "contextual"
    CONTRADICTORY = "contradictory"
    BACKGROUND = "background"


class ClaimValidationStatus(str, Enum):
    UNVALIDATED = "unvalidated"
    SUPPORTS = "supports"
    PARTIALLY_SUPPORTS = "partially_supports"
    CONTRADICTS = "contradicts"
    UNSUPPORTED = "unsupported"


class SearchIntent(str, Enum):
    """Intent labels per 05_RESEARCH_PIPELINE/QUERY_PLANNING_AND_SEARCH_MODES."""

    CURRENT_FACT = "current_fact"
    LATEST_NEWS = "latest_news"
    HISTORICAL = "historical"
    GENERAL = "general"
    NAVIGATIONAL = "navigational"
    STRUCTURED = "structured"


class PolicyOutcome(str, Enum):
    ALLOW = "allow"
    DENY = "deny"


class DataCategory(str, Enum):
    PUBLIC = "public"
    PRIVATE_EXCERPT = "private_excerpt"
    RESTRICTED = "restricted"


class ProviderErrorKind(str, Enum):
    """Normalized provider failure taxonomy (adapter contract)."""

    AUTHENTICATION = "authentication"
    PERMISSION = "permission"
    QUOTA = "quota"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    NETWORK = "network"
    INVALID_REQUEST = "invalid_request"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    CONTENT_BLOCKED = "content_blocked"
    UNSUPPORTED_TYPE = "unsupported_type"
    PARSE_FAILURE = "parse_failure"
    POLICY_DENIED = "policy_denied"


class ExtractionStatus(str, Enum):
    NOT_ATTEMPTED = "not_attempted"
    EXTRACTED = "extracted"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    FAILED = "failed"
    UNSUPPORTED_TYPE = "unsupported_type"


# Compat shim: prefer canonical enums from ``rama_server.v4.contracts.enums``
# when that shared package provides them (names differ — canonical uses
# ``ContentStatus``/``SupportType``/``ValidationStatus``).
_ENUMS_FROM_CANONICAL = _canon is not None
if _canon is not None:
    SourceType = getattr(_canon, "SourceType", SourceType)
    FetchStatus = getattr(_canon, "FetchStatus", FetchStatus)
    SearchContentStatus = getattr(_canon, "ContentStatus", SearchContentStatus)
    ClaimSupportType = getattr(_canon, "SupportType", ClaimSupportType)
    ClaimValidationStatus = getattr(
        _canon, "ValidationStatus", ClaimValidationStatus
    )
    SourceLifecycle = getattr(_canon, "SourceLifecycle", SourceLifecycle)
    SearchIntent = getattr(_canon, "SearchIntent", SearchIntent)
    PolicyOutcome = getattr(_canon, "PolicyOutcome", PolicyOutcome)
    DataCategory = getattr(_canon, "DataCategory", DataCategory)
    ProviderErrorKind = getattr(
        _canon, "ProviderErrorKind", ProviderErrorKind
    )
    ExtractionStatus = getattr(_canon, "ExtractionStatus", ExtractionStatus)


__all__ = [
    "ClaimSupportType",
    "ClaimValidationStatus",
    "DataCategory",
    "DataPoint",
    "FetchResult",
    "FetchStatus",
    "FetchTextSpan",
    "PolicyDecision",
    "PolicyOutcome",
    "ProviderError",
    "ProviderErrorKind",
    "ExtractionStatus",
    "QueryPlan",
    "RamaWebSource",
    "SearchContentStatus",
    "SearchHit",
    "SearchIntent",
    "SearchRequest",
    "SearchResponse",
    "SearchResult",
    "CitationClaimLink",
    "ProviderFailure",
    "SourceLifecycle",
    "SourceType",
    "utcnow",
    "enums_from_canonical",
]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def enums_from_canonical() -> bool:
    return _ENUMS_FROM_CANONICAL


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# CANONICAL_WEB_SOURCE_SCHEMA.json -> RamaWebSource
# ---------------------------------------------------------------------------
class RamaWebSource(_Model):
    id: str
    workspace_id: str
    canonical_url: str
    original_url: Optional[str] = None
    title: Optional[str] = None
    publisher: Optional[str] = None
    author: Optional[str] = None
    source_type: SourceType = SourceType.OTHER
    language: Optional[str] = None
    published_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    captured_at: Optional[datetime] = None
    retrieved_at: datetime
    content_hash: Optional[str] = None
    fetch_status: FetchStatus = FetchStatus.METADATA_ONLY
    rights_metadata: Optional[dict[str, Any]] = None
    lineage_group_id: Optional[str] = None
    provenance: dict[str, Any] = Field(default_factory=dict)
    lifecycle: SourceLifecycle = SourceLifecycle.ACTIVE


# ---------------------------------------------------------------------------
# SEARCH_RESULT_SCHEMA.json -> SearchResult
# ---------------------------------------------------------------------------
class SearchResult(_Model):
    provider: str
    provider_result_id: Optional[str] = None
    title: str
    url: str
    snippet: Optional[str] = None
    published_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    retrieved_at: datetime
    language: Optional[str] = None
    content_status: SearchContentStatus = SearchContentStatus.SNIPPET_ONLY
    relevance_reasons: list[str] = Field(default_factory=list)
    source_id: Optional[str] = None


# ---------------------------------------------------------------------------
# CITATION_AND_CLAIM_LINK_SCHEMA.json -> CitationClaimLink
# ---------------------------------------------------------------------------
class CitationClaimLink(_Model):
    id: str
    claim_id: str
    source_id: str
    span_start: Optional[int] = Field(default=None, ge=0)
    span_end: Optional[int] = Field(default=None, ge=0)
    quoted_text_hash: Optional[str] = None
    support_type: ClaimSupportType = ClaimSupportType.CONTEXTUAL
    validation_status: ClaimValidationStatus = ClaimValidationStatus.UNVALIDATED
    validator_version: Optional[str] = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Provider adapter contract types (PROVIDER_ADAPTER_CONTRACTS.md)
# ---------------------------------------------------------------------------
class SearchRequest(_Model):
    """Orchestrator-level search request (superset of the adapter contract)."""

    query: str = Field(min_length=1, max_length=4000)
    workspace_id: str
    actor_id: str
    # Tenant scope for approval/policy binding. Server-derived at the HTTP
    # boundary (never taken from client filters).
    tenant_id: Optional[str] = None
    intent: Optional[SearchIntent] = None
    mode: Literal["quick", "deep", "exact", "historical"] = "quick"
    limit: int = Field(default=10, ge=1, le=50)
    language: Optional[str] = None
    region: Optional[str] = None
    domains: list[str] = Field(default_factory=list)
    excluded_domains: list[str] = Field(default_factory=list)
    published_after: Optional[datetime] = None
    published_before: Optional[datetime] = None
    safe_search: Literal["off", "moderate", "strict"] = "moderate"
    cursor: Optional[str] = None
    mission_id: Optional[str] = None
    # Remote-data approvals. These flags are SERVER-DERIVED ONLY: they record
    # an approval resolved through the server-side approval service (or an
    # internal policy decision) and must never be populated from client
    # request fields. HTTP callers reference ``remote_data_approval_id``
    # instead; the flags stay False unless the policy gate verifies a
    # server-side approval record.
    private_excerpt_approved: bool = False
    restricted_approved: bool = False
    # Server-verified remote-data approval reference (SEC-002). Resolved by
    # WebPolicy against the approval service — bindings (actor, workspace,
    # tenant, providers, payload hash, expiry, revocation, use count) are
    # all checked before it can flip the approval flags above.
    remote_data_approval_id: Optional[str] = None
    # Set server-side when the DLP preflight redacted outbound query text;
    # the orchestrator then sends the redacted copy to providers.
    dlp_redacted: bool = False


class SearchHit(_Model):
    provider: str
    provider_result_id: Optional[str] = None
    title: str
    url: str
    snippet: Optional[str] = None
    published_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    retrieved_at: datetime
    language: Optional[str] = None
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class DataPoint(_Model):
    subject: str
    metric: str
    value: str
    unit: str
    currency: Optional[str] = None
    source: str
    observed_at: Optional[datetime] = None
    retrieved_at: datetime
    methodology: Optional[str] = None
    stale: bool = False


class ProviderError(_Model):
    """Normalized provider failure with retryability + safe diagnostics."""

    kind: ProviderErrorKind
    message: str = ""
    retryable: bool = False
    provider: Optional[str] = None
    status_code: Optional[int] = None
    occurred_at: datetime = Field(default_factory=utcnow)

    @classmethod
    def from_exception(cls, exc: BaseException, provider: str | None = None) -> "ProviderError":
        text = f"{type(exc).__name__}: {exc}".lower()
        kind = ProviderErrorKind.PROVIDER_UNAVAILABLE
        retryable = True
        if "timeout" in text or "timed out" in text:
            kind, retryable = ProviderErrorKind.TIMEOUT, True
        elif "quota" in text or "rate" in text and "limit" in text:
            kind, retryable = ProviderErrorKind.RATE_LIMIT, True
        elif "401" in text or "403" in text or "auth" in text or "permission" in text:
            kind, retryable = ProviderErrorKind.AUTHENTICATION, False
        elif "invalid" in text or "bad request" in text:
            kind, retryable = ProviderErrorKind.INVALID_REQUEST, False
        elif "blocked" in text or "policy" in text or "denied" in text:
            kind, retryable = ProviderErrorKind.POLICY_DENIED, False
        # Provider exceptions may embed request URLs containing API keys —
        # scrub credential params/secrets before the text is stored or
        # returned (SEC-003).
        try:
            from ..providers.base import sanitize_error_text
            message = sanitize_error_text(str(exc))[:500]
        except Exception:  # noqa: BLE001 - never break error normalization
            message = str(exc)[:500]
        return cls(kind=kind, message=message, retryable=retryable,
                   provider=provider)


class ProviderFailure(_Model):
    provider: str
    error: ProviderError
    occurred_at: datetime = Field(default_factory=utcnow)


class FetchTextSpan(_Model):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str = ""
    label: Optional[str] = None  # e.g. "heading", "paragraph", "table_row"


class FetchResult(_Model):
    """Controlled-gateway fetch outcome (never executable content)."""

    requested_url: str
    final_url: Optional[str] = None
    redirect_chain: list[str] = Field(default_factory=list)
    status_code: Optional[int] = None
    mime_type: Optional[str] = None
    byte_count: Optional[int] = None
    extraction_status: ExtractionStatus = ExtractionStatus.NOT_ATTEMPTED
    content_hash: Optional[str] = None
    title: Optional[str] = None
    text_spans: list[FetchTextSpan] = Field(default_factory=list)
    retrieved_at: datetime = Field(default_factory=utcnow)
    policy_decision_id: Optional[str] = None
    error: Optional[ProviderError] = None


# ---------------------------------------------------------------------------
# Orchestration-level contracts (query plan, policy decision, response)
# ---------------------------------------------------------------------------
class QueryPlan(_Model):
    """Query-plan record per 05_RESEARCH_PIPELINE/QUERY_PLANNING_AND_SEARCH_MODES."""

    intent: SearchIntent = SearchIntent.GENERAL
    original_query: str
    rewritten_queries: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)
    excluded_domains: list[str] = Field(default_factory=list)
    language: Optional[str] = None
    region: Optional[str] = None
    published_after: Optional[datetime] = None
    published_before: Optional[datetime] = None
    source_types: list[SourceType] = Field(default_factory=list)
    desired_evidence: list[str] = Field(default_factory=list)
    provider_names: list[str] = Field(default_factory=list)
    limit: int = 10
    safe_search: str = "moderate"
    rationale: str = ""
    contains_private_excerpt: bool = False
    data_classification: Optional[str] = None  # e.g. "restricted"
    # Explicit prior approvals; remote-data rules deny these categories by
    # default when the flags are absent. Server-derived only — see
    # SearchRequest for the client-facing approval channel.
    private_excerpt_approved: bool = False
    restricted_approved: bool = False
    remote_data_approval_id: Optional[str] = None
    dlp_redacted: bool = False


class PolicyDecision(_Model):
    """Outcome of WebPolicy.authorize_search.

    Persisted form deliberately carries the decision id and metadata only —
    never the query payload (REMOTE_DATA_AND_APPROVAL_POLICY.md).
    """

    policy_decision_id: str
    outcome: PolicyOutcome
    reason: str
    data_category: DataCategory = DataCategory.PUBLIC
    rules_evaluated: list[str] = Field(default_factory=list)
    actor_id: str = ""
    workspace_id: str = ""
    provider_names: list[str] = Field(default_factory=list)
    decided_at: datetime = Field(default_factory=utcnow)
    # Server-side remote-data approval that authorized a non-public
    # category, when one was consumed (SEC-002 audit linkage).
    approval_id: Optional[str] = None

    @property
    def allowed(self) -> bool:
        return self.outcome == PolicyOutcome.ALLOW


class SearchResponse(_Model):
    search_id: str
    workspace_id: str
    actor_id: str
    intent: SearchIntent
    mode: str
    query: str
    retrieved_at: datetime = Field(default_factory=utcnow)
    policy_decision_id: str
    degraded: bool = False
    results: list[SearchResult] = Field(default_factory=list)
    failures: list[ProviderFailure] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
