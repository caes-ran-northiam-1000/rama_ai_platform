"""WP-19 tests — V5 Shelf Notes: lifecycle, ownership isolation, revision
chain, and the explicit promotion boundary (research evidence → personal
knowledge ONLY via user-initiated action; automated capture → drafts only).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import make_settings, register
from rama_server.app import create_app
from rama_server.v5.shelf_notes import (NoteAccessError, NoteNotFoundError,
                                        ShelfNoteService)

U1 = {"user_id": "u1", "is_admin": False}
U2 = {"user_id": "u2", "is_admin": False}
ADMIN = {"user_id": "admin1", "is_admin": True}
SYSTEM = {"user_id": "system", "via": "system", "is_admin": False}


@pytest.fixture
def svc(tmp_path):
    return ShelfNoteService(tmp_path / "notes" / "v5_shelf_notes.sqlite3")


# ---------------------------------------------------------------------------
# lifecycle
# ---------------------------------------------------------------------------

def test_create_defaults_to_draft(svc):
    n = svc.create(U1, title="First thought", body="hello", tags=["idea"])
    assert n["status"] == "draft"
    assert n["scope"] == "personal" and n["owner_id"] == "u1"
    assert n["current_revision"] == 1 and n["body"] == "hello"
    assert n["promotion"] is None
    assert n["provenance"][0]["kind"] == "origin"


def test_status_transitions(svc):
    n = svc.create(U1, title="t")
    assert svc.transition(U1, n["note_id"], "published")["status"] == "published"
    assert svc.transition(U1, n["note_id"], "archived")["status"] == "archived"
    # archived hidden from default list
    assert svc.list(U1) == []
    assert len(svc.list(U1, status="archived")) == 1
    assert svc.transition(U1, n["note_id"], "published")["status"] == "published"
    assert len(svc.list(U1)) == 1


def test_invalid_transition_rejected(svc):
    n = svc.create(U1, title="t")
    with pytest.raises(ValueError):
        svc.transition(U1, n["note_id"], "bogus")
    # draft → draft is a no-op, not an error
    assert svc.transition(U1, n["note_id"], "draft")["status"] == "draft"


def test_update_archived_rejected(svc):
    n = svc.create(U1, title="t")
    svc.transition(U1, n["note_id"], "archived")
    with pytest.raises(ValueError):
        svc.update(U1, n["note_id"], body="x")


# ---------------------------------------------------------------------------
# revisions — append-only chain, non-destructive restore
# ---------------------------------------------------------------------------

def test_revisions_chain_and_restore(svc):
    n = svc.create(U1, title="t", body="v1")
    n = svc.update(U1, n["note_id"], body="v2", change_summary="edit")
    assert n["current_revision"] == 2 and n["body"] == "v2"
    revs = svc.revisions(U1, n["note_id"])
    assert [r["revision"] for r in revs] == [1, 2]
    assert revs[1]["parent_revision"] == 1
    # restore rev 1 → NEW revision 3, history intact
    n = svc.restore(U1, n["note_id"], 1)
    assert n["current_revision"] == 3 and n["body"] == "v1"
    revs = svc.revisions(U1, n["note_id"], with_body=True)
    assert [r["revision"] for r in revs] == [1, 2, 3]
    assert revs[1]["body"] == "v2"          # intervening history preserved
    assert revs[2]["origin"] == "restore"


def test_single_revision_fetch(svc):
    n = svc.create(U1, title="t", body="v1")
    svc.update(U1, n["note_id"], body="v2")
    r1 = svc.revision(U1, n["note_id"], 1)
    assert r1["body"] == "v1"
    with pytest.raises(NoteNotFoundError):
        svc.revision(U1, n["note_id"], 99)


# ---------------------------------------------------------------------------
# ownership isolation + global scope
# ---------------------------------------------------------------------------

def test_personal_note_isolated(svc):
    n = svc.create(U1, title="secret", body="u1 only")
    assert svc.get(U1, n["note_id"])["note_id"] == n["note_id"]
    with pytest.raises(NoteNotFoundError):       # read: existence never leaks
        svc.get(U2, n["note_id"])
    with pytest.raises(NoteNotFoundError):       # write on invisible note
        svc.update(U2, n["note_id"], body="hijack")
    assert n["note_id"] not in {x["note_id"] for x in svc.list(U2)}


def test_global_note_scope(svc):
    with pytest.raises(NoteAccessError):
        svc.create(U1, title="g", scope="global")     # non-admin cannot
    g = svc.create(ADMIN, title="handbook", body="shared", scope="global")
    assert g["owner_id"] is None and g["scope"] == "global"
    # visible to everyone
    assert svc.get(U2, g["note_id"])["title"] == "handbook"
    assert g["note_id"] in {x["note_id"] for x in svc.list(U2)}
    # but only admins can modify it
    with pytest.raises(NoteAccessError):
        svc.update(U1, g["note_id"], body="vandal")
    assert svc.update(ADMIN, g["note_id"], body="v2")["body"] == "v2"


def test_admin_sees_all_personal(svc):
    n = svc.create(U1, title="t")
    assert svc.get(ADMIN, n["note_id"])["note_id"] == n["note_id"]
    ids = {x["note_id"] for x in svc.list(ADMIN)}
    assert n["note_id"] in ids


def test_delete_owner_only(svc):
    n = svc.create(U1, title="t")
    with pytest.raises(NoteNotFoundError):
        svc.delete(U2, n["note_id"])
    assert svc.delete(U1, n["note_id"]) is True
    with pytest.raises(NoteNotFoundError):
        svc.get(U1, n["note_id"])


# ---------------------------------------------------------------------------
# promotion boundary — the core WP-19 invariant
# ---------------------------------------------------------------------------

def test_capture_always_draft_never_promotes(svc):
    """Automated/inbox capture: draft only, provenance preserved, and NO
    promotion record — even when the capturer is a system/agent actor."""
    n = svc.capture(U1, title="auto-captured", body="raw",
                    source={"type": "evidence", "id": "ev_1", "version": 3},
                    captured_by="system")
    assert n["status"] == "draft"
    assert n["origin"] == "capture"
    assert n["promotion"] is None
    kinds = [p["kind"] for p in n["provenance"]]
    assert "capture" in kinds and "capture_source" in kinds
    src = next(p for p in n["provenance"] if p["kind"] == "capture_source")
    assert src["ref"] == "evidence/ev_1" and src["revision"] == 3
    # a captured draft can still be explicitly promoted later by the owner
    p = svc.promote(U1, n["note_id"], rationale="curated")
    assert p["promotion"]["status"] == "active"


def test_system_actor_capture_stays_draft(svc):
    """A system principal capturing into its own scope still cannot
    produce a published/promoted note — capture has no promote path."""
    n = svc.capture(SYSTEM, title="bot note", captured_by="agent")
    assert n["status"] == "draft" and n["promotion"] is None
    assert n["owner_id"] == "system"


def test_promote_evidence_explicit_only(svc):
    """Research evidence → personal knowledge note via explicit user action:
    published status, provenance links preserved, promotion pinned to rev."""
    n = svc.promote_evidence(
        U1,
        evidence={"type": "claim", "id": "c_9", "version": 2},
        title="Evidence-backed idea",
        body="My synthesis of the claim.",
        tags=["research"],
        collection_id="col_reading",
    )
    assert n["status"] == "published"
    assert n["origin"] == "promotion"
    assert n["promotion"]["status"] == "active"
    assert n["promotion"]["revision"] == 1
    assert n["promotion"]["collection_id"] == "col_reading"
    src = next(p for p in n["provenance"] if p["kind"] == "promotion_source")
    assert src["ref"] == "claim/c_9" and src["revision"] == 2
    assert src["promoted_by"] == "u1"


def test_promote_evidence_rejects_system_actor(svc):
    with pytest.raises(NoteAccessError):
        svc.promote_evidence(SYSTEM, evidence="evidence/ev_1", title="x")


def test_promotion_stale_after_edit_and_revocable(svc):
    n = svc.create(U1, title="t", body="v1")
    n = svc.promote(U1, n["note_id"], rationale="worth keeping")
    assert n["promotion"]["stale"] is False
    n = svc.update(U1, n["note_id"], body="v2 materially different")
    assert n["promotion"]["stale"] is True        # pinned rev != current
    assert n["promotion"]["revision"] == 1
    # re-promote requires revoke first
    with pytest.raises(ValueError):
        svc.promote(U1, n["note_id"])
    n = svc.revoke_promotion(U1, n["note_id"])
    assert n["promotion"]["status"] == "revoked"
    assert n["status"] == "draft"                  # note itself untouched
    n = svc.promote(U1, n["note_id"])
    assert n["promotion"]["status"] == "active" and n["promotion"]["revision"] == 2


def test_promote_archived_rejected(svc):
    n = svc.create(U1, title="t")
    svc.transition(U1, n["note_id"], "archived")
    with pytest.raises(ValueError):
        svc.promote(U1, n["note_id"])


# ---------------------------------------------------------------------------
# HTTP surface — flag-gated read API
# ---------------------------------------------------------------------------

def _client(tmp_path, flag: bool):
    settings = make_settings(tmp_path)
    if flag:
        settings.raw["v5"] = {"shelf_notes_v1": True}
    app = create_app(settings, frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def test_api_404_when_flag_off(tmp_path):
    with _client(tmp_path, flag=False) as c:
        u = register(c, "flagoff")
        r = u.req("GET", "/api/v5/shelf/notes")
        assert r.status_code == 404


def test_api_requires_auth(tmp_path):
    with _client(tmp_path, flag=True) as c:
        c.cookies.clear()
        r = c.get("/api/v5/shelf/notes")
        assert r.status_code == 401


def test_api_list_get_revisions_and_isolation(tmp_path):
    with _client(tmp_path, flag=True) as c:
        u1 = register(c, "alice_wp19")
        u2 = register(c, "bob_wp19")
        # seed notes through the service backing the app's data_root
        svc = ShelfNoteService(tmp_path / "data" / "v5_shelf_notes.sqlite3")
        uid1 = u1.data["user_id"]
        uid2 = u2.data["user_id"]
        mine = svc.create({"user_id": uid1}, title="alice note", body="secret")
        svc.promote_evidence({"user_id": uid1},
                             evidence="rama://evidence/ev_42",
                             title="promoted", body="b")
        glob = svc.create({"user_id": "admin", "is_admin": True},
                          title="global", scope="global")

        r = u1.req("GET", "/api/v5/shelf/notes")
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        ids = {i["note_id"] for i in items}
        assert mine["note_id"] in ids and glob["note_id"] in ids

        r = u2.req("GET", "/api/v5/shelf/notes")
        ids2 = {i["note_id"] for i in r.json()["items"]}
        assert mine["note_id"] not in ids2       # personal isolation
        assert glob["note_id"] in ids2           # global visible

        r = u1.req("GET", f"/api/v5/shelf/notes/{mine['note_id']}")
        assert r.status_code == 200
        note = r.json()["note"]
        assert note["body"] == "secret" and note["status"] == "draft"

        r = u2.req("GET", f"/api/v5/shelf/notes/{mine['note_id']}")
        assert r.status_code == 404               # existence never leaks

        r = u1.req("GET", f"/api/v5/shelf/notes/{mine['note_id']}/revisions")
        assert r.status_code == 200
        assert r.json()["revisions"][0]["revision"] == 1

        # promoted note exposes provenance + promotion via the API
        promo = next(i for i in items if i["origin"] == "promotion")
        r = u1.req("GET", f"/api/v5/shelf/notes/{promo['note_id']}")
        note = r.json()["note"]
        assert note["status"] == "published"
        assert note["promotion"]["status"] == "active"
        assert any(p["kind"] == "promotion_source"
                   and p["ref"] == "evidence/ev_42"
                   for p in note["provenance"])

        # tag filter
        r = u1.req("GET", "/api/v5/shelf/notes", params={"tag": "research"})
        assert all("research" in i["tags"] for i in r.json()["items"])


def test_urn_resolution_owner_scoped(tmp_path):
    """rama://shelf_note/<id> resolves via the WP-03 resolver with the
    same owner/global authz — cross-owner resolves 404."""
    with _client(tmp_path, flag=True) as c:
        u1 = register(c, "urn_a")
        u2 = register(c, "urn_b")
        svc = ShelfNoteService(tmp_path / "data" / "v5_shelf_notes.sqlite3")
        n = svc.create({"user_id": u1.data["user_id"]}, title="t", body="b")
        urn = f"rama://shelf_note/{n['note_id']}"
        r = u1.req("GET", "/api/v5/resources/resolve", params={"urn": urn})
        assert r.status_code == 200
        body = r.json()
        assert body["type"] == "shelf_note" and body["state"] == "active"
        assert body["scope"]["owner_id"] == u1.data["user_id"]
        assert u2.req("GET", "/api/v5/resources/resolve",
                      params={"urn": urn}).status_code == 404
