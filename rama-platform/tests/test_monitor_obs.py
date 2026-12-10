"""Tests for GET /api/admin/monitor/observability.

The endpoint exposes the in-process observability snapshot (request ring
buffer + token ledger). It is admin-only because the token ledger carries
per-user usage data.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from rama_server import observability
from conftest import app_factory, client, register  # noqa: F401

URL = "/api/admin/monitor/observability"


@pytest.fixture(autouse=True)
def _clean_observability():
    observability.reset()
    yield
    observability.reset()


def _users(client: TestClient):
    # First registered user becomes admin (accounts.py bootstrap rule).
    admin = register(client, "monadmin")
    member = register(client, "monmember")
    assert admin.data["is_admin"] is True
    assert member.data["is_admin"] is False
    return admin, member


def test_anonymous_gets_401(client):  # noqa: F811 - fixture
    assert client.get(URL).status_code == 401


def test_member_gets_403(client):  # noqa: F811 - fixture
    _admin, member = _users(client)
    r = member.req("GET", URL)
    assert r.status_code == 403


def test_admin_gets_snapshot(client):  # noqa: F811 - fixture
    admin, _member = _users(client)
    observability.record_tokens(user_id=admin.data["user_id"],
                                 prompt_tokens=100, completion_tokens=40)
    observability.record_tokens(prompt_tokens=7, completion_tokens=3)

    r = admin.req("GET", URL)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"requests", "totals", "tokens"}

    # request ring buffer entries carry only metric fields
    for entry in body["requests"]:
        assert set(entry) == {"ts", "request_id", "method", "path", "status",
                              "duration_ms"}
    assert body["totals"]["count"] >= 1

    tokens = body["tokens"]
    assert tokens["totals"]["requests"] == 2
    assert tokens["totals"]["prompt_tokens"] == 107
    assert tokens["totals"]["completion_tokens"] == 43
    assert tokens["per_user"][admin.data["user_id"]]["prompt_tokens"] == 100
    assert tokens["per_user"]["anonymous"]["prompt_tokens"] == 7
    assert len(tokens["recent"]) == 2


def test_overview_includes_token_totals(client):  # noqa: F811 - fixture
    admin, _member = _users(client)
    observability.record_tokens(prompt_tokens=5, completion_tokens=2)
    r = admin.req("GET", "/api/admin/monitor/overview")
    assert r.status_code == 200, r.text
    assert r.json()["tokens"] == {"requests": 1, "prompt_tokens": 5,
                                  "completion_tokens": 2}


def test_response_contains_no_secrets(client):  # noqa: F811 - fixture
    admin, _member = _users(client)
    r = admin.req("GET", URL)
    assert r.status_code == 200, r.text
    text = r.text
    # session cookie / CSRF / password material must never leak
    assert admin.cookie not in text
    assert admin.csrf not in text
    assert "Correct-Horse" not in text
    # request entries expose paths only — no query strings or headers
    for entry in r.json()["requests"]:
        assert "?" not in entry["path"]
        assert entry["path"].startswith("/api")
