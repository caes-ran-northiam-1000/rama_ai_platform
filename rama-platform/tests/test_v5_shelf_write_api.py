"""Shelf Notes WRITE API tests — flag-gated mutation surface over
``/api/v5/shelf/notes*``: CRUD, optimistic concurrency (409), lifecycle
transitions, restore, promotion boundary, authz isolation, flag-off.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import make_settings, register
from rama_server.app import create_app
from rama_server.v5.shelf_notes import ShelfNoteService


def _client(tmp_path, flag: bool):
    settings = make_settings(tmp_path)
    if flag:
        settings.raw["v5"] = {"shelf_notes_v1": True}
    app = create_app(settings, frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def _seed(tmp_path):
    """Direct service handle on the app's data_root (same DB the router
    lazily opens)."""
    return ShelfNoteService(tmp_path / "data" / "v5_shelf_notes.sqlite3")


# ---------------------------------------------------------------------------
# flag + auth
# ---------------------------------------------------------------------------

def test_write_404_when_flag_off(tmp_path):
    with _client(tmp_path, flag=False) as c:
        u = register(c, "flagoff_w")
        r = u.req("POST", "/api/v5/shelf/notes", json={"title": "t"})
        assert r.status_code == 404
        r = u.req("DELETE", "/api/v5/shelf/notes/whatever")
        assert r.status_code == 404


def test_write_requires_auth(tmp_path):
    with _client(tmp_path, flag=True) as c:
        c.cookies.clear()
        r = c.post("/api/v5/shelf/notes", json={"title": "t"})
        assert r.status_code == 401


# ---------------------------------------------------------------------------
# create / read / update / delete
# ---------------------------------------------------------------------------

def test_create_draft_then_get_list(tmp_path):
    with _client(tmp_path, flag=True) as c:
        u = register(c, "writer1")
        r = u.req("POST", "/api/v5/shelf/notes",
                  json={"title": "My note", "body": "hello",
                        "tags": ["idea", "draft"]})
        assert r.status_code == 201, r.text
        note = r.json()["note"]
        assert note["status"] == "draft" and note["origin"] == "manual"
        assert note["current_revision"] == 1
        assert note["scope"] == "personal"
        assert note["body"] == "hello"

        r = u.req("GET", "/api/v5/shelf/notes")
        assert any(i["note_id"] == note["note_id"]
                   for i in r.json()["items"])

        # create rejects empty title (pydantic 422); 'global' scope passes
        # validation but the service 403s non-admin actors (the FIRST
        # registered user is admin in this app — register a second one)
        member = register(c, "writer1b")
        assert u.req("POST", "/api/v5/shelf/notes",
                     json={"title": ""}).status_code == 422
        assert member.req("POST", "/api/v5/shelf/notes",
                          json={"title": "t", "scope": "global"}
                          ).status_code == 403


def test_note_body_over_200000_chars_roundtrips_on_create_and_update(tmp_path):
    with _client(tmp_path, flag=True) as c:
        u = register(c, "writer_long")
        initial_body = "a" * 200_001
        r = u.req("POST", "/api/v5/shelf/notes",
                  json={"title": "Long note", "body": initial_body})
        assert r.status_code == 201, r.text
        note = r.json()["note"]
        assert len(note["body"]) == len(initial_body)

        updated_body = "b" * 200_002
        r = u.req("PATCH", f"/api/v5/shelf/notes/{note['note_id']}",
                  json={"body": updated_body})
        assert r.status_code == 200, r.text
        assert len(r.json()["note"]["body"]) == len(updated_body)


def test_update_appends_revision_and_expected_revision_conflict(tmp_path):
    with _client(tmp_path, flag=True) as c:
        u = register(c, "writer2")
        note = u.req("POST", "/api/v5/shelf/notes",
                     json={"title": "t", "body": "v1"}).json()["note"]
        nid = note["note_id"]

        r = u.req("PATCH", f"/api/v5/shelf/notes/{nid}",
                  json={"body": "v2", "change_summary": "edit",
                        "expected_revision": 1})
        assert r.status_code == 200, r.text
        note = r.json()["note"]
        assert note["current_revision"] == 2 and note["body"] == "v2"

        # stale expected_revision → 409, note unchanged
        r = u.req("PATCH", f"/api/v5/shelf/notes/{nid}",
                  json={"body": "v3", "expected_revision": 1})
        assert r.status_code == 409
        r = u.req("GET", f"/api/v5/shelf/notes/{nid}")
        assert r.json()["note"]["current_revision"] == 2

        # matching expected_revision succeeds
        r = u.req("PATCH", f"/api/v5/shelf/notes/{nid}",
                  json={"body": "v3", "expected_revision": 2})
        assert r.status_code == 200
        assert r.json()["note"]["current_revision"] == 3


def test_transition_restore_and_revision_fetch(tmp_path):
    with _client(tmp_path, flag=True) as c:
        u = register(c, "writer3")
        note = u.req("POST", "/api/v5/shelf/notes",
                     json={"title": "t", "body": "v1"}).json()["note"]
        nid = note["note_id"]
        u.req("PATCH", f"/api/v5/shelf/notes/{nid}", json={"body": "v2"})

        r = u.req("POST", f"/api/v5/shelf/notes/{nid}/transition",
                  json={"status": "published"})
        assert r.status_code == 200
        assert r.json()["note"]["status"] == "published"

        r = u.req("POST", f"/api/v5/shelf/notes/{nid}/transition",
                  json={"status": "bogus"})
        assert r.status_code == 400

        # restore rev 1 non-destructively → new revision 3
        r = u.req("POST", f"/api/v5/shelf/notes/{nid}/restore",
                  json={"revision": 1, "expected_revision": 2})
        assert r.status_code == 200, r.text
        note = r.json()["note"]
        assert note["current_revision"] == 3 and note["body"] == "v1"

        r = u.req("GET", f"/api/v5/shelf/notes/{nid}/revisions/1")
        assert r.status_code == 200
        assert r.json()["revision"]["body"] == "v1"
        r = u.req("GET", f"/api/v5/shelf/notes/{nid}/revisions/99")
        assert r.status_code == 404

        # archive hides from default list; archived notes reject edits
        u.req("POST", f"/api/v5/shelf/notes/{nid}/transition",
              json={"status": "archived"})
        r = u.req("GET", "/api/v5/shelf/notes")
        assert nid not in {i["note_id"] for i in r.json()["items"]}
        r = u.req("PATCH", f"/api/v5/shelf/notes/{nid}", json={"body": "x"})
        assert r.status_code == 400


def test_capture_always_draft_via_api(tmp_path):
    with _client(tmp_path, flag=True) as c:
        u = register(c, "writer4")
        r = u.req("POST", "/api/v5/shelf/notes/capture",
                  json={"title": "inbox", "body": "raw",
                        "source": {"type": "evidence", "id": "ev_1",
                                   "version": 2},
                        "captured_by": "system"})
        assert r.status_code == 201, r.text
        note = r.json()["note"]
        assert note["status"] == "draft" and note["origin"] == "capture"
        assert note["promotion"] is None


def test_promote_evidence_and_revoke_via_api(tmp_path):
    with _client(tmp_path, flag=True) as c:
        u = register(c, "writer5")
        r = u.req("POST", "/api/v5/shelf/notes/promote-evidence",
                  json={"evidence": "rama://claim/c_9",
                        "title": "promoted idea", "body": "synthesis",
                        "rationale": "worth keeping"})
        assert r.status_code == 201, r.text
        note = r.json()["note"]
        assert note["status"] == "published" and note["origin"] == "promotion"
        assert note["promotion"]["status"] == "active"
        assert note["promotion"]["stale"] is False

        # promote an existing draft, then revoke
        draft = u.req("POST", "/api/v5/shelf/notes",
                      json={"title": "d"}).json()["note"]
        r = u.req("POST", f"/api/v5/shelf/notes/{draft['note_id']}/promote",
                  json={"rationale": "curated"})
        assert r.status_code == 200
        assert r.json()["note"]["promotion"]["status"] == "active"

        r = u.req("POST",
                  f"/api/v5/shelf/notes/{draft['note_id']}/revoke")
        assert r.status_code == 200
        assert r.json()["note"]["promotion"]["status"] == "revoked"
        # second revoke → 400 (no active promotion)
        r = u.req("POST",
                  f"/api/v5/shelf/notes/{draft['note_id']}/revoke")
        assert r.status_code == 400


def test_delete_via_api(tmp_path):
    with _client(tmp_path, flag=True) as c:
        u = register(c, "writer6")
        note = u.req("POST", "/api/v5/shelf/notes",
                     json={"title": "t"}).json()["note"]
        nid = note["note_id"]
        r = u.req("DELETE", f"/api/v5/shelf/notes/{nid}")
        assert r.status_code == 200 and r.json()["deleted"] is True
        assert u.req("GET", f"/api/v5/shelf/notes/{nid}").status_code == 404


# ---------------------------------------------------------------------------
# authz isolation
# ---------------------------------------------------------------------------

def test_cross_owner_write_isolation(tmp_path):
    with _client(tmp_path, flag=True) as c:
        u1 = register(c, "iso_a")
        u2 = register(c, "iso_b")
        note = u1.req("POST", "/api/v5/shelf/notes",
                      json={"title": "secret"}).json()["note"]
        nid = note["note_id"]

        # u2 cannot see it (404), cannot write it (404 — invisible)
        assert u2.req("GET", f"/api/v5/shelf/notes/{nid}").status_code == 404
        assert u2.req("PATCH", f"/api/v5/shelf/notes/{nid}",
                      json={"body": "hijack"}).status_code == 404
        assert u2.req("DELETE", f"/api/v5/shelf/notes/{nid}").status_code == 404
        assert u2.req("POST",
                      f"/api/v5/shelf/notes/{nid}/transition",
                      json={"status": "published"}).status_code == 404

        # owner still intact
        assert u1.req("GET", f"/api/v5/shelf/notes/{nid}").status_code == 200


def test_global_note_write_requires_admin(tmp_path):
    """Global (owner_id NULL) notes are readable by all but writable only
    by admin principals — registered session users are non-admin, so both
    read OK / write 403."""
    with _client(tmp_path, flag=True) as c:
        register(c, "gadmin_first")          # first user → admin
        member = register(c, "gmember")      # second user → non-admin
        other = register(c, "gother")
        svc = _seed(tmp_path)
        glob = svc.create({"user_id": "admin_seed", "is_admin": True},
                          title="handbook", scope="global")

        gid = glob["note_id"]
        assert member.req("GET",
                          f"/api/v5/shelf/notes/{gid}").status_code == 200
        r = member.req("PATCH", f"/api/v5/shelf/notes/{gid}",
                       json={"body": "vandal"})
        assert r.status_code == 403
        assert other.req("DELETE",
                         f"/api/v5/shelf/notes/{gid}").status_code == 403
