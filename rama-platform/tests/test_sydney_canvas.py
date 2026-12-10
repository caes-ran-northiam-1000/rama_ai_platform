"""Sydney workspace canvas + project activity tests.

Covers the ``sydney_canvas_v1`` flag-gated per-project canvas document
(GET/PUT roundtrip, item validation, claim↔evidence links, cross-user 404,
flag-off 404, computed evidence_count/stale fields) and the
``sydney_projects_v1`` project activity feed.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


CANVAS_FLAGS = {
    "sydney_projects_v1": True,
    "sydney_documents_v1": True,
    "sydney_canvas_v1": True,
}


def make_canvas_settings(tmp_path: Path, flags: dict | None = None):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": dict(CANVAS_FLAGS if flags is None else flags)}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def canvas_factory(tmp_path):
    def build(flags: dict | None = None):
        return create_app(make_canvas_settings(tmp_path, flags),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def canvas_client(canvas_factory):
    with TestClient(canvas_factory()) as c:
        yield c


def _project(u, title="CanvasProj"):
    r = u.req("POST", "/api/sydney/workspace/projects", json={"title": title})
    assert r.status_code == 200, r.text
    return r.json()["project_id"]


def _canvas(u, pid):
    return u.req("GET", f"/api/sydney/workspace/projects/{pid}/canvas")


def _put(u, pid, items):
    return u.req("PUT", f"/api/sydney/workspace/projects/{pid}/canvas",
                 json={"items": items})


# ---- CRUD roundtrip -----------------------------------------------------------

def test_canvas_crud_roundtrip(canvas_client):
    alice = register(canvas_client, "alice")
    pid = _project(alice)

    # empty canvas initially
    r = _canvas(alice, pid)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["project_id"] == pid and body["items"] == []

    items = [
        {"type": "question", "text": "What does the treaty cover?"},
        {"type": "claim", "text": "Signatories agree on arbitration.",
         "refs": ["doc-1"], "status": "draft"},
        {"type": "note", "text": "check annex B"},
        {"type": "task", "text": "draft memo"},
        {"type": "deliverable", "text": "final report.pdf"},
        {"type": "evidence", "text": "clause 4.2", "evidence_ids": ["c-9"]},
    ]
    r = _put(alice, pid, items)
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["items"]) == 6
    by_type = {i["type"]: i for i in body["items"]}
    claim = by_type["claim"]
    assert claim["id"].startswith("item_")
    assert claim["refs"] == ["doc-1"] and claim["status"] == "draft"
    assert claim["evidence_count"] == 0 and claim["stale"] is False
    assert all(i["created_at"] and i["updated_at"] for i in body["items"])

    # GET reflects the stored doc
    r = _canvas(alice, pid)
    assert r.status_code == 200
    assert len(r.json()["items"]) == 6
    assert r.json()["updated_at"]

    # PUT replace semantics
    r = _put(alice, pid, [{"type": "note", "text": "only note"}])
    assert r.status_code == 200
    assert [i["text"] for i in r.json()["items"]] == ["only note"]

    # empty canvas is valid
    r = _put(alice, pid, [])
    assert r.status_code == 200 and r.json()["items"] == []


# ---- validation ----------------------------------------------------------------

def test_canvas_item_validation(canvas_client):
    alice = register(canvas_client, "alice")
    pid = _project(alice)

    # invalid type -> 400
    r = _put(alice, pid, [{"type": "bogus", "text": "x"}])
    assert r.status_code == 400, r.text
    # missing type -> 400
    r = _put(alice, pid, [{"text": "no type"}])
    assert r.status_code == 400, r.text
    # text over 20k is truncated, not rejected
    r = _put(alice, pid, [{"type": "note", "text": "x" * 25_000}])
    assert r.status_code == 200, r.text
    assert len(r.json()["items"][0]["text"]) == 20_000
    # item cap: 501 -> 400
    r = _put(alice, pid, [{"type": "note", "text": str(i)} for i in range(501)])
    assert r.status_code == 400, r.text
    # non-object item -> 400
    r = _put(alice, pid, ["not-a-dict"])
    assert r.status_code == 400, r.text
    # refs must be a list -> 400
    r = _put(alice, pid, [{"type": "note", "refs": "doc-1"}])
    assert r.status_code == 400, r.text


# ---- isolation / flags -----------------------------------------------------------

def test_canvas_cross_user_404(canvas_client):
    alice = register(canvas_client, "alice")
    bob = register(canvas_client, "bob")
    pid = _project(alice)
    _put(alice, pid, [{"type": "claim", "text": "alice claim"}])

    assert _canvas(bob, pid).status_code == 404
    assert _put(bob, pid, [{"type": "note", "text": "bob"}]).status_code == 404
    # evidence link on foreign project -> 404
    claim_id = _canvas(alice, pid).json()["items"][0]["id"]
    r = bob.req("POST",
                f"/api/sydney/workspace/projects/{pid}/canvas/claims/{claim_id}/evidence",
                json={"note": "hax"})
    assert r.status_code == 404
    # nonexistent project -> 404 for owner too
    assert _canvas(alice, "no-such-project").status_code == 404


def test_canvas_flag_off_404(canvas_factory):
    # projects on, canvas off
    with TestClient(canvas_factory({"sydney_projects_v1": True})) as c:
        u = register(c, "alice")
        pid = _project(u)
        assert _canvas(u, pid).status_code == 404
        assert _put(u, pid, [{"type": "note", "text": "x"}]).status_code == 404
        r = u.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/canvas/claims/x/evidence",
                  json={})
        assert r.status_code == 404


def test_canvas_requires_auth(canvas_client):
    assert canvas_client.get(
        "/api/sydney/workspace/projects/x/canvas").status_code in (401, 403)


# ---- claim ↔ evidence --------------------------------------------------------------

def test_claim_evidence_link(canvas_client):
    alice = register(canvas_client, "alice")
    pid = _project(alice)
    _put(alice, pid, [
        {"id": "claim-1", "type": "claim", "text": "treaty is binding"},
        {"id": "note-1", "type": "note", "text": "unrelated"},
    ])

    # link evidence with just a note
    r = alice.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/canvas/claims/claim-1/evidence",
                  json={"note": "see clause 7"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["claim_id"] == "claim-1"
    item = body["item"]
    assert item["evidence_count"] == 1
    assert item["evidence"][0]["note"] == "see clause 7"
    assert item["evidence"][0]["document_id"] is None

    # second link with document+chunk
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
                  files={"file": ("ev.txt", b"evidence document body")})
    assert r.status_code == 200, r.text
    did = r.json()["document_id"]
    r = alice.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/canvas/claims/claim-1/evidence",
                  json={"document_id": did, "chunk_id": "chk-3",
                        "note": "direct quote"})
    assert r.status_code == 200, r.text
    assert r.json()["item"]["evidence_count"] == 2

    # GET shows computed evidence_count
    items = {i["id"]: i for i in _canvas(alice, pid).json()["items"]}
    assert items["claim-1"]["evidence_count"] == 2
    assert items["note-1"]["evidence_count"] == 0

    # missing claim -> 404; non-claim item -> 400
    r = alice.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/canvas/claims/nope/evidence",
                  json={})
    assert r.status_code == 404
    r = alice.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/canvas/claims/note-1/evidence",
                  json={})
    assert r.status_code == 400

    # foreign document id -> 404
    bob = register(canvas_client, "bob")
    bpid = _project(bob, "BobProj")
    r = bob.req("POST", f"/api/sydney/workspace/projects/{bpid}/documents",
                files={"file": ("b.txt", b"bob doc")})
    bob_did = r.json()["document_id"]
    r = alice.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/canvas/claims/claim-1/evidence",
                  json={"document_id": bob_did})
    assert r.status_code == 404

    # PUT roundtrip preserves evidence links for re-submitted item ids
    r = _put(alice, pid, [
        {"id": "claim-1", "type": "claim", "text": "treaty is binding (edited)"},
        {"type": "note", "text": "fresh"},
    ])
    assert r.status_code == 200, r.text
    items = {i["id"]: i for i in r.json()["items"]}
    assert items["claim-1"]["evidence_count"] == 2
    assert items["claim-1"]["text"] == "treaty is binding (edited)"


# ---- staleness ---------------------------------------------------------------------

def test_canvas_stale_flag(canvas_client):
    alice = register(canvas_client, "alice")
    pid = _project(alice)
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
                  files={"file": ("d.txt", b"doc body")})
    did = r.json()["document_id"]

    _put(alice, pid, [{"id": "i1", "type": "claim", "text": "c",
                       "refs": [did]}])
    items = _canvas(alice, pid).json()["items"]
    # doc updated_at ~= item updated_at; not stale unless doc is newer.
    # Force staleness by marking the document failed via status path is not
    # exposed; instead verify the field exists and is a bool.
    assert isinstance(items[0]["stale"], bool)

    # an item referencing a nonexistent doc is simply not stale (best-effort)
    _put(alice, pid, [{"type": "note", "text": "n", "refs": ["ghost"]}])
    assert _canvas(alice, pid).json()["items"][0]["stale"] is False


# ---- project activity ---------------------------------------------------------------

def test_project_activity(canvas_client):
    alice = register(canvas_client, "alice")
    bob = register(canvas_client, "bob")
    pid = _project(alice, "ActivityProj")

    # generate some sydney-side events
    _put(alice, pid, [{"type": "note", "text": "canvas note"}])
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
                  files={"file": ("a.txt", b"activity doc")})
    did = r.json()["document_id"]

    r = alice.req("GET", f"/api/sydney/workspace/projects/{pid}/activity")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["project_id"] == pid
    events = body["events"]
    assert isinstance(events, list) and events
    for ev in events:
        assert {"ts", "actor", "action", "detail"} <= set(ev)
        assert ev["actor"] == alice.username or ev["actor"]
    actions = {e["action"] for e in events}
    assert "project.created" in actions
    assert "document.uploaded" in actions
    assert "canvas.updated" in actions
    # sorted desc by ts
    tss = [e["ts"] for e in events]
    assert tss == sorted(tss, reverse=True)

    # limit param respected
    r = alice.req("GET",
                  f"/api/sydney/workspace/projects/{pid}/activity?limit=3")
    assert len(r.json()["events"]) <= 3

    # cross-user + missing project -> 404
    assert bob.req("GET",
                   f"/api/sydney/workspace/projects/{pid}/activity"
                   ).status_code == 404
    assert alice.req("GET",
                     "/api/sydney/workspace/projects/nope/activity"
                     ).status_code == 404


def test_project_activity_flag_off(canvas_factory):
    # activity rides on sydney_projects_v1; with all sydney flags off the
    # whole workspace is disabled -> 404
    with TestClient(canvas_factory({})) as c:
        u = register(c, "alice")
        # cannot even create a project without the flag
        assert u.req("POST", "/api/sydney/workspace/projects",
                     json={"title": "x"}).status_code == 404
        assert u.req("GET", "/api/sydney/workspace/projects/x/activity"
                     ).status_code == 404


# ---- item comments ---------------------------------------------------------------

def _post_comment(u, pid, item_id, text):
    return u.req(
        "POST",
        f"/api/sydney/workspace/projects/{pid}/canvas/items/{item_id}/comments",
        json={"text": text})


def _del_comment(u, pid, item_id, comment_id):
    return u.req(
        "DELETE",
        f"/api/sydney/workspace/projects/{pid}/canvas/items/{item_id}"
        f"/comments/{comment_id}")


def _item_by_id(u, pid, item_id):
    items = {i["id"]: i for i in _canvas(u, pid).json()["items"]}
    return items[item_id]


def test_canvas_item_comments(canvas_client):
    alice = register(canvas_client, "alice")
    bob = register(canvas_client, "bob")
    pid = _project(alice)
    _put(alice, pid, [{"id": "it-1", "type": "note", "text": "n"}])

    # add a comment -> stored inside the item payload
    r = _post_comment(alice, pid, "it-1", "first pass looks good")
    assert r.status_code == 200, r.text
    body = r.json()
    comment = body["comment"]
    assert comment["id"].startswith("cmt_")
    assert comment["user_id"] == alice.data["user_id"]
    assert comment["author_name"]  # display name/username resolved
    assert comment["text"] == "first pass looks good"
    assert comment["created_at"]

    # GET canvas returns comments automatically
    item = _item_by_id(alice, pid, "it-1")
    assert [c["text"] for c in item["comments"]] == ["first pass looks good"]

    # second comment appends
    r = _post_comment(alice, pid, "it-1", "second thought")
    assert r.status_code == 200, r.text
    assert len(_item_by_id(alice, pid, "it-1")["comments"]) == 2

    # PUT roundtrip preserves comments for re-submitted item ids
    r = _put(alice, pid, [{"id": "it-1", "type": "note", "text": "n edited"}])
    assert r.status_code == 200, r.text
    item = {i["id"]: i for i in r.json()["items"]}["it-1"]
    assert len(item["comments"]) == 2
    assert item["text"] == "n edited"

    # validation: empty/whitespace text -> 400; >2000 chars -> 422 (pydantic)
    assert _post_comment(alice, pid, "it-1", "   ").status_code == 400
    assert _post_comment(alice, pid, "it-1", "x" * 2001).status_code == 422
    # missing item -> 404; missing project -> 404; foreign user -> 404
    assert _post_comment(alice, pid, "nope", "hi").status_code == 404
    assert _post_comment(alice, "no-such", "it-1", "hi").status_code == 404
    assert _post_comment(bob, pid, "it-1", "hi").status_code == 404
    assert _del_comment(bob, pid, "it-1", comment["id"]).status_code == 404

    # comment cap: 101 embedded comments rejected on PUT; at-cap item rejects POST
    many = [{"id": f"c{i}", "user_id": "u", "text": "t"} for i in range(101)]
    r = _put(alice, pid, [{"id": "it-2", "type": "note", "text": "n",
                           "comments": many}])
    assert r.status_code == 400, r.text
    capped = [{"id": f"c{i}", "user_id": "u", "text": "t"} for i in range(100)]
    r = _put(alice, pid, [{"id": "it-2", "type": "note", "text": "n",
                           "comments": capped}])
    assert r.status_code == 200, r.text
    assert _post_comment(alice, pid, "it-2", "one too many").status_code == 400


def test_canvas_item_comment_delete(canvas_client):
    alice = register(canvas_client, "alice")
    pid = _project(alice)
    _put(alice, pid, [{"id": "it-1", "type": "note", "text": "n"}])

    r = _post_comment(alice, pid, "it-1", "to be deleted")
    cid = r.json()["comment"]["id"]

    # missing comment -> 404
    assert _del_comment(alice, pid, "it-1", "cmt_nope").status_code == 404
    assert _del_comment(alice, pid, "nope", cid).status_code == 404

    # author deletes own comment
    r = _del_comment(alice, pid, "it-1", cid)
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] is True
    assert _item_by_id(alice, pid, "it-1").get("comments", []) == []
    # second delete -> 404
    assert _del_comment(alice, pid, "it-1", cid).status_code == 404

    # project owner may delete a comment authored by someone else
    # (comments embedded via PUT carry their own user_id)
    _put(alice, pid, [{"id": "it-1", "type": "note", "text": "n",
                       "comments": [{"id": "cmt_other", "user_id": "bob",
                                     "author_name": "Bob", "text": "foreign",
                                     "created_at": "2026-01-01T00:00:00+00:00"}]}])
    r = _del_comment(alice, pid, "it-1", "cmt_other")
    assert r.status_code == 200, r.text
    assert _item_by_id(alice, pid, "it-1").get("comments", []) == []


def test_canvas_comment_delete_forbidden_service(tmp_path):
    """Non-author non-owner delete -> CanvasPermissionError (HTTP 403 path)."""
    from rama_server.sydney.workspace.canvas.service import (
        CanvasPermissionError, CanvasService)
    from rama_server.sydney.workspace.services.projects_service import (
        ProjectService)

    class _StubProjects:
        """Ownership stub: reports a project owned by someone else entirely."""

        def __init__(self, project):
            self._project = project

        def get_project(self, project_id, user_id):
            return self._project

        def list_documents(self, project_id, user_id):
            return []

    ps = ProjectService(tmp_path / "projects.sqlite3")
    project = ps.create_project("real-owner", "P")
    svc = CanvasService(tmp_path / "projects.sqlite3", _StubProjects(project))

    # canvas row + comment authored by "alice", acted on by "mallory"
    # (who is neither the comment author nor the project owner)
    svc.put_canvas(project.project_id, "mallory", [
        {"id": "i1", "type": "note", "text": "n",
         "comments": [{"id": "c1", "user_id": "alice",
                       "author_name": "Alice", "text": "hi",
                       "created_at": "2026-01-01T00:00:00+00:00"}]}])
    with pytest.raises(CanvasPermissionError):
        svc.delete_item_comment(project.project_id, "mallory", "i1", "c1")
    # comment survives the denied delete
    item = svc.get_canvas(project.project_id, "mallory")["items"][0]
    assert [c["id"] for c in item["comments"]] == ["c1"]


def test_canvas_comments_flag_off(canvas_factory):
    with TestClient(canvas_factory({"sydney_projects_v1": True})) as c:
        u = register(c, "alice")
        pid = _project(u)
        _put(u, pid, [{"id": "it-1", "type": "note", "text": "n"}])
        assert _post_comment(u, pid, "it-1", "hi").status_code == 404
        assert _del_comment(u, pid, "it-1", "c1").status_code == 404
