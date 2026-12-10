"""Shelf Notes organization/search/linking tests — folders (nested,
flat listing), multi-tag + date + body search, sort orders, wiki-link
references/backlinks/graph, and route-ordering regressions (literal
paths must not be swallowed by /{note_id}).
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from conftest import make_settings, register
from rama_server.app import create_app


def _client(tmp_path, flag: bool = True):
    settings = make_settings(tmp_path)
    if flag:
        settings.raw["v5"] = {"shelf_notes_v1": True}
    app = create_app(settings, frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def _mk(c, title, body="", tags=None):
    r = c.req("POST", "/api/v5/shelf/notes",
              json={"title": title, "body": body, "tags": tags or []})
    assert r.status_code == 201, r.text
    return r.json()["note"]


# ---------------------------------------------------------------------------
# route ordering — literal paths must win over /{note_id}
# ---------------------------------------------------------------------------

def test_literal_paths_not_shadowed_by_note_id(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "routes1")
        # These previously 404'd as "note not found" (note_id='folders'/'graph')
        assert u.req("GET", "/api/v5/shelf/notes/folders").status_code == 200
        assert u.req("GET", "/api/v5/shelf/notes/graph").status_code == 200
        _mk(u, "real note")
        r = u.req("GET", "/api/v5/shelf/notes/graph")
        assert r.status_code == 200
        assert any(n["title"] == "real note" for n in r.json()["nodes"])


# ---------------------------------------------------------------------------
# folders
# ---------------------------------------------------------------------------

def test_folder_crud_and_flat_tree(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "folders1")
        r = u.req("POST", "/api/v5/shelf/notes/folders",
                  json={"name": "Projects"})
        assert r.status_code == 201, r.text
        root = r.json()["folder"]["folder_id"]

        r = u.req("POST", "/api/v5/shelf/notes/folders",
                  json={"name": "Backend", "parent_id": root})
        assert r.status_code == 201, r.text
        child = r.json()["folder"]["folder_id"]

        # default list = roots only; flat = whole tree
        r = u.req("GET", "/api/v5/shelf/notes/folders")
        assert [f["name"] for f in r.json()["folders"]] == ["Projects"]
        r = u.req("GET", "/api/v5/shelf/notes/folders?flat=true")
        names = {f["name"] for f in r.json()["folders"]}
        assert names == {"Projects", "Backend"}

        # rename + move note into folder
        note = _mk(u, "foldered note")
        nid = note["note_id"]
        r = u.req("POST", f"/api/v5/shelf/notes/{nid}/move",
                  json={"folder_id": child, "sort_order": 5})
        assert r.status_code == 200, r.text
        assert r.json()["note"]["folder_id"] == child
        assert r.json()["note"]["sort_order"] == 5

        # delete folder → notes back to root
        r = u.req("DELETE", f"/api/v5/shelf/notes/folders/{child}")
        assert r.status_code == 200
        r = u.req("GET", f"/api/v5/shelf/notes/{nid}")
        assert r.json()["note"]["folder_id"] is None


# ---------------------------------------------------------------------------
# search / filters / sort
# ---------------------------------------------------------------------------

def test_search_title_and_body_and_escapes_like(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "search1")
        _mk(u, "Alpha title", body="body mentions zebra")
        _mk(u, "Beta title", body="nothing special")
        _mk(u, "Gamma %wild%", body="pct")

        r = u.req("GET", "/api/v5/shelf/notes?search=zebra")
        titles = [i["title"] for i in r.json()["items"]]
        assert titles == ["Alpha title"]          # body match

        r = u.req("GET", "/api/v5/shelf/notes?search=beta")
        assert [i["title"] for i in r.json()["items"]] == ["Beta title"]

        # LIKE metachars are literal, not wildcards
        r = u.req("GET", "/api/v5/shelf/notes?search=%25wild%25")
        assert [i["title"] for i in r.json()["items"]] == ["Gamma %wild%"]


def test_tag_modes_date_range_and_sort(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "filters1")
        svc_note_a = _mk(u, "aaa", tags=["x", "y"])
        _mk(u, "bbb", tags=["x"])
        _mk(u, "ccc", tags=["y"])

        r = u.req("GET", "/api/v5/shelf/notes?tags=x,y&tags_mode=and")
        assert [i["title"] for i in r.json()["items"]] == ["aaa"]
        r = u.req("GET", "/api/v5/shelf/notes?tags=x,y&tags_mode=or")
        assert len(r.json()["items"]) == 3

        # date range: created_after far future → empty; before far future → all
        r = u.req("GET", "/api/v5/shelf/notes?created_after=9999999999")
        assert r.json()["items"] == []
        r = u.req("GET", "/api/v5/shelf/notes?created_before=9999999999")
        assert len(r.json()["items"]) == 3

        # sort=title → alphabetical
        r = u.req("GET", "/api/v5/shelf/notes?sort=title")
        titles = [i["title"] for i in r.json()["items"]]
        assert titles == sorted(titles, key=str.lower)

        # invalid sort rejected
        assert u.req("GET", "/api/v5/shelf/notes?sort=bogus").status_code == 422


# ---------------------------------------------------------------------------
# wiki-links / references / backlinks / graph
# ---------------------------------------------------------------------------

def test_wiki_links_on_create_update_restore(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "links1")
        target = _mk(u, "Target Note")
        src = _mk(u, "Source Note", body="see [[Target Note]] for details")

        # create() must register references immediately (previously only
        # update() did)
        r = u.req("GET", f"/api/v5/shelf/notes/{src['note_id']}/references")
        assert r.status_code == 200
        assert [x["title"] for x in r.json()["references"]] == ["Target Note"]

        r = u.req("GET",
                  f"/api/v5/shelf/notes/{target['note_id']}/backlinks")
        assert [x["title"] for x in r.json()["backlinks"]] == ["Source Note"]

        # alias syntax [[Target Note|alias]] also resolves
        _mk(u, "Alias Note", body="link [[Target Note|the target]]")
        r = u.req("GET", f"/api/v5/shelf/notes/{target['note_id']}/backlinks")
        assert "Alias Note" in [x["title"] for x in r.json()["backlinks"]]

        # removing the link on update clears the reference
        u.req("PATCH", f"/api/v5/shelf/notes/{src['note_id']}",
              json={"body": "no links now"})
        r = u.req("GET", f"/api/v5/shelf/notes/{src['note_id']}/references")
        assert r.json()["references"] == []

        # restore brings the linked body back → references restored
        u.req("POST", f"/api/v5/shelf/notes/{src['note_id']}/restore",
              json={"revision": 1})
        r = u.req("GET", f"/api/v5/shelf/notes/{src['note_id']}/references")
        assert [x["title"] for x in r.json()["references"]] == ["Target Note"]

        # graph contains the edge
        r = u.req("GET", "/api/v5/shelf/notes/graph")
        edges = {(e["from"], e["to"]) for e in r.json()["edges"]}
        assert (src["note_id"], target["note_id"]) in edges


# ---------------------------------------------------------------------------
# icon + stats
# ---------------------------------------------------------------------------

def test_icon_roundtrip_and_stats(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "stats1")
        note = _mk(u, "iconic", tags=["x"])
        nid = note["note_id"]

        # icon via create
        r = u.req("POST", "/api/v5/shelf/notes",
                  json={"title": "with icon", "icon": "📌"})
        assert r.status_code == 201
        assert r.json()["note"]["icon"] == "📌"

        # icon via update (empty string clears)
        r = u.req("PATCH", f"/api/v5/shelf/notes/{nid}",
                  json={"icon": "📝"})
        assert r.status_code == 200
        assert r.json()["note"]["icon"] == "📝"
        r = u.req("PATCH", f"/api/v5/shelf/notes/{nid}", json={"icon": ""})
        assert r.json()["note"]["icon"] is None

        # stats endpoint reachable (literal path before /{note_id})
        r = u.req("GET", "/api/v5/shelf/notes/stats")
        assert r.status_code == 200, r.text
        s = r.json()
        assert s["total"] >= 2
        assert s["by_status"].get("draft", 0) >= 2
        assert len(s["created_last_30d"]) == 30
        assert any(t["tag"] == "x" for t in s["top_tags"])


# ---------------------------------------------------------------------------
# collaboration: comments, activity, sharing, attachments
# ---------------------------------------------------------------------------

def test_comments_activity_share_and_attachments(tmp_path):
    import io
    with _client(tmp_path) as c:
        u = register(c, "collab1")
        other = register(c, "collab2")
        OTHER_UID = other.data.get("user_id") or other.data.get("id")
        note = _mk(u, "shared note")
        nid = note["note_id"]

        # comments + activity
        r = u.req("POST", f"/api/v5/shelf/notes/{nid}/comments",
                  json={"body": "first!"})
        assert r.status_code == 201, r.text
        cid = r.json()["comment"]["comment_id"]
        r = u.req("GET", f"/api/v5/shelf/notes/{nid}/comments")
        assert len(r.json()["comments"]) == 1
        r = u.req("GET", f"/api/v5/shelf/notes/{nid}/activity")
        kinds = {e["kind"] for e in r.json()["activity"]}
        assert {"revision", "comment"} <= kinds

        # share → other user can read + comment but not edit
        r = u.req("POST", f"/api/v5/shelf/notes/{nid}/share",
                  json={"user_id": OTHER_UID})
        assert r.status_code == 200, r.text
        assert OTHER_UID in r.json()["note"]["shared_with"]
        assert other.req("GET", f"/api/v5/shelf/notes/{nid}").status_code == 200
        r = other.req("POST", f"/api/v5/shelf/notes/{nid}/comments",
                      json={"body": "shared view"})
        assert r.status_code == 201
        assert other.req("PATCH", f"/api/v5/shelf/notes/{nid}",
                         json={"body": "hijack"}).status_code == 403

        # attachments: upload file, link, download, delete
        r = u.req("POST", f"/api/v5/shelf/notes/{nid}/attachments",
                  files={"file": ("note.txt", io.BytesIO(b"hello"), "text/plain")})
        assert r.status_code == 201, r.text
        att = r.json()["attachment"]
        r = u.req("GET", f"/api/v5/shelf/attachments/{att['att_id']}/file")
        assert r.status_code == 200 and r.content == b"hello"
        r = u.req("POST", f"/api/v5/shelf/notes/{nid}/attachments/link",
                  json={"name": "spec", "url": "https://example.com"})
        assert r.status_code == 201
        r = u.req("GET", f"/api/v5/shelf/notes/{nid}/attachments")
        assert len(r.json()["attachments"]) == 2
        r = u.req("DELETE",
                  f"/api/v5/shelf/notes/{nid}/attachments/{att['att_id']}")
        assert r.status_code == 200
