"""GET /api/account/usage — caller-scoped token/request usage rollup."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from rama_server import observability
from conftest import app_factory, client, register  # noqa: F401


@pytest.fixture(autouse=True)
def _clean_observability():
    observability.reset()
    yield
    observability.reset()


def test_usage_requires_auth(client):  # noqa: F811 - fixture
    r = client.get("/api/account/usage")
    assert r.status_code == 401


def test_usage_shape_and_own_tokens_only(app_factory):  # noqa: F811 - fixture
    with TestClient(app_factory()) as c:
        alice = register(c, "alice_usage")
        bob = register(c, "bob_usage")
        uid_a = alice.data["user_id"]
        uid_b = bob.data["user_id"]

        observability.record_tokens(user_id=uid_a, prompt_tokens=100,
                                    completion_tokens=40)
        observability.record_tokens(user_id=uid_a, prompt_tokens=50,
                                    completion_tokens=10)
        observability.record_tokens(user_id=uid_b, prompt_tokens=999,
                                    completion_tokens=999)
        observability.record_tokens(prompt_tokens=7, completion_tokens=3)  # anonymous

        r = alice.req("GET", "/api/account/usage")
        assert r.status_code == 200, r.text
        body = r.json()

        # stable shape
        assert set(body) == {"tokens", "requests", "period_days"}
        assert set(body["tokens"]) == {"prompt", "completion", "total"}
        assert set(body["requests"]) == {"count", "errors", "avg_ms"}
        assert body["period_days"] == 30

        # alice sees only her own rows — bob's and anonymous are excluded
        assert body["tokens"] == {"prompt": 150, "completion": 50, "total": 200}
        assert body["requests"]["count"] == 2
        # per-user HTTP metrics are not tracked -> nulls, not zeros
        assert body["requests"]["errors"] is None
        assert body["requests"]["avg_ms"] is None

        r2 = bob.req("GET", "/api/account/usage")
        assert r2.status_code == 200, r2.text
        b = r2.json()
        assert b["tokens"] == {"prompt": 999, "completion": 999, "total": 1998}
        assert b["requests"]["count"] == 1
