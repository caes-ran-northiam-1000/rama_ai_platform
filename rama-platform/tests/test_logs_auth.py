"""Auth + scoping tests for GET /api/logs/stream (SSE activity tail).

Siblings (list/facets/summary/export) use ``require_user`` and scope rows to
the caller unless admin. The stream must behave identically: anonymous -> 401,
member -> own rows only, admin -> all rows. ``?duration=N`` bounds the
otherwise-infinite stream so TestClient can read it to completion.
"""
from __future__ import annotations

import time

import pytest

from conftest import User, register, sse_events

ADMIN_MARKER = "LOGS_AUTH_ADMIN_ONLY"
MEMBER_MARKER = "LOGS_AUTH_MEMBER_ONLY"


@pytest.fixture
def users(client):
    # First registered user becomes admin (accounts.py bootstrap rule).
    admin = register(client, "logsadmin")
    member = register(client, "logsmember")
    assert admin.data["is_admin"] is True
    assert member.data["is_admin"] is False
    return admin, member


def _seed(client, user_id: str, username: str, action: str) -> None:
    client.app.state.platform.record_activity(
        ts=time.time(), user_id=user_id, username=username, via="test",
        method="GET", path="/api/logs/stream", category="test",
        action=action, status=200)


def _stream_actions(user: User, duration: float = 2.0,
                    after_id: int = 0) -> set[str]:
    r = user.req("GET", "/api/logs/stream",
                 params={"duration": duration, "after_id": after_id})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    return {ev.get("action") for ev in sse_events(r.text) if ev.get("action")}


def test_stream_anonymous_denied(client):
    client.cookies.clear()
    r = client.get("/api/logs/stream")
    assert r.status_code == 401


def test_stream_member_scoped_to_self(users, client):
    admin, member = users
    _seed(client, admin.data["user_id"], "logsadmin", ADMIN_MARKER)
    _seed(client, member.data["user_id"], "logsmember", MEMBER_MARKER)
    actions = _stream_actions(member)
    assert MEMBER_MARKER in actions
    assert ADMIN_MARKER not in actions


def test_stream_admin_sees_all(users, client):
    admin, member = users
    _seed(client, admin.data["user_id"], "logsadmin", ADMIN_MARKER)
    _seed(client, member.data["user_id"], "logsmember", MEMBER_MARKER)
    actions = _stream_actions(admin)
    assert ADMIN_MARKER in actions
    assert MEMBER_MARKER in actions


def test_stream_resumes_after_last_seen_id(users, client):
    admin, member = users
    _seed(client, admin.data["user_id"], "logsadmin", ADMIN_MARKER)
    _seed(client, member.data["user_id"], "logsmember", MEMBER_MARKER)
    cursor = client.app.state.platform.query_activity(admin=True, limit=1)[0]["id"]
    fresh_marker = "LOGS_AUTH_FRESH_AFTER_CURSOR"
    _seed(client, member.data["user_id"], "logsmember", fresh_marker)

    actions = _stream_actions(member, after_id=cursor)
    assert actions == {fresh_marker}
