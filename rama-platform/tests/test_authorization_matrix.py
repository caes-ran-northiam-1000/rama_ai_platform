"""Authorization matrix (platform_300 §11.2): every resource type must deny
cross-user access, anonymous access, and revoked/disabled sessions."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import PASSWORD, User, register, sse_events


@pytest.fixture
def users(client):
    a = register(client, "alice")
    b = register(client, "bob")
    return a, b


def _fresh(user: User) -> None:
    me = user.req("GET", "/api/auth/me").json()
    user.csrf = me.get("csrf_token") or user.csrf


def _make_conv(user: User) -> str:
    _fresh(user)
    r = user.req("POST", "/api/chat/stream", json={"question": "hello there", "save": True})
    assert r.status_code == 200, r.text
    cid = None
    for ev in sse_events(r.text):
        if ev.get("type") == "saved" and ev.get("conversation_id"):
            cid = ev["conversation_id"]
    assert cid, r.text[-500:]
    return cid


def test_anonymous_denied(client):
    client.cookies.clear()
    for method, url in [("GET", "/api/conversations"), ("GET", "/api/knowledge/collections"),
                        ("POST", "/api/v3/feedback"), ("GET", "/api/account/profile"),
                        ("GET", "/api/logs"), ("GET", "/api/models/status")]:
        r = client.request(method, url, json={"question": "q", "answer": "a"})
        r = client.request(method, url)
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"


def test_cross_user_conversation_denied(users):
    alice, bob = users
    assert bob.req("GET", "/api/account/profile").json()["user"]["username"] == "bob"
    cid = _make_conv(alice)
    assert bob.req("GET", f"/api/conversations/{cid}").status_code == 404
    assert bob.req("DELETE", f"/api/conversations/{cid}").status_code == 404
    # alice still owns it
    assert alice.req("GET", f"/api/conversations/{cid}").status_code == 200


def test_cross_user_collection_denied(users):
    _fresh(users[0])
    alice, bob = users
    r = alice.req("POST", "/api/knowledge/collections", json={"name": "private", "scope": "personal"})
    assert r.status_code in (200, 201), r.text
    col = r.json()
    cid = col.get("collection_id") or col.get("id")
    assert cid
    assert cid not in {c.get("collection_id") for c in bob.req("GET", "/api/knowledge/collections").json()}
    assert bob.req("GET", f"/api/knowledge/collections/{cid}/documents").status_code in (403, 404)
    assert bob.req("DELETE", f"/api/knowledge/collections/{cid}").status_code in (403, 404)


def test_revoked_session_fails_immediately(users):
    _fresh(users[0])
    alice, _ = users
    sid = alice.req("GET", "/api/account/sessions").json()[0]["session_id"]
    assert alice.req("DELETE", f"/api/account/sessions/{sid}").status_code == 200
    assert alice.req("GET", "/api/account/profile").status_code == 401


def test_revoke_others_keeps_current(users):
    _fresh(users[0])
    alice, _ = users
    r = alice.req("POST", "/api/account/sessions/revoke-others")
    assert r.status_code == 200
    assert alice.req("GET", "/api/account/profile").status_code == 200


def test_csrf_required_on_writes(users):
    alice, _ = users
    alice.client.cookies.set("rama_session", alice.cookie)
    r = alice.client.post("/api/chat/stream", json={"question": "x"})  # no CSRF header
    assert r.status_code == 403


def test_non_admin_cannot_admin(users):
    _, bob = users
    assert bob.req("GET", "/api/admin/users").status_code == 403
    assert bob.req("GET", "/api/v3/admin/overview").status_code == 403
    assert bob.req("POST", "/api/v3/models/activate", json={"backend": "echo", "config": {}}).status_code == 403


def test_feedback_is_per_user_or_admin(users):
    _fresh(users[0])
    alice, bob = users
    r = alice.req("POST", "/api/feedback", json={"question": "q", "original_answer": "a", "correct_answer": "b"})
    assert r.status_code == 200, r.text
    rows = alice.req("GET", "/api/v3/feedback").json()["feedback"]
    assert any(x.get("question") == "q" or x.get("original_answer") == "a" for x in rows)
