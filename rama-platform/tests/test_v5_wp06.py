"""WP-06 tests — V5 identity/session integration.

Verifies V5 surfaces inherit the EXISTING Principal/session auth (no second
identity system) and that the flag-gated GET /api/v5/session returns the
caller's real identity — or 404/401 when it should.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSWORD, User, register
from rama_server.app import create_app
from rama_server.settings import load_settings


def _settings_with_v5(tmp_path: Path, v5: dict) -> object:
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": v5}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def v5_client(tmp_path):
    """App with v5.identity_links enabled."""
    app = create_app(_settings_with_v5(tmp_path, {"identity_links_v1": True}),
                     frontend_dist=tmp_path / "nodist")
    with TestClient(app) as c:
        yield c


def test_session_requires_auth(client):
    """Unauthenticated → 401 even though the flag is off by default."""
    r = client.get("/api/v5/session")
    assert r.status_code == 401


def test_session_flag_off_is_404(client):
    """Authenticated but flag off → 404 (surface not available)."""
    u = register(client, "wp06off")
    r = u.req("GET", "/api/v5/session")
    assert r.status_code == 404


def test_session_flag_on_still_requires_auth(v5_client):
    """Sanity: with flag ON, unauthenticated is still 401 (auth not bypassed)."""
    r = v5_client.get("/api/v5/session")
    assert r.status_code == 401


def test_session_via_api_key(v5_client):
    """API-key principals get via='api_key', scopes, and NO csrf_token."""
    u = register(v5_client, "wp06key")
    key = u.req("POST", "/api/account/api-keys",
                json={"name": "k", "scopes": ["chat"]}).json()["key"]
    v5_client.cookies.clear()   # drop session cookie — prove key auth alone
    r = v5_client.get("/api/v5/session",
                      headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["via"] == "api_key"
    assert body["user_id"] == u.data["user_id"]
    assert "csrf_token" not in body or body.get("csrf_token") is None
    assert "chat" in (body.get("scopes") or [])


def test_session_returns_real_identity(v5_client):
    u = register(v5_client, "wp06user")
    r = u.req("GET", "/api/v5/session")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user_id"] == u.data["user_id"]
    assert body["username"] == "wp06user"
    assert body["via"] == "session"
    expected_role = "admin" if u.data.get("is_admin") else "user"
    assert body["role"] == expected_role
    assert body["scopes"] == []
    # session principals get their CSRF token back (same as /api/auth/me)
    assert body["csrf_token"] == u.csrf
    assert body["flag"] == "v5.identity_links"
    # must NOT leak credential material
    assert "token" not in body and "password" not in body


def test_session_identity_matches_auth_me(v5_client):
    """The V5 session view must agree with the canonical /api/auth/me."""
    u = register(v5_client, "wp06me")
    me = u.req("GET", "/api/auth/me").json()
    v5 = u.req("GET", "/api/v5/session").json()
    assert v5["user_id"] == me["user"]["user_id"]
    assert v5["via"] == me["via"]
    assert v5["csrf_token"] == me["csrf_token"]


def test_session_does_not_authenticate_other_user(v5_client):
    """A second user's session must not see the first user's identity."""
    u1 = register(v5_client, "wp06a")
    v5_client.cookies.clear()
    u2 = register(v5_client, "wp06b")
    body = u2.req("GET", "/api/v5/session").json()
    assert body["user_id"] == u2.data["user_id"] != u1.data["user_id"]


def test_v5_resource_resolve_still_requires_auth(client):
    """Regression: existing V5 endpoints keep require_user (401 unauth)."""
    for path in ("/api/v5/flags", "/api/v5/urn/parse?urn=rama://document/x",
                 "/api/v5/resources/resolve?urn=rama://document/x"):
        r = client.get(path)
        assert r.status_code == 401, path
