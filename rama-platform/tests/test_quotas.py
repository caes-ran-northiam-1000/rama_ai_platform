"""Tests for ``rama_server.quotas``: per-user daily token budgets (Phase 4).

Config-driven via ``server.quotas.daily_token_budget`` (``None``/absent =
unlimited), overridable by ``RAMA_QUOTAS_DAILY_TOKEN_BUDGET``. Usage comes
from the observability ``TokenLedger``; enforcement happens in
``POST /api/chat/stream`` (429) and is reported by ``GET /api/account/quota``.

The token ledger is a module-level singleton shared across apps in the same
pytest process, so every test resets it via the autouse fixture below.
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from rama_server import observability, quotas

from conftest import app_factory, client, make_settings, register  # noqa: F401


@pytest.fixture(autouse=True)
def _clean_ledger():
    observability.reset()
    yield
    observability.reset()


# ---- helpers ---------------------------------------------------------------

def _seed(user_id: str, prompt: int = 0, completion: int = 0) -> None:
    """Record token usage for ``user_id`` in the shared observability ledger."""
    observability.record_tokens(user_id=user_id, prompt_tokens=prompt,
                                completion_tokens=completion)


def _chat(u, question: str = "hello there"):
    return u.req("POST", "/api/chat/stream", json={"question": question})


# ---- config / unit-level ---------------------------------------------------

def test_daily_token_budget_parsing(tmp_path):
    # absent -> unlimited
    assert quotas.daily_token_budget(make_settings(tmp_path)) is None
    # string/int values coerce; negatives and junk -> unlimited
    s = make_settings(tmp_path, quotas={"daily_token_budget": "500"})
    assert quotas.daily_token_budget(s) == 500
    s = make_settings(tmp_path, quotas={"daily_token_budget": -5})
    assert quotas.daily_token_budget(s) is None
    s = make_settings(tmp_path, quotas={"daily_token_budget": "not-a-number"})
    assert quotas.daily_token_budget(s) is None
    s = make_settings(tmp_path, quotas={"daily_token_budget": 0})
    assert quotas.daily_token_budget(s) == 0


def test_env_override_beats_config(tmp_path, monkeypatch):
    s = make_settings(tmp_path, quotas={"daily_token_budget": 100})
    monkeypatch.setenv("RAMA_QUOTAS_DAILY_TOKEN_BUDGET", "42")
    assert quotas.daily_token_budget(s) == 42
    # empty env var = no override -> config value wins again
    monkeypatch.setenv("RAMA_QUOTAS_DAILY_TOKEN_BUDGET", "")
    assert quotas.daily_token_budget(s) == 100


def test_quota_check_shape_and_window(tmp_path):
    s = make_settings(tmp_path, quotas={"daily_token_budget": 100})
    before = time.time()
    q = quotas.quota_check(s, "u1")
    after = time.time()
    assert q == {"allowed": True, "used": 0, "budget": 100,
                 "reset_at": pytest.approx(before + 86400, abs=2)}
    # reset_at sits ~24h out (rolling window), not a midnight boundary
    assert before + 86300 < q["reset_at"] < after + 86500


def test_quota_check_boundary_and_zero_budget(tmp_path):
    s = make_settings(tmp_path, quotas={"daily_token_budget": 100})
    _seed("u1", prompt=60, completion=40)  # used == budget -> denied
    q = quotas.quota_check(s, "u1")
    assert q["used"] == 100 and q["allowed"] is False
    # budget 0 denies even with zero usage (used < 0 is never true)
    s0 = make_settings(tmp_path, quotas={"daily_token_budget": 0})
    q0 = quotas.quota_check(s0, "u2")
    assert q0["budget"] == 0 and q0["allowed"] is False


# ---- /api/account/quota endpoint -------------------------------------------

def test_quota_endpoint_requires_auth(client):  # noqa: F811 - fixture
    assert client.get("/api/account/quota").status_code == 401


def test_quota_endpoint_shape_and_unlimited_default(client):  # noqa: F811
    u = register(client, "quota_user")
    _seed(u.data["user_id"], prompt=1234, completion=56)
    r = u.req("GET", "/api/account/quota")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"allowed", "used", "budget", "reset_at"}
    assert body["allowed"] is True          # no budget configured -> unlimited
    assert body["budget"] is None
    assert body["used"] == 1290             # prompt + completion
    assert isinstance(body["reset_at"], int)


def test_quota_endpoint_reflects_budget(app_factory):
    with TestClient(app_factory(quotas={"daily_token_budget": 500})) as c:
        u = register(c, "quota_bob")
        _seed(u.data["user_id"], prompt=600)
        body = u.req("GET", "/api/account/quota").json()
        assert body["budget"] == 500
        assert body["used"] == 600
        assert body["allowed"] is False


# ---- chat stream enforcement -------------------------------------------------

def test_chat_allowed_under_budget(app_factory):
    with TestClient(app_factory(quotas={"daily_token_budget": 100_000})) as c:
        u = register(c, "under_budget")
        _seed(u.data["user_id"], prompt=10, completion=10)
        r = _chat(u)
        assert r.status_code == 200, r.text
        assert "event: done" in r.text or '"type": "done"' in r.text


def test_chat_denied_over_budget_429(app_factory):
    with TestClient(app_factory(quotas={"daily_token_budget": 50})) as c:
        u = register(c, "over_budget")
        _seed(u.data["user_id"], prompt=30, completion=30)  # used == 60 > 50
        r = _chat(u)
        assert r.status_code == 429, r.text
        body = r.json()
        assert body["detail"] == "Daily token quota exceeded."
        quota = body["quota"]
        assert quota["used"] == 60
        assert quota["budget"] == 50
        assert abs(quota["reset_at"] - (time.time() + 86400)) < 60
        # the denial is consistent with the status endpoint
        status = u.req("GET", "/api/account/quota").json()
        assert status["allowed"] is False and status["used"] == 60


def test_chat_unlimited_despite_huge_usage(app_factory):
    """Default config (no quotas key) never returns quota 429."""
    with TestClient(app_factory()) as c:
        u = register(c, "unlimited")
        _seed(u.data["user_id"], prompt=10_000_000)
        r = _chat(u)
        assert r.status_code == 200, r.text


def test_quota_per_user_isolation(app_factory):
    with TestClient(app_factory(quotas={"daily_token_budget": 100})) as c:
        alice = register(c, "alice_q")
        bob = register(c, "bob_q")
        _seed(alice.data["user_id"], prompt=150)  # alice over budget

        alice_status = alice.req("GET", "/api/account/quota").json()
        bob_status = bob.req("GET", "/api/account/quota").json()
        assert alice_status["allowed"] is False and alice_status["used"] == 150
        assert bob_status["allowed"] is True and bob_status["used"] == 0

        assert _chat(alice).status_code == 429
        assert _chat(bob).status_code == 200


def test_quota_env_override_enforced(app_factory, monkeypatch):
    monkeypatch.setenv("RAMA_QUOTAS_DAILY_TOKEN_BUDGET", "10")
    with TestClient(app_factory()) as c:  # no quotas key in config
        u = register(c, "env_quota")
        _seed(u.data["user_id"], prompt=11)
        r = _chat(u)
        assert r.status_code == 429
        assert r.json()["quota"]["budget"] == 10


def test_guest_chat_exempt_from_quota(app_factory):
    """Guests have no stable user_id in the ledger and are bounded by the
    tighter guest rate limit instead — quota_check is skipped for them."""
    with TestClient(app_factory(guest_chat=True,
                                quotas={"daily_token_budget": 1})) as c:
        c.cookies.clear()
        r = c.post("/api/chat/stream", json={"question": "hi guest"})
        assert r.status_code == 200, r.text
