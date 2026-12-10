"""Sydney org-shared canvas/intel access + notification emit wiring tests.

Covers the ``sydney_orgs_v1`` extension of canvas and intel routers to
org-shared projects (member read / org-admin write matrix, non-member 404,
flag-off owner-only), canvas-comment notifications to the project owner,
and WorkerPool job complete/fail notifications + observability emits.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.sydney.notifications.service import NotificationService
from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
from rama_server.sydney.platform_hardening.sydney_workers import WorkerPool

from conftest import PASSWORD, User, register


SHARED_FLAGS = {
    "sydney_orgs_v1": True,
    "sydney_projects_v1": True,
    "sydney_documents_v1": True,
    "sydney_canvas_v1": True,
    "sydney_intel_v1": True,
    "sydney_summaries_v1": True,
    "sydney_notifications_v1": True,
}


def make_settings(tmp_path: Path, flags: dict):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": flags}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def shared_factory(tmp_path):
    def build(flags: dict | None = None):
        return create_app(make_settings(tmp_path, flags or SHARED_FLAGS),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def client(shared_factory):
    with TestClient(shared_factory()) as c:
        yield c


def _uid(u) -> str:
    return u.data["user_id"]


def _org(u, name="Acme"):
    r = u.req("POST", "/api/sydney/orgs", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["org_id"]


def _add(owner, org_id, user, role="member"):
    r = owner.req("POST", f"/api/sydney/orgs/{org_id}/members",
                  json={"user_id": _uid(user), "role": role})
    assert r.status_code == 200, r.text


BASE = "/api/sydney/workspace/projects"


def _shared_project(u_owner, org_id, title="Shared"):
    r = u_owner.req("POST", BASE, json={"title": title, "org_id": org_id})
    assert r.status_code == 200, r.text
    return r.json()["project_id"]


def _shared_setup(client):
    """owner+member+admin+outsider in one org with a shared project."""
    owner = register(client, "ocowner")
    member = register(client, "ocmember")
    admin = register(client, "ocadmin")
    outsider = register(client, "ocoutsider")
    org_id = _org(owner)
    _add(owner, org_id, member, "member")
    _add(owner, org_id, admin, "admin")
    pid = _shared_project(owner, org_id)
    return owner, member, admin, outsider, org_id, pid


# ---- canvas org access ---------------------------------------------------------

def test_canvas_org_member_read(client):
    owner, member, admin, outsider, org_id, pid = _shared_setup(client)

    # owner seeds the canvas (owner scope)
    r = owner.req("PUT", f"{BASE}/{pid}/canvas",
                  json={"items": [{"type": "claim", "text": "org claim"}]})
    assert r.status_code == 200, r.text

    # member + admin read the shared canvas (owner-scoped row)
    for u in (member, admin):
        r = u.req("GET", f"{BASE}/{pid}/canvas")
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        assert len(items) == 1 and items[0]["text"] == "org claim"

    # non-member gets 404 on read and write
    assert outsider.req("GET", f"{BASE}/{pid}/canvas").status_code == 404
    assert outsider.req("PUT", f"{BASE}/{pid}/canvas",
                        json={"items": []}).status_code == 404


def test_canvas_org_write_matrix(client):
    owner, member, admin, outsider, org_id, pid = _shared_setup(client)
    r = owner.req("PUT", f"{BASE}/{pid}/canvas",
                  json={"items": [{"id": "claim-1", "type": "claim",
                                   "text": "seed"}]})
    assert r.status_code == 200, r.text

    # plain member: all writes 403
    assert member.req("PUT", f"{BASE}/{pid}/canvas",
                      json={"items": []}).status_code == 403
    assert member.req("POST",
                      f"{BASE}/{pid}/canvas/claims/claim-1/evidence",
                      json={"note": "x"}).status_code == 403
    assert member.req("POST",
                      f"{BASE}/{pid}/canvas/items/claim-1/comments",
                      json={"text": "hi"}).status_code == 403
    assert member.req("DELETE",
                      f"{BASE}/{pid}/canvas/items/claim-1/comments/c1"
                      ).status_code == 403

    # org admin: writes allowed (same owner scope)
    r = admin.req("PUT", f"{BASE}/{pid}/canvas",
                  json={"items": [{"id": "claim-1", "type": "claim",
                                   "text": "admin edit"}]})
    assert r.status_code == 200, r.text
    r = admin.req("POST",
                  f"{BASE}/{pid}/canvas/claims/claim-1/evidence",
                  json={"note": "admin evidence"})
    assert r.status_code == 200, r.text
    r = admin.req("POST",
                  f"{BASE}/{pid}/canvas/items/claim-1/comments",
                  json={"text": "admin comment"})
    assert r.status_code == 200, r.text
    # comment is attributed to the actual commenter, not the owner
    assert r.json()["comment"]["user_id"] == _uid(admin)

    # member still reads the admin-updated canvas
    r = member.req("GET", f"{BASE}/{pid}/canvas")
    assert r.status_code == 200
    assert r.json()["items"][0]["text"] == "admin edit"

    # non-member writes 404 everywhere
    for method, url, kw in [
        ("PUT", f"{BASE}/{pid}/canvas", {"json": {"items": []}}),
        ("POST", f"{BASE}/{pid}/canvas/claims/claim-1/evidence",
         {"json": {"note": "x"}}),
        ("POST", f"{BASE}/{pid}/canvas/items/claim-1/comments",
         {"json": {"text": "x"}}),
    ]:
        assert outsider.req(method, url, **kw).status_code == 404, url


def test_canvas_orgs_flag_off_owner_only(shared_factory):
    """Same data root, second app with sydney_orgs_v1 OFF: the org-shared
    project still exists on disk, but canvas access falls back to
    strictly owner-only (member -> 404)."""
    # app 1: all flags on — create org + shared project + canvas content
    with TestClient(shared_factory(SHARED_FLAGS)) as c1:
        owner = register(c1, "offowner")
        member = register(c1, "offmember")
        org_id = _org(owner)
        _add(owner, org_id, member, "member")
        pid = _shared_project(owner, org_id)
        r = owner.req("PUT", f"{BASE}/{pid}/canvas",
                      json={"items": [{"type": "note", "text": "secret"}]})
        assert r.status_code == 200, r.text

    flags = {k: v for k, v in SHARED_FLAGS.items() if k != "sydney_orgs_v1"}
    with TestClient(shared_factory(flags)) as c2:
        # same users_store + secret key -> sessions carry over; re-auth via
        # login to get fresh User wrappers bound to c2
        def login(username):
            r = c2.post("/api/auth/login",
                        json={"username": username, "password": PASSWORD})
            assert r.status_code == 200, r.text
            body = r.json()
            cookie = c2.cookies.get("rama_session")
            assert cookie
            return User(c2, username, body["csrf_token"], cookie,
                        body["user"])

        member2 = login("offmember")
        owner2 = login("offowner")
        # flag off -> member gets 404 even though the project row is shared
        assert member2.req("GET", f"{BASE}/{pid}/canvas").status_code == 404
        assert member2.req("PUT", f"{BASE}/{pid}/canvas",
                           json={"items": []}).status_code == 404
        # owner still has full access
        r = owner2.req("GET", f"{BASE}/{pid}/canvas")
        assert r.status_code == 200, r.text
        assert r.json()["items"][0]["text"] == "secret"


# ---- intel org access ------------------------------------------------------------

def test_intel_org_member_read(client):
    owner, member, admin, outsider, org_id, pid = _shared_setup(client)
    # owner uploads two docs so intel heuristics have content
    for name, body in (("a.txt", "In 1998 the treaty was signed. In 2001 it was amended."),
                       ("b.txt", "A 2003 accord created a patrol area.")):
        r = owner.req("POST", f"{BASE}/{pid}/documents",
                      files={"file": (name, body.encode())})
        assert r.status_code == 200, r.text

    # member can run read-only intel endpoints on the shared project
    r = member.req("GET", f"{BASE}/{pid}/findings")
    assert r.status_code == 200, r.text
    r = member.req("POST", f"{BASE}/{pid}/timeline", json={})
    assert r.status_code == 200, r.text
    r = member.req("POST", f"{BASE}/{pid}/contradictions", json={})
    assert r.status_code == 200, r.text
    r = member.req("POST", f"{BASE}/{pid}/compare", json={})
    assert r.status_code == 200, r.text

    # non-member 404 on all intel endpoints
    for method, url in [
        ("GET", f"{BASE}/{pid}/findings"),
        ("POST", f"{BASE}/{pid}/timeline"),
        ("POST", f"{BASE}/{pid}/contradictions"),
        ("POST", f"{BASE}/{pid}/compare"),
    ]:
        r = outsider.req(method, url, json={} if method == "POST" else None)
        assert r.status_code == 404, f"{method} {url} -> {r.status_code}"


# ---- canvas comment notifications -------------------------------------------------

def _notifications(u):
    r = u.req("GET", "/api/sydney/notifications")
    assert r.status_code == 200, r.text
    return r.json()


def test_canvas_comment_notifies_owner(client):
    owner, member, admin, outsider, org_id, pid = _shared_setup(client)
    owner.req("PUT", f"{BASE}/{pid}/canvas",
              json={"items": [{"id": "note-1", "type": "note", "text": "n"}]})

    # org admin (write role, different user) comments -> owner notified
    r = admin.req("POST", f"{BASE}/{pid}/canvas/items/note-1/comments",
                  json={"text": "please review this"})
    assert r.status_code == 200, r.text

    body = _notifications(owner)
    kinds = [n["kind"] for n in body["notifications"]]
    assert "canvas.comment" in kinds
    ntf = next(n for n in body["notifications"]
               if n["kind"] == "canvas.comment")
    assert ntf["unread"] is True
    assert _uid(admin) in ntf["body"] or "admin" in ntf["body"]

    # admin does NOT get a notification for their own comment
    assert all(n["kind"] != "canvas.comment"
               for n in _notifications(admin)["notifications"])

    # owner commenting on their own canvas -> no new notification
    before = _notifications(owner)["unread_count"]
    r = owner.req("POST", f"{BASE}/{pid}/canvas/items/note-1/comments",
                  json={"text": "self note"})
    assert r.status_code == 200, r.text
    assert _notifications(owner)["unread_count"] == before


def test_canvas_comment_notification_flag_off(shared_factory):
    flags = {k: v for k, v in SHARED_FLAGS.items()
             if k != "sydney_notifications_v1"}
    with TestClient(shared_factory(flags)) as c:
        owner = register(c, "nfowner")
        admin = register(c, "nfadmin")
        org_id = _org(owner)
        _add(owner, org_id, admin, "admin")
        pid = _shared_project(owner, org_id)
        owner.req("PUT", f"{BASE}/{pid}/canvas",
                  json={"items": [{"id": "i1", "type": "note", "text": "x"}]})
        r = admin.req("POST", f"{BASE}/{pid}/canvas/items/i1/comments",
                      json={"text": "hi"})
        assert r.status_code == 200, r.text
        # notifications flag off -> endpoint 404, nothing stored
        assert owner.req("GET", "/api/sydney/notifications").status_code == 404


# ---- worker job notifications + observability --------------------------------------

def _wait_status(store: JobStore, job_id: str, wanted: set[str],
                 timeout: float = 5.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = store.get(job_id).status
        if status in wanted:
            return status
        time.sleep(0.05)
    return store.get(job_id).status


def _fake_app_state(tmp_path: Path, flag_on: bool = True):
    return SimpleNamespace(
        sydney=SimpleNamespace(
            flags={"sydney_notifications_v1": flag_on}),
        settings=SimpleNamespace(data_root=tmp_path),
        notifications_service=None)


def test_worker_job_complete_notification(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    st = _fake_app_state(tmp_path)
    pool = WorkerPool(
        store, {"echo": lambda payload: {"ok": True}},
        workers=1, app_state=st)
    store.enqueue("echo", {"user_id": "user-1", "v": 1})
    pool.start()
    try:
        job_id = store.list_jobs()[0].job_id
        assert _wait_status(store, job_id, {"succeeded"}) == "succeeded"
    finally:
        pool.stop()
        store.close()

    svc = NotificationService(tmp_path / "sydney_notifications.sqlite3")
    items = svc.list("user-1")
    svc.close()
    assert len(items) == 1
    assert items[0]["kind"] == "job" and items[0]["title"] == "Job completed"
    assert items[0]["unread"] is True


def test_worker_job_fail_notification(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    st = _fake_app_state(tmp_path)

    def boom(payload):
        raise RuntimeError("kaput")

    pool = WorkerPool(store, {"boom": boom}, workers=1, app_state=st)
    # max_attempts=1 so the failure is terminal, not retried
    store.enqueue("boom", {"user_id": "user-2"}, max_attempts=1)
    pool.start()
    try:
        job_id = store.list_jobs()[0].job_id
        assert _wait_status(store, job_id, {"failed"}) == "failed"
    finally:
        pool.stop()
        store.close()

    svc = NotificationService(tmp_path / "sydney_notifications.sqlite3")
    items = svc.list("user-2")
    svc.close()
    assert len(items) == 1
    assert items[0]["kind"] == "job" and items[0]["title"] == "Job failed"


def test_worker_job_no_user_id_no_notification(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    st = _fake_app_state(tmp_path)
    pool = WorkerPool(store, {"echo": lambda p: {}}, workers=1,
                      app_state=st)
    store.enqueue("echo", {"no_user": True})
    pool.start()
    try:
        job_id = store.list_jobs()[0].job_id
        assert _wait_status(store, job_id, {"succeeded"}) == "succeeded"
    finally:
        pool.stop()
        store.close()
    # emit path ran but payload lacked user_id -> nothing written, no crash
    assert not (tmp_path / "sydney_notifications.sqlite3").exists()


def test_worker_job_notification_flag_off(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    st = _fake_app_state(tmp_path, flag_on=False)
    pool = WorkerPool(store, {"echo": lambda p: {}}, workers=1,
                      app_state=st)
    store.enqueue("echo", {"user_id": "user-3"})
    pool.start()
    try:
        job_id = store.list_jobs()[0].job_id
        assert _wait_status(store, job_id, {"succeeded"}) == "succeeded"
    finally:
        pool.stop()
        store.close()
    assert not (tmp_path / "sydney_notifications.sqlite3").exists()


def test_worker_pool_without_app_state_still_works(tmp_path):
    """app_state=None: emits are skipped/no-op, jobs still complete."""
    store = JobStore(tmp_path / "jobs.sqlite3")
    pool = WorkerPool(store, {"echo": lambda p: {"done": True}}, workers=1)
    store.enqueue("echo", {"user_id": "user-4"})
    pool.start()
    try:
        job_id = store.list_jobs()[0].job_id
        # lazy app-state resolution finds no usable config -> flag off ->
        # no notification, but the job must still succeed
        assert _wait_status(store, job_id, {"succeeded"}) == "succeeded"
    finally:
        pool.stop()
        store.close()


def test_worker_observability_emits(tmp_path, caplog):
    """Job lifecycle emits structured rama.observability records."""
    import logging
    caplog.set_level(logging.INFO, logger="rama.observability")
    store = JobStore(tmp_path / "jobs.sqlite3")
    pool = WorkerPool(store, {"echo": lambda p: {}}, workers=1)
    store.enqueue("echo", {"user_id": "u"})
    pool.start()
    try:
        job_id = store.list_jobs()[0].job_id
        assert _wait_status(store, job_id, {"succeeded"}) == "succeeded"
    finally:
        pool.stop()
        store.close()
    records = [r for r in caplog.records
               if r.name == "rama.observability"]
    events = [r.getMessage() for r in records]
    assert any("sydney.job.claimed" in m for m in events)
    assert any("sydney.job.completed" in m for m in events)
