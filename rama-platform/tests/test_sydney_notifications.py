"""Sydney notifications v1 tests (sydney_notifications_v1 flag).

Covers the NotificationService store (emit/list/read/unread-count,
cross-user isolation), the /api/sydney/notifications endpoints, flag-off
404s, and the public emit helpers (emit_notification /
notify_canvas_comment). Emit call-site wiring into canvas/jobs is deferred
— see sydney/notifications/__init__.py docstring.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.sydney.notifications.service import (
    NotificationService, emit_notification, notify_canvas_comment)

from conftest import register


# ---- fixtures ---------------------------------------------------------------

@pytest.fixture
def ntf_settings(tmp_path):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": {"sydney_notifications_v1": True}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def ntf_client(tmp_path, ntf_settings):
    with TestClient(create_app(ntf_settings, frontend_dist=tmp_path / "nodist")) as c:
        yield c


def _uid(u) -> str:
    return u.data["user_id"]


# ---- service unit tests -------------------------------------------------------

def test_service_notify_list_read_unread(tmp_path):
    svc = NotificationService(tmp_path / "ntf.sqlite3")
    n1 = svc.notify("u1", "canvas.comment", "Hello", "Body text", link="/x")
    n2 = svc.notify("u1", "job.done", "Job finished")
    assert n1["id"].startswith("ntf_") and n1["unread"] is True
    assert n1["link"] == "/x" and n1["read_at"] is None

    items = svc.list("u1")
    assert [n["id"] for n in items] == [n2["id"], n1["id"]]  # newest first
    assert svc.unread_count("u1") == 2

    # mark_read is idempotent and returns the row
    r1 = svc.mark_read(n1["id"], "u1")
    assert r1["read_at"] is not None and r1["unread"] is False
    assert svc.mark_read(n1["id"], "u1")["read_at"] == r1["read_at"]
    assert svc.unread_count("u1") == 1

    # unread_only filter
    unread = svc.list("u1", unread_only=True)
    assert [n["id"] for n in unread] == [n2["id"]]

    # mark_all_read
    assert svc.mark_all_read("u1") == 1
    assert svc.unread_count("u1") == 0
    assert svc.mark_all_read("u1") == 0
    svc.close()


def test_service_cross_user_isolation(tmp_path):
    svc = NotificationService(tmp_path / "ntf.sqlite3")
    mine = svc.notify("alice", "k", "Mine")
    svc.notify("bob", "k", "Bobs")

    assert [n["id"] for n in svc.list("alice")] == [mine["id"]]
    assert svc.unread_count("alice") == 1
    assert svc.unread_count("bob") == 1

    # bob cannot mark alice's notification read
    with pytest.raises(KeyError):
        svc.mark_read(mine["id"], "bob")
    assert svc.unread_count("alice") == 1

    # mark_all_read is user-scoped
    assert svc.mark_all_read("bob") == 1
    assert svc.unread_count("alice") == 1
    assert svc.unread_count("bob") == 0
    svc.close()


def test_service_validation(tmp_path):
    svc = NotificationService(tmp_path / "ntf.sqlite3")
    with pytest.raises(ValueError):
        svc.notify("", "k", "t")
    with pytest.raises(ValueError):
        svc.notify("u", "", "t")
    with pytest.raises(ValueError):
        svc.notify("u", "k", "   ")
    svc.close()


# ---- emit helpers --------------------------------------------------------------

def _fake_app_state(flag_on: bool, tmp_path: Path):
    rt = SimpleNamespace(flags={"sydney_notifications_v1": flag_on})
    return SimpleNamespace(sydney=rt, settings=SimpleNamespace(data_root=tmp_path),
                           notifications_service=None)


def test_emit_notification_flag_off_noop(tmp_path):
    st = _fake_app_state(False, tmp_path)
    assert emit_notification(st, "u1", "k", "t") is None
    assert not (tmp_path / "sydney_notifications.sqlite3").exists()


def test_emit_notification_creates_and_lists(tmp_path):
    st = _fake_app_state(True, tmp_path)
    n = emit_notification(st, "u1", "job.done", "Done", body="b", link="/l")
    assert n and n["kind"] == "job.done"
    # second emit reuses the cached service (same sqlite file)
    n2 = emit_notification(st, "u1", "k2", "T2")
    assert n2["id"] != n["id"]
    assert st.notifications_service.unread_count("u1") == 2
    # emit never raises on bad input — returns None
    assert emit_notification(st, "", "k", "t") is None


def test_notify_canvas_comment_rule(tmp_path):
    st = _fake_app_state(True, tmp_path)
    owner = {"user_id": "owner1"}
    # commenter == owner -> no notification (v1 canvas is owner-only anyway)
    assert notify_canvas_comment(st, owner, "owner1", "p1", "i1", "hi") is None
    # different commenter -> owner gets notified
    n = notify_canvas_comment(st, owner, "commenter9", "p1", "i1",
                              "please check this claim")
    assert n is not None
    assert n["user_id"] == "owner1" and n["kind"] == "canvas.comment"
    assert "commenter9" in n["body"]
    # flag off -> no-op even for a different commenter
    st_off = _fake_app_state(False, tmp_path / "off")
    assert notify_canvas_comment(st_off, owner, "other", "p1", "i1", "x") is None


# ---- API tests ------------------------------------------------------------------

def test_notifications_require_auth(client):
    assert client.get("/api/sydney/notifications").status_code == 401
    assert client.post("/api/sydney/notifications/x/read").status_code == 401
    assert client.post("/api/sydney/notifications/read-all").status_code == 401


def test_notifications_flag_off_404(client):
    u = register(client, "ntfoff")
    assert u.req("GET", "/api/sydney/notifications").status_code == 404
    assert u.req("POST", "/api/sydney/notifications/read-all").status_code == 404
    assert u.req("POST", "/api/sydney/notifications/x/read").status_code == 404


def test_notifications_flag_in_config(client):
    # default flags include sydney_notifications_v1: public config reports it
    body = client.get("/api/sydney/config").json()
    assert body["flags"]["sydney_notifications_v1"] is False


def test_notifications_api_flow(ntf_client):
    u = register(ntf_client, "ntfuser")
    other = register(ntf_client, "ntfother")
    uid = _uid(u)

    # emit directly into the app's notification store via the public helper
    app_state = ntf_client.app.state
    n1 = emit_notification(app_state, uid, "canvas.comment", "Comment",
                           body="someone commented", link="/canvas")
    n2 = emit_notification(app_state, uid, "job.done", "Job done")
    emit_notification(app_state, _uid(other), "job.done", "Not yours")
    assert n1 and n2

    # list + unread_count
    r = u.req("GET", "/api/sydney/notifications")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["unread_count"] == 2
    assert [n["id"] for n in body["notifications"]] == [n2["id"], n1["id"]]

    # unread_only filter
    r = u.req("GET", "/api/sydney/notifications?unread_only=true")
    assert len(r.json()["notifications"]) == 2
    svc = app_state.notifications_service
    svc.mark_read(n1["id"], uid)
    r = u.req("GET", "/api/sydney/notifications?unread_only=true")
    assert [n["id"] for n in r.json()["notifications"]] == [n2["id"]]

    # mark one read via API
    r = u.req("POST", f"/api/sydney/notifications/{n2['id']}/read")
    assert r.status_code == 200, r.text
    assert r.json()["unread"] is False
    r = u.req("GET", "/api/sydney/notifications")
    assert r.json()["unread_count"] == 0

    # re-emit then read-all
    emit_notification(app_state, uid, "k", "Again")
    emit_notification(app_state, uid, "k", "Again2")
    r = u.req("POST", "/api/sydney/notifications/read-all")
    assert r.status_code == 200, r.text
    assert r.json()["marked"] == 2
    assert r.json()["unread_count"] == 0

    # cross-user isolation: other user sees only their own row
    r = other.req("GET", "/api/sydney/notifications")
    assert r.json()["unread_count"] == 1
    assert all(n["user_id"] == _uid(other)
               for n in r.json()["notifications"])
    # cannot mark u's notification read (404, not 403 — no existence leak)
    r = other.req("POST", f"/api/sydney/notifications/{n1['id']}/read")
    assert r.status_code == 404


def test_notifications_mutation_requires_csrf(ntf_client):
    u = register(ntf_client, "ntfcsrf")
    ntf_client.cookies.clear()
    ntf_client.cookies.set("rama_session", u.cookie)
    r = ntf_client.post("/api/sydney/notifications/read-all")
    assert r.status_code == 403
