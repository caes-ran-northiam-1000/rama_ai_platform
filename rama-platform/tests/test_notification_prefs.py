"""Notification preferences: ``notification_prefs`` round-trip + emit filtering.

Covers the additive ``notification_prefs`` key inside the account preferences
JSON section (GET/PATCH /api/account/preferences) and the kind→pref opt-out
map enforced by ``emit_notification`` (default ON when the pref is missing).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.sydney.notifications.service import emit_notification

from conftest import register


@pytest.fixture
def prefs_settings(tmp_path):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": {"sydney_notifications_v1": True}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def prefs_client(tmp_path, prefs_settings):
    with TestClient(create_app(prefs_settings, frontend_dist=tmp_path / "nodist")) as c:
        yield c


def _uid(u) -> str:
    return u.data["user_id"]


# ---- preferences round-trip ----------------------------------------------------

def test_notification_prefs_round_trip(prefs_client):
    u = register(prefs_client, "nprefs")

    # absent by default — GET still succeeds and has no key
    r = u.req("GET", "/api/account/preferences")
    assert r.status_code == 200, r.text
    assert "notification_prefs" not in r.json()

    # partial patch: only job off
    r = u.req("PATCH", "/api/account/preferences",
              json={"notification_prefs": {"job": False}})
    assert r.status_code == 200, r.text
    assert r.json()["notification_prefs"] == {"job": False}

    # GET reflects it; other prefs untouched
    body = u.req("GET", "/api/account/preferences").json()
    assert body["notification_prefs"] == {"job": False}
    assert body["streaming_enabled"] is True

    # second patch merges, does not clobber
    r = u.req("PATCH", "/api/account/preferences",
              json={"notification_prefs": {"canvas_comment": False, "digest": True}})
    assert r.status_code == 200, r.text
    assert r.json()["notification_prefs"] == {
        "job": False, "canvas_comment": False, "digest": True}

    # mixed patch with a regular pref in the same body
    r = u.req("PATCH", "/api/account/preferences",
              json={"memory_enabled": True,
                    "notification_prefs": {"job": True}})
    assert r.status_code == 200, r.text
    assert r.json()["memory_enabled"] is True
    assert r.json()["notification_prefs"]["job"] is True
    assert r.json()["notification_prefs"]["canvas_comment"] is False


def test_notification_prefs_validation(prefs_client):
    u = register(prefs_client, "nprefbad")
    # non-bool value rejected
    r = u.req("PATCH", "/api/account/preferences",
              json={"notification_prefs": {"job": "yes"}})
    assert r.status_code == 400
    # unknown key rejected
    r = u.req("PATCH", "/api/account/preferences",
              json={"notification_prefs": {"sms": True}})
    assert r.status_code == 400
    # non-dict rejected
    r = u.req("PATCH", "/api/account/preferences",
              json={"notification_prefs": True})
    assert r.status_code == 400
    # nothing was persisted by the failed patches
    body = u.req("GET", "/api/account/preferences").json()
    assert "notification_prefs" not in body


# ---- emit filtering --------------------------------------------------------------

def _emit_all(app_state, uid):
    """Emit one of each mapped kind plus an unmapped kind; return results."""
    return {
        "job": emit_notification(app_state, uid, "job", "Job done"),
        "canvas": emit_notification(app_state, uid, "canvas.comment", "Comment"),
        "digest": emit_notification(app_state, uid, "digest", "Digest"),
        "other": emit_notification(app_state, uid, "misc", "Misc"),
    }


def test_emit_default_on_when_pref_missing(prefs_client):
    u = register(prefs_client, "ndefault")
    uid = _uid(u)
    out = _emit_all(prefs_client.app.state, uid)
    assert all(v is not None for v in out.values())


def test_emit_suppressed_by_pref(prefs_client):
    u = register(prefs_client, "nsupp")
    uid = _uid(u)
    app_state = prefs_client.app.state

    # turn job + canvas_comment off via the real endpoint
    r = u.req("PATCH", "/api/account/preferences",
              json={"notification_prefs": {"job": False, "canvas_comment": False}})
    assert r.status_code == 200, r.text

    out = _emit_all(app_state, uid)
    assert out["job"] is None            # suppressed
    assert out["canvas"] is None         # suppressed
    assert out["digest"] is not None     # missing pref -> default ON
    assert out["other"] is not None      # unmapped kind -> always delivered

    # nothing was written for the suppressed kinds
    svc = app_state.notifications_service
    kinds = {n["kind"] for n in svc.list(uid)}
    assert "job" not in kinds and "canvas.comment" not in kinds
    assert "digest" in kinds and "misc" in kinds

    # re-enabling job restores delivery
    u.req("PATCH", "/api/account/preferences",
          json={"notification_prefs": {"job": True}})
    assert emit_notification(app_state, uid, "job", "Back") is not None
