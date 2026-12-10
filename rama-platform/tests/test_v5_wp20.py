"""WP-20 tests — V5 personal context (Phase 8): scope isolation,
explicit-vs-inferred precedence, expiry/confirmation, correction/supersede.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from rama_server.v5.context import (ContextAccessError, ContextKind,
                                    ContextNotFoundError, ContextScope,
                                    ContextService, ContextSource,
                                    EpistemicStatus, ItemStatus, prompt_lines)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _actor(uid: str = "u1", **kw) -> dict:
    return {"user_id": uid, "role": kw.pop("role", "editor"),
            "project_id": kw.pop("project_id", None),
            "session_id": kw.pop("session_id", None),
            "conversation_id": kw.pop("conversation_id", None),
            "org_id": None, **kw}


@pytest.fixture
def svc(tmp_path):
    return ContextService(tmp_path / "ctx.sqlite3")


def _inferred(svc, actor, content="user prefers terse answers", **kw):
    kw.setdefault("kind", "inferred_pattern")
    kw.setdefault("confidence", 0.8)
    kw.setdefault("evidence", [{"ref": "chat:c1", "note": "repeated"}])
    kw.setdefault("source", "system_inference")
    return svc.create(actor, content, **kw)


# ------------------------------------------------------------- creation gates

def test_user_statement_items_activate_immediately(svc):
    it = svc.create(_actor(), "I want bullet points", kind="explicit_preference")
    assert it["status"] == "active"
    assert it["epistemic"] == "user_stated"
    assert it["scope"] == "user"


def test_system_sources_land_proposed_never_silent(svc):
    for src in ("system_inference", "system_observation", "import", "legacy"):
        it = svc.create(_actor(), f"obs {src}", kind="fact", source=src)
        assert it["status"] == "proposed", src
    # even an explicit_preference kind cannot self-activate from a
    # non-user source — nothing inferred silently becomes instruction
    it = svc.create(_actor(), "pref?", kind="explicit_preference",
                    source="system_inference")
    assert it["status"] == "proposed"


def test_inferred_pattern_requires_confidence_and_evidence(svc):
    with pytest.raises(ValueError):
        svc.create(_actor(), "x", kind="inferred_pattern",
                   confidence=None, evidence=[{"a": 1}],
                   source="system_inference")
    with pytest.raises(ValueError):
        svc.create(_actor(), "x", kind="inferred_pattern", confidence=0.5,
                   evidence=[], source="system_inference")
    with pytest.raises(ValueError):
        svc.create(_actor(), "x", kind="inferred_pattern", confidence=1.5,
                   evidence=[{"a": 1}], source="system_inference")


def test_scope_binding_required(svc):
    with pytest.raises(ValueError):
        svc.create(_actor(), "x", kind="fact", scope="session")
    with pytest.raises(ValueError):
        svc.create(_actor(), "x", kind="fact", scope="conversation")
    with pytest.raises(ValueError):
        svc.create(_actor(), "x", kind="fact", scope="project")
    it = svc.create(_actor(session_id="s1"), "x", kind="fact", scope="session")
    assert it["session_id"] == "s1"
    it = svc.create(_actor(conversation_id="c9"), "x", kind="fact",
                    scope="conversation")
    assert it["conversation_id"] == "c9"
    it = svc.create(_actor(project_id="p1"), "x", kind="fact", scope="project")
    assert it["project_id"] == "p1"


# ------------------------------------------------------------ scope isolation

def test_user_scope_is_owner_only(svc):
    svc.create(_actor("u1"), "secret pref", kind="explicit_preference")
    svc.create(_actor("u2"), "other pref", kind="explicit_preference")
    r1 = svc.retrieve(_actor("u1"))
    r2 = svc.retrieve(_actor("u2"))
    assert [i["content"] for i in r1["items"]] == ["secret pref"]
    assert [i["content"] for i in r2["items"]] == ["other pref"]
    with pytest.raises(ContextNotFoundError):
        svc.get(_actor("u2"),
                svc.list(_actor("u1"), include_all_status=True)[0]["context_id"])


def test_conversation_scope_isolated_per_conversation(svc):
    a = _actor("u1", conversation_id="conv-A")
    b = _actor("u1", conversation_id="conv-B")
    svc.create(a, "draft outline for novel", kind="fact", scope="conversation")
    rA = svc.retrieve(a, conversation_id="conv-A")
    rB = svc.retrieve(b, conversation_id="conv-B")
    assert len(rA["items"]) == 1
    assert rB["items"] == []
    # no conversation_id in request → conversation items never leak
    assert svc.retrieve(_actor("u1"))["items"] == []


def test_session_scope_isolated_per_session(svc):
    svc.create(_actor("u1", session_id="s1"), "temp note", kind="fact",
               scope="session")
    assert len(svc.retrieve(_actor("u1", session_id="s1"),
                            session_id="s1")["items"]) == 1
    assert svc.retrieve(_actor("u1", session_id="s2"),
                        session_id="s2")["items"] == []


def test_project_scope_shared_within_project_only(svc):
    svc.create(_actor("u1", project_id="p1"), "project decision: use sqlite",
               kind="commitment", scope="project")
    svc.create(_actor("u2", project_id="p1"), "shared fact", kind="fact",
               scope="project")
    svc.create(_actor("u3", project_id="p2"), "other project", kind="fact",
               scope="project")
    r = svc.retrieve(_actor("u1", project_id="p1"), project_id="p1")
    contents = {i["content"] for i in r["items"]}
    assert contents == {"project decision: use sqlite", "shared fact"}
    r2 = svc.retrieve(_actor("u3", project_id="p2"), project_id="p2")
    assert {i["content"] for i in r2["items"]} == {"other project"}


def test_project_write_matrix(svc):
    item = svc.create(_actor("u1", project_id="p1"), "dec", kind="fact",
                      scope="project")
    # viewer role cannot write shared project items
    viewer = _actor("u2", project_id="p1", role="viewer")
    with pytest.raises(ContextAccessError):
        svc.update(viewer, item["context_id"], content="hijack")
    # editor bound to same project can
    ed = svc.update(_actor("u2", project_id="p1"), item["context_id"],
                    content="dec v2")
    assert ed["content"] == "dec v2"
    # editor on a different project cannot even read it
    with pytest.raises(ContextNotFoundError):
        svc.get(_actor("u3", project_id="p2"), item["context_id"])


def test_direct_reads_enforce_session_and_conversation_bindings(svc):
    owner = _actor("u1", session_id="session-A", conversation_id="conversation-A")
    session_item = svc.create(
        owner, "session-only secret", kind="fact", scope="session"
    )
    conversation_item = svc.create(
        owner, "conversation-only secret", kind="fact", scope="conversation"
    )

    # Owner identity alone must not bypass narrower scope bindings.
    unbound = _actor("u1")
    assert svc.list(unbound, include_all_status=True) == []
    with pytest.raises(ContextNotFoundError):
        svc.get(unbound, session_item["context_id"], include_all_status=True)
    with pytest.raises(ContextNotFoundError):
        svc.get(unbound, conversation_item["context_id"], include_all_status=True)

    # Exact matching bindings permit reads; a different binding does not.
    assert {x["context_id"] for x in svc.list(
        owner, include_all_status=True
    )} == {session_item["context_id"], conversation_item["context_id"]}
    with pytest.raises(ContextNotFoundError):
        svc.get(_actor("u1", session_id="session-B"),
                session_item["context_id"], include_all_status=True)
    with pytest.raises(ContextNotFoundError):
        svc.get(_actor("u1", conversation_id="conversation-B"),
                conversation_item["context_id"], include_all_status=True)


def test_context_revisions_enforce_session_binding(svc):
    owner = _actor("u1", session_id="session-A")
    item = svc.create(owner, "session fact", kind="fact", scope="session")
    svc.update(owner, item["context_id"], content="corrected session fact")

    with pytest.raises(ContextAccessError):
        svc.revisions(_actor("u1"), item["context_id"])
    with pytest.raises(ContextAccessError):
        svc.revisions(_actor("u1", session_id="session-B"),
                      item["context_id"])
    assert len(svc.revisions(owner, item["context_id"])) == 1


def test_project_scoped_direct_reads_require_matching_project(svc):
    owner = _actor("u1", project_id="project-A")
    item = svc.create(owner, "project decision", kind="fact", scope="project")

    assert svc.list(_actor("u1"), include_all_status=True) == []
    with pytest.raises(ContextNotFoundError):
        svc.get(_actor("u1"), item["context_id"], include_all_status=True)
    with pytest.raises(ContextNotFoundError):
        svc.get(_actor("u1", project_id="project-B"),
                item["context_id"], include_all_status=True)
    assert svc.get(owner, item["context_id"])["content"] == "project decision"


# ------------------------------------------------------- precedence & expiry

def test_explicit_outranks_inferred_in_retrieval(svc):
    _inferred(svc, _actor("u1"))
    svc.create(_actor("u1"), "always cite sources", kind="explicit_preference")
    # confirm the inference so it is retrievable at all
    inf = svc.list(_actor("u1"), kind="inferred_pattern",
                   include_all_status=True)[0]
    svc.confirm(_actor("u1"), inf["context_id"])
    res = svc.retrieve(_actor("u1"))
    kinds = [i["kind"] for i in res["items"]]
    assert kinds[0] == "explicit_preference"
    assert kinds[-1] == "inferred_pattern"
    # confidence never promotes inference above explicit (§3.4)
    _inferred(svc, _actor("u1"), confidence=0.99,
              evidence=[{"ref": "x"}], content="strong guess")
    inf2 = [i for i in svc.list(_actor("u1"), kind="inferred_pattern",
                                include_all_status=True)
            if i["content"] == "strong guess"][0]
    svc.confirm(_actor("u1"), inf2["context_id"])
    res = svc.retrieve(_actor("u1"))
    assert res["items"][0]["kind"] == "explicit_preference"


def test_inferred_excluded_until_confirmed_and_labelled_after(svc):
    it = _inferred(svc, _actor("u1"))
    assert it["status"] == "proposed"
    res = svc.retrieve(_actor("u1"))
    assert res["items"] == []           # proposed is invisible by default
    res2 = svc.retrieve(_actor("u1"), include_proposed=True)
    assert len(res2["items"]) == 1
    assert "UNCONFIRMED INFERENCE" in res2["labels"][0]
    svc.confirm(_actor("u1"), it["context_id"])
    res3 = svc.retrieve(_actor("u1"))
    assert len(res3["items"]) == 1
    assert "inferred pattern" in res3["labels"][0]
    assert "not user-stated" in res3["labels"][0]
    # epistemic stays system_inferred — confirmation ≠ rewriting provenance
    assert res3["items"][0]["epistemic"] == "system_inferred"
    assert res3["items"][0]["last_confirmed_at"] is not None


def test_reject_and_dispute_remove_from_retrieval(svc):
    it = _inferred(svc, _actor("u1"))
    svc.reject(_actor("u1"), it["context_id"])
    assert svc.retrieve(_actor("u1"), include_proposed=True)["items"] == []
    it2 = _inferred(svc, _actor("u1"), content="another", confidence=0.5,
                    evidence=[{"r": 1}])
    svc.confirm(_actor("u1"), it2["context_id"])
    assert len(svc.retrieve(_actor("u1"))["items"]) == 1
    svc.dispute(_actor("u1"), it2["context_id"])
    assert svc.retrieve(_actor("u1"))["items"] == []
    assert svc.retrieve(_actor("u1"), include_disputed=True)["count"] == 1


def test_expiry_default_ttl_and_sweep(svc):
    it = _inferred(svc, _actor("u1"))
    exp = datetime.fromisoformat(it["expires_at"])
    assert exp > datetime.now(timezone.utc) + timedelta(days=29)
    # explicit expiry in the past → dropped from retrieval
    past = _iso(datetime.now(timezone.utc) - timedelta(days=1))
    svc.update(_actor("u1"), it["context_id"], expires_at=past)
    assert svc.retrieve(_actor("u1"), include_proposed=True)["items"] == []
    assert svc.sweep_expired() == 1
    assert svc.list(_actor("u1"), include_all_status=True)[0]["status"] \
        == "expired"


def test_confirm_transition_rules(svc):
    it = svc.create(_actor(), "x", kind="fact")          # already active
    with pytest.raises(ValueError):
        svc.confirm(_actor(), it["context_id"])
    prop = svc.create(_actor(), "y", kind="fact",
                      source="system_observation")
    svc.confirm(_actor(), prop["context_id"])
    with pytest.raises(ValueError):                       # can't re-confirm
        svc.confirm(_actor(), prop["context_id"])


# ------------------------------------------------------- correction/supersede

def test_update_bumps_version_and_marks_user_corrected(svc):
    it = svc.create(_actor(), "prefers long answers",
                    kind="explicit_preference")
    upd = svc.update(_actor(), it["context_id"], content="prefers short answers",
                     reason="changed mind")
    assert upd["version"] == 2
    assert upd["epistemic"] == "user_corrected"
    assert upd["status"] == "active"
    revs = svc.revisions(_actor(), it["context_id"])
    assert len(revs) == 1 and revs[0]["version"] == 2


def test_supersede_preserves_history(svc):
    old = svc.create(_actor(), "likes tea", kind="fact")
    new = svc.supersede(_actor(), old["context_id"], content="likes coffee",
                        reason="changed")
    assert new["supersedes_id"] == old["context_id"]
    old_now = svc.get(_actor(), old["context_id"], include_all_status=True)
    assert old_now["status"] == "superseded"
    assert old_now["superseded_by"] == new["context_id"]
    # retrieval shows only the new item
    res = svc.retrieve(_actor())
    assert [i["content"] for i in res["items"]] == ["likes coffee"]
    with pytest.raises(ValueError):
        svc.supersede(_actor(), old["context_id"], content="again")


def test_delete_removes_row_keeps_audit(svc):
    it = svc.create(_actor(), "gone", kind="fact")
    svc.delete(_actor(), it["context_id"], reason="privacy")
    with pytest.raises(ContextNotFoundError):
        svc.get(_actor(), it["context_id"], include_all_status=True)
    with svc.connect() as conn:
        audits = conn.execute(
            "SELECT action FROM context_audit WHERE context_id=?",
            (it["context_id"],)).fetchall()
    assert any(r["action"] == "delete" for r in audits)


def test_cross_user_cannot_mutate(svc):
    it = svc.create(_actor("u1"), "mine", kind="fact")
    for fn in (lambda: svc.update(_actor("u2"), it["context_id"],
                                  content="x"),
               lambda: svc.delete(_actor("u2"), it["context_id"]),
               lambda: svc.confirm(_actor("u2"), it["context_id"])):
        with pytest.raises((ContextAccessError, ContextNotFoundError, ValueError)):
            fn()


def test_prompt_lines_always_label(svc):
    svc.create(_actor(), "cite sources", kind="explicit_preference")
    _inferred(svc, _actor(), "guess", confidence=0.4,
              evidence=[{"r": 1}])
    res = svc.retrieve(_actor(), include_proposed=True)
    assert len(res["labels"]) == 2
    assert any("explicit user preference" in ln for ln in res["labels"])
    assert any("UNCONFIRMED INFERENCE" in ln for ln in res["labels"])


# ------------------------------------------------------------- HTTP surface

def _ctx_settings(tmp_path):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": {"context_memory_v1": True, "resource_contracts_v1": True}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    from rama_server.settings import load_settings
    return load_settings(tmp_path / "config.json", tmp_path)


def test_http_flag_off_404s(app_factory, tmp_path):
    """Default settings have the flag OFF → whole surface 404s."""
    from fastapi.testclient import TestClient
    from conftest import make_settings, register
    from rama_server.app import create_app
    with TestClient(create_app(make_settings(tmp_path),
                               frontend_dist=tmp_path / "nodist")) as c:
        u = register(c, "wp20off")
        r = u.req("GET", "/api/v5/context/items")
        assert r.status_code == 404
        r = u.req("GET", "/api/v5/context/retrieve")
        assert r.status_code == 404


def test_http_crud_and_retrieve(tmp_path):
    from fastapi.testclient import TestClient
    from conftest import register
    from rama_server.app import create_app
    with TestClient(create_app(_ctx_settings(tmp_path),
                               frontend_dist=tmp_path / "nodist")) as c:
        u = register(c, "wp20on")
        r = u.req("POST", "/api/v5/context/items", json={
            "content": "always use citations", "kind": "explicit_preference"})
        assert r.status_code == 201, r.text
        cid = r.json()["item"]["context_id"]
        r = u.req("POST", "/api/v5/context/items", json={
            "content": "maybe likes lists", "kind": "inferred_pattern",
            "confidence": 0.6, "source": "system_inference",
            "evidence": [{"ref": "chat:1"}]})
        iid = r.json()["item"]["context_id"]
        assert r.json()["item"]["status"] == "proposed"
        # proposed invisible to retrieve until confirmed
        r = u.req("GET", "/api/v5/context/retrieve")
        assert r.json()["count"] == 1
        u.req("POST", f"/api/v5/context/items/{iid}/confirm")
        r = u.req("GET", "/api/v5/context/retrieve")
        body = r.json()
        assert body["count"] == 2
        assert body["items"][0]["kind"] == "explicit_preference"
        assert any("inferred pattern" in ln for ln in body["labels"])
        # correction
        r = u.req("PATCH", f"/api/v5/context/items/{cid}",
                  json={"content": "prefer footnotes"})
        assert r.json()["item"]["epistemic"] == "user_corrected"
        # delete
        r = u.req("DELETE", f"/api/v5/context/items/{iid}")
        assert r.status_code == 200
        r = u.req("GET", "/api/v5/context/items")
        assert r.json()["count"] == 1



def test_http_context_reads_require_matching_scope_binding(tmp_path):
    from fastapi.testclient import TestClient
    from conftest import register
    from rama_server.app import create_app

    with TestClient(create_app(_ctx_settings(tmp_path),
                               frontend_dist=tmp_path / "nodist")) as c:
        u = register(c, "wp20scope")
        created = u.req("POST", "/api/v5/context/items", json={
            "content": "session-private note",
            "kind": "fact",
            "scope": "session",
            "session_id": "session-A",
        })
        assert created.status_code == 201, created.text
        cid = created.json()["item"]["context_id"]

        # List/get/revision routes must not fall back to owner-only access.
        assert u.req("GET", "/api/v5/context/items").json()["count"] == 0
        assert u.req("GET", f"/api/v5/context/items/{cid}").status_code == 404
        assert u.req(
            "GET", f"/api/v5/context/items/{cid}/revisions"
        ).status_code == 403

        assert u.req(
            "GET", "/api/v5/context/items?session_id=session-A"
        ).json()["count"] == 1
        assert u.req(
            "GET", f"/api/v5/context/items/{cid}?session_id=session-A"
        ).status_code == 200
        assert u.req(
            "GET", f"/api/v5/context/items/{cid}?session_id=session-B"
        ).status_code == 404
def test_http_rejects_caller_forged_epistemic_origin(tmp_path):
    from fastapi.testclient import TestClient
    from conftest import register
    from rama_server.app import create_app

    with TestClient(create_app(_ctx_settings(tmp_path),
                               frontend_dist=tmp_path / "nodist")) as c:
        u = register(c, "wp20epistemic")
        response = u.req("POST", "/api/v5/context/items", json={
            "content": "system-generated statement",
            "kind": "fact",
            "source": "system_inference",
            "epistemic": "user_stated",
        })
        assert response.status_code == 400, response.text
        assert u.req(
            "GET", "/api/v5/context/retrieve"
        ).json()["count"] == 0
