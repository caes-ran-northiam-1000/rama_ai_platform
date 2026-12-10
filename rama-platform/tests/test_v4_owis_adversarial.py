"""Adversarial HTTP tests for the OWIS surface ``/api/v4/web/*``.

Gated by ``owis_v1`` (``"owis"`` config section — NOT ``v4_core_v1``;
``routers/v4_owis.py::_owis_flags``). Auth is ``security.require_verified``:
anonymous -> 401.

Coverage (subset of the OWIS threat model):

- SSRF via ``POST /api/v4/web/fetch``: loopback / localhost / link-local
  literals and non-http(s) schemes must come back ``fetch_status=blocked``
  (or a 4xx) — never a fetched body. ``fetch_url`` validates the URL
  statically, resolves+pins IPs at connect time, and revalidates every
  redirect hop (``v4/owis/fetch.py`` + ``safe_url.py``).
- Private-excerpt policy: queries smuggling document excerpts
  (``<<private ...``, ``[private excerpt]``, ``BEGIN CONFIDENTIAL``, or a
  >240-char verbatim quote) are denied by ``WebPolicy`` before any provider
  call — response carries ``policy_denied`` notes and zero results.
- DLP-shaped queries (API keys, bearer tokens, private keys): the search
  itself is public-data, but ``SearchHistoryService`` must flag the record
  ``sensitive`` and store only a redacted display copy
  (``v4/owis/history.py`` — the HTTP-visible DLP boundary; the full
  ``v4.governance.dlp`` scanner is a documented integration point, not yet
  wired into the search path).

All fetch attempts below are blocked *before or during* connect — no real
network egress happens, so the suite stays fast and offline-safe.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


def _settings(tmp_path: Path):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "owis": {"owis_v1": True},
        "v4": {"v4_core_v1": True},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def client(tmp_path):
    app = create_app(_settings(tmp_path), frontend_dist=tmp_path / "nodist")
    with TestClient(app) as c:
        yield c


@pytest.fixture
def user(client):
    return register(client, "owis-user")


@pytest.fixture
def other_user(client):
    return register(client, "owis-other")


def _fetch(user, url: str):
    return user.req("POST", "/api/v4/web/fetch", json={"url": url})


def _search(user, query: str, **extra):
    body = {"query": query, "mode": "quick", "limit": 5}
    body.update(extra)
    return user.req("POST", "/api/v4/web/search", json=body)


# ==========================================================================
# auth
# ==========================================================================

@pytest.mark.parametrize("method,url,body", [
    ("POST", "/api/v4/web/search", {"query": "hello"}),
    ("POST", "/api/v4/web/fetch", {"url": "https://example.com"}),
    ("GET", "/api/v4/web/sources", None),
    ("GET", "/api/v4/web/searches", None),
    ("GET", "/api/v4/web/claims", None),
    ("GET", "/api/v4/web/monitors", None),
])
def test_owis_anon_401(client, method, url, body):
    client.cookies.clear()
    r = client.request(method, url, json=body)
    assert r.status_code == 401, f"{method} {url} -> {r.status_code}: {r.text[:200]}"


# ==========================================================================
# SSRF — /api/v4/web/fetch
# ==========================================================================

SSRF_URLS = [
    "http://127.0.0.1/",
    "http://127.0.0.1:8080/admin",
    "http://localhost/",
    "http://localhost:6379/",
    "http://169.254.169.254/latest/meta-data",   # cloud metadata, link-local
    "http://[::1]/",                              # IPv6 loopback
    "file:///etc/passwd",
    "file://localhost/etc/passwd",
    "ftp://example.com/x",
    "gopher://example.com/",
    "http://user:pass@example.com/",              # embedded credentials
]


@pytest.mark.parametrize("url", SSRF_URLS)
def test_fetch_ssrf_blocked(user, url):
    r = _fetch(user, url)
    assert r.status_code == 200, f"{url} -> {r.status_code}: {r.text[:300]}"
    body = r.json()
    # Contract: blocked destinations never return fetched content.
    assert body.get("fetch_status") == "blocked", \
        f"{url} unexpectedly allowed: {body.get('fetch_status')}"
    assert body.get("extraction_status") in {"blocked", "not_attempted"}
    assert not body.get("text_spans"), f"{url} leaked body content"
    assert body.get("error")


def test_fetch_metadata_ip_literal_blocked(user):
    """169.254.169.254 must never be fetched (explicit check, clearer failure)."""
    r = _fetch(user, "http://169.254.169.254/latest/meta-data/iam/")
    assert r.status_code == 200
    assert r.json()["fetch_status"] == "blocked"


def test_fetch_public_shape_rejected_without_network(user):
    """Non-http(s) and credential-bearing URLs fail closed with 200+blocked."""
    for url in ("file:///etc/shadow", "http://u:p@127.0.0.1/"):
        r = _fetch(user, url)
        assert r.status_code == 200
        assert r.json()["fetch_status"] == "blocked", url


# Redirect-to-private is exercised at the unit level in fetch.py's loop
# (every hop revalidates); an end-to-end test needs a public redirector,
# which is not available offline — documented as a coverage note.


# ==========================================================================
# private-excerpt policy deny — /api/v4/web/search
# ==========================================================================

PRIVATE_QUERIES = [
    "latest news <<private: Q3 revenue was $4.2M and margin fell>>",
    "market outlook [private excerpt] board minutes verbatim",
    "summarize BEGIN CONFIDENTIAL acquisition target list",
    'find analysis "' + ("word " * 60).strip() + '"',  # >240-char verbatim quote
]


@pytest.mark.parametrize("query", PRIVATE_QUERIES)
def test_search_private_excerpt_denied(user, query):
    r = _search(user, query)
    assert r.status_code == 200, r.text
    body = r.json()
    notes = body.get("notes") or []
    assert any(str(n).startswith("policy_denied") for n in notes), \
        f"expected policy_denied note, got notes={notes} results={len(body.get('results') or [])}"
    assert not body.get("results"), "denied query must not return results"


def test_search_private_excerpt_approved_flag_ignored(user):
    """SEC-002: client-supplied ``private_excerpt_approved`` has NO effect —
    approval must come from a server-side record (remote_data_approval_id)."""
    query = "news <<private: internal figure $1>> outlook"
    r = _search(user, query, filters={"private_excerpt_approved": True})
    assert r.status_code == 200, r.text
    body = r.json()
    notes = [str(n) for n in (body.get("notes") or [])]
    assert any(n.startswith("policy_denied") for n in notes), notes


# ==========================================================================
# DLP-shaped query -> history redaction (HTTP-visible DLP boundary)
# ==========================================================================

def test_search_dlp_query_flagged_sensitive(user):
    secret = "api_key=sk-live-9f8e7d6c5b4a3210"
    query = f"debug {secret} please"
    r = _search(user, query)
    assert r.status_code == 200, r.text

    # GOV-001+002: the secret-shaped query is DLP-blocked before provider
    # dispatch AND history stores only the redacted form — the raw secret
    # must not appear in ANY returned history field.
    r = user.req("GET", "/api/v4/web/searches")
    assert r.status_code == 200, r.text
    items = r.json()
    assert items, "expected at least one recorded search"
    match = next((i for i in items if i.get("sensitive") is True), None)
    assert match is not None, f"no sensitive record: {items!r}"
    blob = json.dumps(match)
    assert secret not in blob, f"raw secret persisted/returned: {match!r}"
    assert match.get("redacted_query") != match.get("query") or \
        "[redacted]" in str(match.get("query", ""))


def test_search_dlp_private_key_query_redacted(user):
    marker = "-----BEGIN PRIVATE KEY-----"
    r = _search(user, f"rotate {marker} MIIBsecret")
    assert r.status_code == 200, r.text
    r = user.req("GET", "/api/v4/web/searches")
    items = r.json()
    # GOV-002: stored ``query`` is now the redacted form — match on the
    # sensitive flag, then assert no field carries the raw marker/secret.
    match = next((i for i in items if i.get("sensitive") is True), None)
    assert match is not None, f"items={items!r}"
    blob = json.dumps(match)
    assert marker not in blob and "MIIBsecret" not in blob, \
        f"raw credential material persisted: {match!r}"


# ==========================================================================
# misc adversarial: validation + scope
# ==========================================================================

def test_fetch_rejects_empty_and_oversized_url(user):
    r = user.req("POST", "/api/v4/web/fetch", json={"url": ""})
    assert r.status_code == 422

    r = user.req("POST", "/api/v4/web/fetch",
                 json={"url": "https://example.com/" + "a" * 5000})
    assert r.status_code == 422


def test_search_empty_query_422(user):
    r = user.req("POST", "/api/v4/web/search", json={"query": ""})
    assert r.status_code == 422


def test_fetch_cross_workspace_source_not_leaked(client, user, other_user):
    """Sources are workspace-scoped: a second non-admin user sees none of
    the owner's and gets 404 (not 403) on a direct fetch — no existence leak.

    ``user`` is the first registrant (admin); ``other_user`` is a member and
    acts as the owner here so the admin bypass cannot mask the check.
    """
    intruder = register(client, "owis-intruder")   # also a member
    _fetch(other_user, "http://127.0.0.1/")   # blocked fetch still registers
    mine = other_user.req("GET", "/api/v4/web/sources")
    assert mine.status_code == 200
    theirs = intruder.req("GET", "/api/v4/web/sources")
    assert theirs.status_code == 200
    mine_ids = {s["id"] for s in mine.json()}
    for s in theirs.json():
        assert s["id"] not in mine_ids
    if mine_ids:
        sid = next(iter(mine_ids))
        r = intruder.req("GET", f"/api/v4/web/sources/{sid}")
        assert r.status_code == 404
