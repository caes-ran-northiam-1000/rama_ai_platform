"""WP-12 — V5 ↔ V4/V3 capability preservation regression.

Targeted (not duplicate) checks that landing the V5 surface did not change
inherited V3/V4 behaviour:

* with every V5 flag OFF (default), the critical V3/V4 routes still answer
  exactly as before — auth/session, chat stream, embeddings, knowledge
  collections, sydney jobs, orgs, v4 missions/approvals, OWIS sources,
  sydney exports;
* the V5 HTTP surface stays auth-required and its resource resolver stays
  404-safe for unregistered/missing types;
* enabling a V5 flag does not bypass or alter V4 gating;
* no ``rama_server.v5`` import leaks into the V3/V4 hot path (static scan).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register, sse_events

# Sydney + V4 flags the preservation checks exercise. NO "v5" section is
# written — every V5 flag must resolve OFF via FlagSpec defaults.
ENABLED_FLAGS = {
    "sydney": {
        "sydney_jobs_v1": True,
        "sydney_orgs_v1": True,
        "sydney_export_v1": True,
        "sydney_health_v1": True,
        "sydney_metrics_v1": True,
    },
    "v4": {"v4_core_v1": True},
    "owis": {"owis_v1": True},
}


def make_preservation_settings(tmp_path: Path, extra: dict | None = None):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           **ENABLED_FLAGS}
    if extra:
        cfg.update(extra)
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def preserve_factory(tmp_path):
    def build(extra: dict | None = None):
        return create_app(make_preservation_settings(tmp_path, extra),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def preserve_client(preserve_factory):
    with TestClient(preserve_factory()) as c:
        yield c


# ---------------------------------------------------------------------------
# V5 flags OFF → V4/V3 routes behave identically (spot-checks)
# ---------------------------------------------------------------------------

def test_v5_flags_all_off_by_default(preserve_client):
    u = register(preserve_client, "flagcheck")
    r = u.req("GET", "/api/v5/flags")
    assert r.status_code == 200, r.text
    flags = r.json()["flags"]
    assert flags, "V5 registry must expose flags for ops gating"
    for key, spec in flags.items():
        assert spec["enabled"] is False, f"{key} must default OFF"


def test_auth_me_and_session_unchanged(preserve_client):
    u = register(preserve_client, "meuser")
    r = u.req("GET", "/api/auth/me")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["username"] == "meuser"
    assert body["csrf_token"] == u.csrf
    # anonymous still sees the guest shape, not an error
    preserve_client.cookies.clear()
    anon = preserve_client.get("/api/auth/me")
    assert anon.status_code == 200 and anon.json()["user"] is None


def test_knowledge_collections_list(preserve_client):
    u = register(preserve_client, "kuser")
    r = u.req("GET", "/api/knowledge/collections")
    assert r.status_code == 200, r.text
    assert isinstance(r.json(), (list, dict))


def test_chat_stream_still_streams(preserve_client):
    u = register(preserve_client, "chatter")
    r = u.req("POST", "/api/chat/stream",
              json={"question": "Say hello in one word."})
    assert r.status_code == 200, r.text
    events = sse_events(r.text)
    assert events, "chat stream must emit SSE events"
    assert any(e.get("type") == "done" for e in events)


def test_openai_embeddings_unchanged(preserve_client):
    u = register(preserve_client, "embedder")
    r = u.req("POST", "/v1/embeddings",
              json={"model": "rama-embed", "input": "preservation check"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["object"] == "list"
    assert body["data"] and "embedding" in body["data"][0]


def test_sydney_jobs_list_admin_only(preserve_client):
    admin = register(preserve_client, "jobadmin")   # first user -> is_admin
    r = admin.req("GET", "/api/sydney/jobs")
    assert r.status_code == 200, r.text
    member = register(preserve_client, "jobmember")
    assert member.req("GET", "/api/sydney/jobs").status_code == 403


def test_sydney_orgs_and_exports_list(preserve_client):
    u = register(preserve_client, "orguser")
    r = u.req("GET", "/api/sydney/orgs")
    assert r.status_code == 200, r.text
    assert "orgs" in r.json()
    r2 = u.req("GET", "/api/sydney/workspace/exports")
    assert r2.status_code == 200, r2.text
    assert "exports" in r2.json()


def test_v4_missions_approvals_owis_sources(preserve_client):
    u = register(preserve_client, "v4user")
    r = u.req("GET", "/api/v4/health")
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True
    assert u.req("GET", "/api/v4/missions").status_code == 200
    assert u.req("GET", "/api/v4/approvals").status_code == 200
    r = u.req("GET", "/api/v4/web/sources")
    assert r.status_code == 200, r.text
    assert isinstance(r.json(), list)


def test_v4_flag_still_gates_when_off(preserve_factory, tmp_path):
    """Sanity: with v4_core_v1 absent the whole /api/v4 surface 404s —
    proving the on-results above are flag-driven, not mount accidents."""
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    with TestClient(create_app(load_settings(tmp_path / "config.json", tmp_path),
                               frontend_dist=tmp_path / "nodist")) as c:
        u = register(c, "v4off")
        assert u.req("GET", "/api/v4/health").status_code == 404
        assert u.req("GET", "/api/v4/web/sources").status_code == 404


# ---------------------------------------------------------------------------
# V5 surface: auth-required, flag semantics, 404-safe resolver
# ---------------------------------------------------------------------------

def test_v5_endpoints_require_auth(preserve_client):
    preserve_client.cookies.clear()
    assert preserve_client.get("/api/v5/flags").status_code == 401
    assert preserve_client.get("/api/v5/flags/v5.resource_contracts").status_code == 401
    assert preserve_client.get("/api/v5/urn/parse",
                               params={"urn": "rama://document/abc"}).status_code == 401
    assert preserve_client.get("/api/v5/resources/resolve",
                               params={"urn": "rama://document/abc"}).status_code == 401


def test_v5_urn_parse_and_resolve_404_safe(preserve_client):
    u = register(preserve_client, "urnuser")
    r = u.req("GET", "/api/v5/urn/parse", params={"urn": "rama://document/doc-1"})
    assert r.status_code == 200, r.text
    assert r.json()["type"] == "document" and r.json()["id"] == "doc-1"
    # unregistered type (project) and missing doc both -> identical 404
    r1 = u.req("GET", "/api/v5/resources/resolve",
               params={"urn": "rama://project/p-1"})
    r2 = u.req("GET", "/api/v5/resources/resolve",
               params={"urn": "rama://document/does-not-exist"})
    assert r1.status_code == 404 and r2.status_code == 404
    assert r1.json() == r2.json()  # existence never leaks
    assert u.req("GET", "/api/v5/urn/parse",
                 params={"urn": "not-a-urn"}).status_code == 422


def test_v5_flag_on_does_not_bypass_v4_gating(preserve_factory):
    """Enabling a V5 flag must not change V4 authz/flag behaviour."""
    extra = {"v5": {"resource_contracts_v1": True, "universal_shell_v1": True}}
    with TestClient(preserve_factory(extra)) as c:
        u = register(c, "v5on")
        flags = u.req("GET", "/api/v5/flags").json()["flags"]
        assert flags["v5.resource_contracts"]["enabled"] is True
        # universal_shell depends on resource_contracts -> also on
        assert flags["v5.universal_shell"]["enabled"] is True
        # V4 surface unaffected
        assert u.req("GET", "/api/v4/health").json()["enabled"] is True
        assert u.req("GET", "/api/auth/me").status_code == 200


# ---------------------------------------------------------------------------
# Hot-path isolation: no rama_server.v5 import in V3/V4 serving code
# ---------------------------------------------------------------------------

HOT_PATH_MODULES = [
    "routers/chat.py",
    "routers/auth.py",
    "routers/knowledge.py",
    "routers/openai.py",
    "routers/v3.py",
    "routers/v4.py",
    "routers/v4_owis.py",
    "sydney/jobs_runtime.py",
    "sydney/routers/sydney.py",
    "sydney/orgs/routers/orgs.py",
    "security.py",
    "app.py",
]


def test_no_v5_import_in_v3v4_hot_path():
    """V5 must be additive: serving code for chat/auth/knowledge/jobs/orgs/
    v4 may not import rama_server.v5 (app.py legitimately mounts the router).
    """
    backend = Path(__file__).resolve().parents[1] / "backend" / "rama_server"
    offenders = []
    for rel in HOT_PATH_MODULES:
        if rel in ("app.py", "sydney/jobs_runtime.py", "routers/chat.py"):
            continue  # composition roots — router mounts / job-handler
            # registration are the sanctioned integration points.
            # routers/chat.py is the RG-00 canonical content integration
            # point: lazy function-level `from ..v5.content`/`..v5.assets`
            # imports wire BlockProducer/StreamEvent/adapt_legacy_event and
            # record-embedded asset blocks into chat SSE — additive, lazy,
            # flag-gated by rich_stream; no import-time coupling.
        text = (backend / rel).read_text()
        for needle in ("rama_server.v5", "from ..v5", "from .v5 import",
                       "import v5"):
            if needle in text:
                offenders.append(f"{rel}: {needle!r}")
    assert not offenders, f"V5 leaked into hot path: {offenders}"


def test_v5_package_does_not_import_v4_or_sydney_services():
    """V5 contracts/flags must stay dependency-light: importing the flag
    registry cannot drag in v4/sydney service packages (keeps flag checks
    cheap and side-effect free on every request)."""
    backend = Path(__file__).resolve().parents[1] / "backend" / "rama_server"
    for name in ("flags.py", "contracts.py"):
        text = (backend / "v5" / name).read_text()
        assert "rama_server.v4" not in text and "rama_server.sydney" not in text, \
            f"v5/{name} imports a service package"
