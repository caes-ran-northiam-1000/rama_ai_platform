"""Tests for ``rama_server.v4.owis`` contracts + policy, and
``rama_server.v4.providers`` adapter surface.

Spec basis:
- ``openweb_owis/04_DATA_CONTRACTS/CANONICAL_WEB_SOURCE_SCHEMA.json`` —
  source_type / fetch_status / lifecycle vocabularies.
- ``openweb_owis/04_DATA_CONTRACTS/SEARCH_RESULT_SCHEMA.json`` —
  ``snippet_only`` content status.
- ADR-V4-06 — one canonical fetch_status enum; ``snippet_only`` maps to
  ``metadata_only`` at the boundary.
- ``openweb_owis/03_PROVIDER_ECOSYSTEM/PROVIDER_ADAPTER_CONTRACTS.md`` —
  SearchRequest/SearchHit/DataPoint + normalized provider error taxonomy.
- ``06_SECURITY_AND_GOVERNANCE/REMOTE_DATA_AND_APPROVAL_POLICY.md`` —
  ``WebPolicy`` deny-by-default remote-data gate.

``owis/__init__`` is docstring-only today, so ``import_v4("owis.contracts")``
and ``import_v4("owis.policy")`` resolve directly.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from conftest_v4 import enum_values, require_v4

contracts = require_v4("owis.contracts")

FetchStatus = getattr(contracts, "FetchStatus", None)
ContentStatus = getattr(contracts, "SearchContentStatus", None)
SourceType = getattr(contracts, "SourceType", None)
SourceLifecycle = getattr(contracts, "SourceLifecycle", None)
ProviderErrorKind = getattr(contracts, "ProviderErrorKind", None)
SearchIntent = getattr(contracts, "SearchIntent", None)
PolicyOutcome = getattr(contracts, "PolicyOutcome", None)
DataCategory = getattr(contracts, "DataCategory", None)
RamaWebSource = getattr(contracts, "RamaWebSource", None)
SearchRequest = getattr(contracts, "SearchRequest", None)
SearchResult = getattr(contracts, "SearchResult", None)
SearchResponse = getattr(contracts, "SearchResponse", None)
DataPoint = getattr(contracts, "DataPoint", None)
ProviderError = getattr(contracts, "ProviderError", None)
FetchResult = getattr(contracts, "FetchResult", None)
QueryPlan = getattr(contracts, "QueryPlan", None)
PolicyDecision = getattr(contracts, "PolicyDecision", None)
CitationClaimLink = getattr(contracts, "CitationClaimLink", None)

pytestmark = pytest.mark.skipif(
    FetchStatus is None, reason="v4.owis.contracts not landed",
)

EXPECTED_FETCH_STATUS = {"metadata_only", "fetched", "partial", "blocked",
                         "failed"}
EXPECTED_CONTENT_STATUS = {"snippet_only", "fetched", "partial", "blocked",
                           "failed"}
EXPECTED_SOURCE_TYPES = {"webpage", "news", "feed", "dataset", "market_data",
                         "archive", "scholarly", "government", "other"}
EXPECTED_LIFECYCLE = {"active", "archived", "pending_deletion", "deleted"}
EXPECTED_ERROR_KINDS = {"authentication", "permission", "quota", "rate_limit",
                        "timeout", "network", "invalid_request",
                        "provider_unavailable", "content_blocked",
                        "unsupported_type", "parse_failure", "policy_denied"}


# ------------------------------------------------------------------ enums


def test_fetch_status_enum_canonical():
    assert enum_values(FetchStatus) == EXPECTED_FETCH_STATUS


def test_search_content_status_enum_canonical():
    if ContentStatus is None:
        pytest.skip("SearchContentStatus not landed")
    assert enum_values(ContentStatus) == EXPECTED_CONTENT_STATUS


def test_source_type_enum_canonical():
    if SourceType is None:
        pytest.skip("SourceType not landed")
    assert enum_values(SourceType) == EXPECTED_SOURCE_TYPES


def test_source_lifecycle_enum_canonical():
    if SourceLifecycle is None:
        pytest.skip("SourceLifecycle not landed")
    assert enum_values(SourceLifecycle) == EXPECTED_LIFECYCLE


def test_provider_error_kind_taxonomy():
    if ProviderErrorKind is None:
        pytest.skip("ProviderErrorKind not landed")
    values = enum_values(ProviderErrorKind)
    assert values == EXPECTED_ERROR_KINDS, (
        f"taxonomy mismatch: missing={EXPECTED_ERROR_KINDS - values} "
        f"extra={values - EXPECTED_ERROR_KINDS}")


# ------------------------------------------------------- canonicalization


def test_snippet_only_maps_to_metadata_only():
    """ADR-V4-06: content ``snippet_only`` has no FetchStatus equivalent;
    the boundary maps it to ``metadata_only``."""
    if ContentStatus is None:
        pytest.skip("SearchContentStatus not landed")
    # The mapping may live as a dict, a method, or enum-pair logic.
    mapping = getattr(contracts, "CONTENT_TO_FETCH_STATUS", None) or \
        getattr(contracts, "SEARCH_CONTENT_TO_FETCH_STATUS", None)
    if mapping is not None:
        key = getattr(ContentStatus, "SNIPPET_ONLY", "snippet_only")
        assert mapping.get(key) in (FetchStatus.METADATA_ONLY, "metadata_only")
        return
    to_fetch = getattr(ContentStatus, "to_fetch_status", None)
    if callable(to_fetch):
        result = to_fetch(ContentStatus.SNIPPET_ONLY)
        assert str(getattr(result, "value", result)) == "metadata_only"
        return
    pytest.skip("no snippet_only -> metadata_only mapping found")


# ------------------------------------------------------------- contracts


def _web_source(**over):
    base = dict(
        id="ws-1", workspace_id="w-1",
        canonical_url="https://example.com/article",
        retrieved_at=datetime.now(timezone.utc),
        provenance={"collector": "test"},
    )
    base.update(over)
    return RamaWebSource(**base)


def test_rama_web_source_defaults():
    if RamaWebSource is None:
        pytest.skip("RamaWebSource not landed")
    src = _web_source()
    assert src.source_type == SourceType.OTHER
    assert src.fetch_status == FetchStatus.METADATA_ONLY
    assert src.lifecycle == SourceLifecycle.ACTIVE


def test_rama_web_source_rejects_bad_enums():
    if RamaWebSource is None:
        pytest.skip("RamaWebSource not landed")
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _web_source(fetch_status="not_a_status")
    with pytest.raises(ValidationError):
        _web_source(source_type="blog")
    with pytest.raises(ValidationError):
        _web_source(lifecycle="zombie")


def test_search_request_bounds():
    if SearchRequest is None:
        pytest.skip("SearchRequest not landed")
    req = SearchRequest(query="rba cash rate", workspace_id="w-1",
                        actor_id="u-1")
    assert req.limit == 10
    assert req.safe_search == "moderate"
    assert req.mode == "quick"
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SearchRequest(query="x", workspace_id="w", actor_id="u", limit=0)
    with pytest.raises(ValidationError):
        SearchRequest(query="x" * 4001, workspace_id="w", actor_id="u")
    with pytest.raises(ValidationError):
        SearchRequest(query="", workspace_id="w", actor_id="u")


def test_search_hit_and_datapoint_shapes():
    if SearchHit := getattr(contracts, "SearchHit", None):
        hit = SearchHit(provider="rss", title="t", url="https://x",
                        snippet=None, retrieved_at=datetime.now(timezone.utc))
        assert hit.provider == "rss"
    if DataPoint is None:
        pytest.skip("DataPoint not landed")
    dp = DataPoint(subject="AUD", metric="cash_rate", value="4.35",
                   unit="percent", source="rba", retrieved_at=datetime.now(
                       timezone.utc))
    assert dp.stale is False


def test_provider_error_model():
    if ProviderError is None or ProviderErrorKind is None:
        pytest.skip("ProviderError not landed")
    err = ProviderError(kind=ProviderErrorKind.RATE_LIMIT, message="slow down",
                        retryable=True)
    assert err.kind == ProviderErrorKind.RATE_LIMIT
    assert err.retryable is True


def test_fetch_result_never_returns_executable_content():
    """FetchResult carries metadata + text spans only — no raw HTML field."""
    if FetchResult is None:
        pytest.skip("FetchResult not landed")
    fields = set(FetchResult.model_fields)
    assert "text_spans" in fields
    assert not any("html" in f or "script" in f for f in fields)


# ----------------------------------------------------------------- policy


def _policy_module():
    return require_v4("owis.policy")


def _query_plan(**over):
    base = dict(original_query="melbourne coffee prices",
                provider_names=["rss_public"])
    base.update(over)
    return QueryPlan(**base)


def test_web_policy_denies_without_workspace():
    pol_mod = _policy_module()
    WebPolicy = getattr(pol_mod, "WebPolicy", None)
    if WebPolicy is None or QueryPlan is None:
        pytest.skip("WebPolicy/QueryPlan not landed")
    policy = WebPolicy(provider_allowlist={"rss_public"})
    decision = policy.authorize_search("", "", _query_plan())
    assert decision.outcome == PolicyOutcome.DENY


def test_web_policy_denies_unlisted_provider():
    pol_mod = _policy_module()
    WebPolicy = getattr(pol_mod, "WebPolicy", None)
    if WebPolicy is None:
        pytest.skip("WebPolicy not landed")
    policy = WebPolicy(provider_allowlist={"rss_public"})
    decision = policy.authorize_search("u-1", "w-1",
                                       _query_plan(provider_names=["sneaky_api"]))
    assert decision.outcome == PolicyOutcome.DENY


def test_web_policy_denies_when_no_providers():
    pol_mod = _policy_module()
    WebPolicy = getattr(pol_mod, "WebPolicy", None)
    if WebPolicy is None:
        pytest.skip("WebPolicy not landed")
    policy = WebPolicy(provider_allowlist=None)
    decision = policy.authorize_search("u-1", "w-1",
                                       _query_plan(provider_names=[]))
    assert decision.outcome == PolicyOutcome.DENY


def test_web_policy_allows_public_allowlisted():
    pol_mod = _policy_module()
    WebPolicy = getattr(pol_mod, "WebPolicy", None)
    if WebPolicy is None:
        pytest.skip("WebPolicy not landed")
    policy = WebPolicy(provider_allowlist={"rss_public"})
    decision = policy.authorize_search("u-1", "w-1", _query_plan())
    assert decision.outcome == PolicyOutcome.ALLOW
    assert decision.policy_decision_id


def test_web_policy_denies_private_excerpt_by_default():
    pol_mod = _policy_module()
    WebPolicy = getattr(pol_mod, "WebPolicy", None)
    if WebPolicy is None:
        pytest.skip("WebPolicy not landed")
    policy = WebPolicy(provider_allowlist={"rss_public"})
    plan = _query_plan(contains_private_excerpt=True)
    decision = policy.authorize_search("u-1", "w-1", plan)
    assert decision.outcome == PolicyOutcome.DENY
    # Explicit approval flag flips it back to allow.
    plan2 = _query_plan(contains_private_excerpt=True,
                        private_excerpt_approved=True)
    decision2 = policy.authorize_search("u-1", "w-1", plan2)
    assert decision2.outcome == PolicyOutcome.ALLOW


def test_web_policy_denies_restricted_without_approval():
    pol_mod = _policy_module()
    WebPolicy = getattr(pol_mod, "WebPolicy", None)
    if WebPolicy is None:
        pytest.skip("WebPolicy not landed")
    policy = WebPolicy(provider_allowlist={"rss_public"})
    plan = _query_plan(data_classification="restricted")
    assert policy.authorize_search("u-1", "w-1", plan).outcome == \
        PolicyOutcome.DENY
    plan2 = _query_plan(data_classification="restricted",
                        restricted_approved=True)
    assert policy.authorize_search("u-1", "w-1", plan2).outcome == \
        PolicyOutcome.ALLOW


# -------------------------------------------------------------- providers


def test_provider_search_request_contract():
    providers = require_v4("providers")
    req_cls = getattr(providers, "SearchRequest", None)
    if req_cls is None:
        pytest.skip("providers.SearchRequest not landed")
    req = req_cls(query="q", workspace_id="w-1", actor_id="u-1")
    assert req.limit == 10
    assert req.domains == () or req.domains == []


def test_provider_error_classification():
    providers = require_v4("providers")
    classify = getattr(providers, "classify_http", None)
    if classify is None:
        pytest.skip("classify_http not landed")
    assert classify(429).__name__ == "ProviderRateLimited"
    assert classify(401).__name__ == "ProviderAuthError"
    assert classify(403).__name__ == "ProviderAuthError"
    assert classify(503).__name__ == "ProviderUnavailable"
    assert classify(404).__name__ == "ProviderHTTPError"


def test_provider_registry_health_states():
    providers = require_v4("providers")
    registry_cls = getattr(providers, "ProviderRegistry", None)
    states = getattr(providers, "HEALTH_STATES", None)
    if registry_cls is None:
        pytest.skip("ProviderRegistry not landed")
    reg = registry_cls()
    assert len(reg) == 0
    if states is not None:
        assert isinstance(states, (set, frozenset, tuple, list))
