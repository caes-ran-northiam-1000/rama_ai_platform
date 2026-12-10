"""Regression tests for the OWIS security audit fixes.

- SEC-002: caller-supplied approval flags ignored; server-side
  ``RemoteDataApprovalService`` records are the only approval channel.
- SEC-003: provider HTTP errors must never embed API keys (fake-key leak).
- GOV-001: ``v4.governance.dlp.DataLossPrevention.check_outbound`` runs in
  the OWIS search path before provider dispatch (block + redact).
- GOV-002: sensitive queries persist only in redacted form.
- GOV-003: ``WebPolicy`` decisions are durable via ``PolicyDecisionLog``.
"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from conftest_v4 import require_v4, require_v4_sub, tmp_sqlite_path


# --------------------------------------------------------------------------
# SEC-003 — provider key sanitization
# --------------------------------------------------------------------------

def _providers_base():
    return require_v4_sub("providers", "base")


def test_sanitize_url_masks_credential_params():
    base = _providers_base()
    sanitize_url = base.sanitize_url
    url = ("https://newsapi.org/v2/everything?q=test"
           "&apiKey=FAKEKEY123456&language=en")
    out = sanitize_url(url)
    assert "FAKEKEY123456" not in out
    assert "apiKey=" in out  # param name preserved for diagnostics
    assert "q=test" in out and "language=en" in out


def test_sanitize_url_leaves_clean_urls():
    base = _providers_base()
    url = "https://example.com/search?q=coffee&count=10"
    assert base.sanitize_url(url) == url


def test_sanitize_url_covers_key_token_secret_variants():
    base = _providers_base()
    for param in ("key", "api_key", "apiKey", "access_token",
                  "auth_token", "client_secret", "subscriptionkey"):
        url = f"https://api.example.com/x?{param}=SUPERSECRET999"
        assert "SUPERSECRET999" not in base.sanitize_url(url), param


def test_sanitize_error_text_strips_secrets_and_url_params():
    base = _providers_base()
    text = ("HTTP 500 for https://x.test/s?apiKey=LEAKEDKEY&ok=1 "
            "token=tok_abc123 also raw LEAKEDKEY here")
    out = base.sanitize_error_text(text, secrets=["LEAKEDKEY"])
    assert "LEAKEDKEY" not in out
    assert "tok_abc123" not in out
    assert "ok=1" in out


def test_provider_http_error_never_retains_keyed_url():
    """ProviderHTTPError must sanitize its stored url + message (SEC-003)."""
    base = _providers_base()
    exc = base.ProviderHTTPError(
        500, "https://api.test/x?key=FAKEKEY999&q=1", "boom")
    assert "FAKEKEY999" not in str(exc)
    assert "FAKEKEY999" not in exc.url
    assert exc.url is not None and "key=" in exc.url


class _FakeKeyVault:
    def __init__(self, secret: str) -> None:
        self._secret = secret

    def try_resolve(self, ref):  # noqa: ARG002
        return self._secret


FAKE_KEY = "FAKE-NEWSAPI-KEY-9f8e7d6c5b4a"


class _Http500Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(500)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"boom")

    def log_message(self, *args):  # noqa: ARG002
        pass


@pytest.fixture()
def http500_server():
    server = HTTPServer(("127.0.0.1", 0), _Http500Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v2/everything"
    server.shutdown()
    thread.join(timeout=5)


def test_newsapi_http_500_error_never_leaks_key(http500_server):
    """SEC-003 reproduction: fake key must not appear in the raised error."""
    newsapi = require_v4_sub("providers", "newsapi")
    NewsAPIProvider = newsapi.NewsAPIProvider
    provider = NewsAPIProvider(
        secret_ref="env:IGNORED", vault=_FakeKeyVault(FAKE_KEY),
        endpoint=http500_server, timeout=5.0)
    req = _providers_base().SearchRequest(query="test", limit=3)
    with pytest.raises(Exception) as ei:
        asyncio.run(provider.search(req))
    text = str(ei.value)
    assert FAKE_KEY not in text, f"API key leaked in error: {text!r}"
    # The URL is still diagnosable — param name stays, value is masked.
    assert "apiKey=" in text or "HTTP 500" in text


def test_newsapi_api_error_payload_cannot_echo_key():
    """Provider JSON error echoing the key is scrubbed before raising."""
    newsapi = require_v4_sub("providers", "newsapi")
    NewsAPIProvider = newsapi.NewsAPIProvider
    provider = NewsAPIProvider.__new__(NewsAPIProvider)
    payload = {"status": "error", "code": "apiKeyInvalid",
               "message": f"bad key {FAKE_KEY} rejected"}
    with pytest.raises(Exception) as ei:
        NewsAPIProvider._raise_for_api_error(payload, secret=FAKE_KEY)
    assert FAKE_KEY not in str(ei.value)


# --------------------------------------------------------------------------
# SEC-002 — server-side remote-data approvals
# --------------------------------------------------------------------------

def _owis_policy():
    return require_v4_sub("owis", "policy")


def _approvals_mod():
    return require_v4_sub("owis", "approvals")


def _query_plan(**over):
    contracts = require_v4_sub("owis", "contracts")
    base = dict(original_query="confidential outlook",
                provider_names=["rss_public"])
    base.update(over)
    return contracts.QueryPlan(**base)


def test_request_approval_flags_never_reach_plan():
    """SearchRequest approval flags are ignored by authorize_request."""
    pol_mod = _owis_policy()
    contracts = require_v4_sub("owis", "contracts")
    WebPolicy = pol_mod.WebPolicy
    policy = WebPolicy(provider_allowlist={"rss_public"})
    request = contracts.SearchRequest(
        query="<<private: secret figures>>", workspace_id="w-1",
        actor_id="u-1", tenant_id="t-1",
        private_excerpt_approved=True, restricted_approved=True)
    plan = _query_plan(contains_private_excerpt=True,
                       original_query=request.query)
    decision = policy.authorize_request(request, plan)
    from rama_server.v4.owis.contracts import PolicyOutcome
    assert decision.outcome == PolicyOutcome.DENY


def test_valid_server_side_approval_allows_private_excerpt(tmp_path):
    appr = _approvals_mod()
    pol_mod = _owis_policy()
    contracts = require_v4_sub("owis", "contracts")
    service = appr.RemoteDataApprovalService(
        appr.SqliteRemoteDataApprovalStore(tmp_sqlite_path(tmp_path, "appr.db")))
    policy = pol_mod.WebPolicy(
        provider_allowlist={"rss_public"}, approvals=service)
    query = "news <<private: internal figure $1>> outlook"
    ph = appr.payload_hash_for_plan(query, [])
    approval = service.issue(
        tenant_id="t-1", workspace_id="w-1", actor_id="u-1",
        approver_id="admin-1", categories=["private_excerpt"],
        provider_names=["rss_public"], payload_hash=ph,
        purpose="test", max_uses=1)
    request = contracts.SearchRequest(
        query=query, workspace_id="w-1", actor_id="u-1", tenant_id="t-1",
        remote_data_approval_id=approval.approval_id)
    plan = _query_plan(contains_private_excerpt=True,
                       original_query=query, provider_names=["rss_public"],
                       remote_data_approval_id=approval.approval_id)
    decision = policy.authorize_request(request, plan)
    from rama_server.v4.owis.contracts import PolicyOutcome
    assert decision.outcome == PolicyOutcome.ALLOW
    assert decision.approval_id == approval.approval_id
    # single-use: a second identical request must now fail closed
    plan2 = _query_plan(contains_private_excerpt=True,
                        original_query=query, provider_names=["rss_public"],
                        remote_data_approval_id=approval.approval_id)
    request2 = contracts.SearchRequest(
        query=query, workspace_id="w-1", actor_id="u-1", tenant_id="t-1",
        remote_data_approval_id=approval.approval_id)
    assert policy.authorize_request(request2, plan2).outcome == \
        PolicyOutcome.DENY


def test_approval_wrong_workspace_or_payload_denied(tmp_path):
    appr = _approvals_mod()
    pol_mod = _owis_policy()
    contracts = require_v4_sub("owis", "contracts")
    service = appr.RemoteDataApprovalService(
        appr.InMemoryRemoteDataApprovalStore())
    policy = pol_mod.WebPolicy(
        provider_allowlist={"rss_public"}, approvals=service)
    from rama_server.v4.owis.contracts import PolicyOutcome
    query = "news <<private: x>>"
    ph = appr.payload_hash_for_plan(query, [])
    approval = service.issue(
        tenant_id="t-1", workspace_id="w-OTHER", actor_id="u-1",
        approver_id="admin", categories=["private_excerpt"],
        provider_names=["*"], payload_hash=ph)
    request = contracts.SearchRequest(
        query=query, workspace_id="w-1", actor_id="u-1", tenant_id="t-1",
        remote_data_approval_id=approval.approval_id)
    plan = _query_plan(contains_private_excerpt=True, original_query=query,
                       provider_names=["rss_public"],
                       remote_data_approval_id=approval.approval_id)
    assert policy.authorize_request(request, plan).outcome == PolicyOutcome.DENY
    # modified payload -> different hash -> deny even with right workspace
    service2 = appr.RemoteDataApprovalService(
        appr.InMemoryRemoteDataApprovalStore())
    approval2 = service2.issue(
        tenant_id="t-1", workspace_id="w-1", actor_id="u-1",
        approver_id="admin", categories=["private_excerpt"],
        provider_names=["*"], payload_hash=ph)
    policy2 = pol_mod.WebPolicy(
        provider_allowlist={"rss_public"}, approvals=service2)
    request2 = contracts.SearchRequest(
        query=query + " MODIFIED", workspace_id="w-1", actor_id="u-1",
        tenant_id="t-1", remote_data_approval_id=approval2.approval_id)
    plan2 = _query_plan(contains_private_excerpt=True,
                        original_query=query + " MODIFIED",
                        provider_names=["rss_public"],
                        remote_data_approval_id=approval2.approval_id)
    assert policy2.authorize_request(request2, plan2).outcome == \
        PolicyOutcome.DENY


def test_revoked_and_expired_approvals_fail_closed(tmp_path):
    appr = _approvals_mod()
    service = appr.RemoteDataApprovalService(
        appr.InMemoryRemoteDataApprovalStore())
    ph = appr.payload_hash_for_plan("q", [])
    ap = service.issue(
        tenant_id="t", workspace_id="w", actor_id="u", approver_id="a",
        categories=["restricted"], provider_names=["*"], payload_hash=ph,
        expires_at=__import__("datetime").datetime(2000, 1, 1))
    assert service.verify(ap.approval_id, actor_id="u", workspace_id="w",
                          tenant_id="t", providers=["x"], payload_hash=ph,
                          category="restricted") is None
    ap2 = service.issue(
        tenant_id="t", workspace_id="w", actor_id="u", approver_id="a",
        categories=["restricted"], provider_names=["*"], payload_hash=ph)
    service.revoke(ap2.approval_id)
    assert service.verify(ap2.approval_id, actor_id="u", workspace_id="w",
                          tenant_id="t", providers=["x"], payload_hash=ph,
                          category="restricted") is None


# --------------------------------------------------------------------------
# GOV-001 — DLP preflight in the OWIS search path
# --------------------------------------------------------------------------

def test_web_policy_dlp_blocks_secret_query(tmp_path):
    pol_mod = _owis_policy()
    dlp_mod = require_v4_sub("governance", "dlp")
    contracts = require_v4_sub("owis", "contracts")
    dlp = dlp_mod.DataLossPrevention(db_path=tmp_sqlite_path(tmp_path, "gov.db"))
    policy = pol_mod.WebPolicy(
        provider_allowlist={"rss_public"}, dlp=dlp)
    from rama_server.v4.owis.contracts import PolicyOutcome
    secret = "api_key=sk-live-abcdef123456"
    request = contracts.SearchRequest(
        query=f"debug {secret}", workspace_id="w-1", actor_id="u-1",
        tenant_id="t-1")
    plan = _query_plan(original_query=request.query,
                       provider_names=["rss_public"])
    decision = policy.authorize_request(request, plan)
    assert decision.outcome == PolicyOutcome.DENY
    assert "dlp" in decision.reason


def test_web_policy_dlp_redacts_pii_before_dispatch(tmp_path):
    pol_mod = _owis_policy()
    dlp_mod = require_v4_sub("governance", "dlp")
    contracts = require_v4_sub("owis", "contracts")
    dlp = dlp_mod.DataLossPrevention(db_path=tmp_sqlite_path(tmp_path, "gov.db"))
    policy = pol_mod.WebPolicy(
        provider_allowlist={"rss_public"}, dlp=dlp)
    from rama_server.v4.owis.contracts import PolicyOutcome
    request = contracts.SearchRequest(
        query="contact jane.doe@example.com about coffee",
        workspace_id="w-1", actor_id="u-1", tenant_id="t-1")
    plan = _query_plan(original_query=request.query,
                       provider_names=["rss_public"])
    decision = policy.authorize_request(request, plan)
    assert decision.outcome == PolicyOutcome.ALLOW
    assert plan.dlp_redacted is True
    assert "jane.doe@example.com" not in plan.original_query
    assert "dlp-redacted" in plan.original_query or \
        "[dlp-redacted]" in plan.original_query


# --------------------------------------------------------------------------
# GOV-003 — durable policy decisions
# --------------------------------------------------------------------------

def test_policy_decisions_survive_restart(tmp_path):
    pol_mod = _owis_policy()
    gov = require_v4_sub("governance", "policy_decisions")
    db = tmp_sqlite_path(tmp_path, "v4_gov.sqlite3")
    store1 = gov.PolicyDecisionLog(db)
    policy1 = pol_mod.WebPolicy(
        provider_allowlist={"rss_public"}, store=store1)
    plan = _query_plan()
    d1 = policy1.authorize_search("u-1", "w-1", plan)
    assert d1.outcome.value == "allow"
    # "restart": brand-new policy + store over the same sqlite file
    store2 = gov.PolicyDecisionLog(db)
    policy2 = pol_mod.WebPolicy(
        provider_allowlist={"rss_public"}, store=store2)
    got = store2.get(d1.policy_decision_id)
    assert got is not None, "policy decision lost across restart"
    assert got["outcome"] == "allow"
    assert got["actor_id"] == "u-1" and got["workspace_id"] == "w-1"
    # and a deny is durable too
    d2 = policy2.authorize_search("u-2", "w-2",
                                  _query_plan(provider_names=["nope"]))
    store3 = gov.PolicyDecisionLog(db)
    assert store3.get(d2.policy_decision_id)["outcome"] == "deny"


# --------------------------------------------------------------------------
# GOV-002 — history stores only redacted queries
# --------------------------------------------------------------------------

def test_history_stores_redacted_query_only(tmp_path):
    from rama_server.platform_db import PlatformDB
    hist_mod = require_v4_sub("owis", "history")
    db = PlatformDB(tmp_sqlite_path(tmp_path, "platform.sqlite3"))
    svc = hist_mod.SearchHistoryService(db)
    secret = "api_key=sk-live-zzzz9999"
    svc.record_search(tenant_id="t", owner_id="u", query=f"find {secret}",
                      provider="owis", workspace_id="w")
    items = svc.list_history(owner_id="u")
    assert items
    blob = json.dumps(items)
    assert secret not in blob, f"raw secret persisted: {blob[:400]}"
    assert items[0]["sensitive"] is True
    assert items[0]["query"] != f"find {secret}"
