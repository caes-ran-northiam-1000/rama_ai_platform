"""Authz regression tests for ``POST /api/v4/portability/import`` (F1).

The importer must never let a caller steer a bundle section at a non-v4
table (``api_keys``, ``model_profiles``, ``request_metrics``,
``activity_log``, ``eval_runs``, ``sessions``, ``users`` …), must reject
pk/store drift from the canonical section plan, and must record the audit
event under the *authenticated* principal — never a client-supplied
``actor``.
"""
from __future__ import annotations

import importlib
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v4.portability import PortabilityError

from conftest import register

_import_mod = importlib.import_module("rama_server.v4.portability.import")
import_bundle = _import_mod.import_bundle
export_workspace_bundle = importlib.import_module(
    "rama_server.v4.portability.bundle").export_workspace_bundle


def _settings(tmp_path: Path):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v4": {"v4_core_v1": True},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(_settings(tmp_path),
                               frontend_dist=tmp_path / "nodist")) as c:
        yield c


@pytest.fixture
def users(client):
    return register(client, "padmin"), register(client, "pmember")


def _seeded_bundle(client, user, workspace_id="ws-a"):
    """Export a bundle guaranteed to contain the ``missions`` section."""
    r = user.req("POST", "/api/v4/missions",
                 json={"title": "seed", "goal": "g",
                       "workspace_id": workspace_id})
    assert r.status_code == 201, r.text
    return _export(client, user, workspace_id)


def _export(client, user, workspace_id="ws-a"):
    r = user.req("POST", "/api/v4/portability/export",
                 json={"workspace_id": workspace_id})
    assert r.status_code == 200, r.text
    return r.json()


def _import(client, user, bundle, **extra):
    body = {"bundle": bundle, "workspace_id": "ws-b", **extra}
    return user.req("POST", "/api/v4/portability/import", json=body)


def _unit_bundle(tmp_path: Path) -> dict:
    """A real exported bundle against throwaway sqlite stores."""
    v4db = tmp_path / "v4.sqlite3"
    con = sqlite3.connect(v4db)
    con.executescript(
        "CREATE TABLE v4_missions (id TEXT PRIMARY KEY, tenant_id TEXT,"
        " workspace_id TEXT, title TEXT);"
        "INSERT INTO v4_missions VALUES ('m1','t1','ws-a','hello');")
    con.close()
    return export_workspace_bundle(
        {"v4": str(v4db)}, tenant_id="t1", workspace_id="ws-a")


# ---------------------------------------------------------------------------
# section table allowlist
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad_table", [
    "api_keys", "model_profiles", "request_metrics", "activity_log",
    "eval_runs", "sessions", "users",
])
def test_import_rejects_noncanonical_table(client, users, bad_table):
    """A section retargeted at a platform/security table -> HTTP 400."""
    _, member = users
    bundle = _seeded_bundle(client, member)
    assert "missions" in bundle.get("sections", {})
    bundle["sections"]["missions"]["table"] = bad_table
    r = _import(client, member, bundle)
    assert r.status_code == 400, r.text
    assert bad_table in r.json().get("detail", "")


def test_import_rejects_noncanonical_table_unit(tmp_path):
    """Library-level: import_bundle raises before touching any store."""
    bundle = _unit_bundle(tmp_path)
    bundle["sections"]["missions"]["table"] = "api_keys"
    with pytest.raises(PortabilityError):
        import_bundle(bundle, {"v4": str(tmp_path / "v4.sqlite3")})
    # and the api_keys table was never created/written
    con = sqlite3.connect(tmp_path / "v4.sqlite3")
    names = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert "api_keys" not in names


# ---------------------------------------------------------------------------
# pk / store drift
# ---------------------------------------------------------------------------

def test_import_rejects_pk_drift(client, users):
    """pk=["tenant_id"] would let ``overwrite`` delete a whole tenant."""
    _, member = users
    bundle = _seeded_bundle(client, member)
    assert "missions" in bundle.get("sections", {})
    bundle["sections"]["missions"]["pk"] = ["tenant_id"]
    r = _import(client, member, bundle)
    assert r.status_code == 400, r.text


def test_import_rejects_store_drift(client, users):
    _, member = users
    bundle = _seeded_bundle(client, member)
    assert "missions" in bundle.get("sections", {})
    bundle["sections"]["missions"]["stores"] = ["v4", "not_a_store"]
    bundle["sections"]["missions"]["store"] = "not_a_store"
    r = _import(client, member, bundle)
    assert r.status_code == 400, r.text


# ---------------------------------------------------------------------------
# legit round-trip still works
# ---------------------------------------------------------------------------

def test_legit_export_import_roundtrip(client, users):
    admin, member = users
    # seed a mission so the bundle has at least one section
    r = admin.req("POST", "/api/v4/missions",
                  json={"title": "portability", "goal": "roundtrip",
                        "workspace_id": "ws-src"})
    assert r.status_code == 201, r.text

    bundle = _export(client, admin, "ws-src")
    assert bundle.get("format") == "rama.v4.workspace_bundle"

    r = _import(client, member, bundle, workspace_id="ws-dst")
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["ok"] is True, report.get("errors")
    assert report["workspace_id"] == "ws-dst"

    # re-import is idempotent under the default skip policy
    r2 = _import(client, member, bundle, workspace_id="ws-dst")
    assert r2.status_code == 200, r2.text
    assert r2.json()["ok"] is True


# ---------------------------------------------------------------------------
# actor spoofing
# ---------------------------------------------------------------------------

def _audit_events(data_root: Path) -> list[dict]:
    """All v4_domain_events rows across the app's sqlite stores."""
    rows = []
    for db in data_root.rglob("*.sqlite3"):
        try:
            con = sqlite3.connect(str(db))
            con.row_factory = sqlite3.Row
            have = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='v4_domain_events'").fetchone()
            if have:
                for row in con.execute(
                        "SELECT actor_json, event_type FROM v4_domain_events"):
                    rows.append(dict(row))
            con.close()
        except sqlite3.Error:
            continue
    return rows


def test_actor_spoof_recorded_with_real_principal(client, users, tmp_path):
    """Client-supplied ``actor`` is ignored; audit stores the real user."""
    _, member = users
    bundle = _export(client, member)

    claimed = {"user_id": "attacker-admin", "kind": "admin"}
    r = _import(client, member, bundle, actor=claimed,
                tenant_id="default", workspace_id="ws-audit")
    assert r.status_code == 200, r.text

    events = [e for e in _audit_events(tmp_path / "data")
              if e["event_type"] == "v4.portability.import"]
    assert events, "no portability import audit event written"
    actor = json.loads(events[-1]["actor_json"])
    real_id = member.data.get("user_id") or member.data.get("id")
    assert actor["user_id"] == real_id
    assert actor["user_id"] != "attacker-admin"
    assert actor.get("client_actor_ignored") is True
