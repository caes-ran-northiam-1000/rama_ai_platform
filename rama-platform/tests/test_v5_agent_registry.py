"""V5 agent-registry tests — ``AgentRegistry`` unit + ``/api/v5/agent-catalog``.

Unit coverage: derived agent states, versioned profile pins, idempotent
re-registration, and durable-supervisor adoption. API coverage: flag
gating, admin-only operational inventory (including API-key scope and
non-admin escalation denial), and member-safe discovery with a scoped
read-only API-key contract.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from datetime import datetime, timedelta, UTC
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.routers import v5_agents
from rama_server.v5.agents.catalog import (
    UnknownAgentError,
)
from rama_server.v5.agents.default_profiles import (
    iter_default_profiles,
)
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.agents.registry import (
    AgentRegistry,
    ProfilePinConflictError,
    RegistryState,
)
from rama_server.v5.agents.supervisor import (
    AgentSupervisor,
    SQLiteAgentStore,
)


# ------------------------------------------------------------------ helpers

def _registry(tmp_path: Path | None = None, **kw) -> AgentRegistry:
    store = SQLiteAgentStore(tmp_path / "agents.sqlite3") if tmp_path else None
    kw.setdefault("profile_sources", [iter_default_profiles])
    return AgentRegistry(store=store, **kw)


def _settings(tmp_path: Path, enabled: bool):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": {"agent_registry_v1": enabled,
                  "agent_runtime_v1": enabled,
                  # Agent runtime and registry both depend on resource
                  # contracts; enable the dependency for the on-state.
                  "resource_contracts_v1": enabled}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _client(tmp_path: Path, enabled: bool = True) -> TestClient:
    app = create_app(_settings(tmp_path, enabled),
                     frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def _v2_profile() -> AgentProfile:
    return AgentProfile(agent_type="researcher", version="2.0.0",
                        capabilities={"knowledge.search"})


# ------------------------------------------------------- unit: registration

def test_register_pins_exact_profile_version():
    reg = _registry()
    view = reg.register_agent("a1", agent_type="researcher",
                              version="1.0.0")
    assert view.profile_key == "researcher@1.0.0"
    detail = reg.agent_view("a1")
    assert detail.agent_type == "researcher"
    assert detail.profile_version == "1.0.0"
    assert detail.state is RegistryState.REGISTERED


def test_register_by_explicit_profile_key():
    reg = _registry()
    reg.register_agent("a1", "validator@1.0.0")
    assert reg.agent_view("a1").profile_key == "validator@1.0.0"


def test_unknown_profile_rejected():
    from rama_server.v5.agents.catalog import UnknownProfileError
    reg = _registry()
    with pytest.raises(UnknownProfileError):
        reg.register_agent("a1", "ghost@9.9")


def test_reregistration_same_pin_is_idempotent():
    reg = _registry()
    first = reg.register_agent("a1", agent_type="researcher")
    second = reg.register_agent("a1", agent_type="researcher",
                                version="1.0.0", extra="meta")
    assert first is second or first.profile_key == second.profile_key
    assert len(reg.list_agents()) == 1


def test_reregistration_different_pin_conflicts():
    reg = _registry(profile_sources=[iter_default_profiles,
                                     lambda: (_v2_profile(),)])
    reg.register_agent("a1", "researcher@1.0.0")
    with pytest.raises(ProfilePinConflictError):
        reg.register_agent("a1", "researcher@2.0.0")
    # pin is unchanged
    assert reg.agent_view("a1").profile_key == "researcher@1.0.0"


def test_supervisor_record_adopted_on_reboot(tmp_path):
    """SQLiteAgentStore survives: re-registration must not collide."""
    db = tmp_path / "agents.sqlite3"
    store1 = SQLiteAgentStore(db)
    reg1 = AgentRegistry(profile_sources=[iter_default_profiles],
                         store=store1)
    reg1.register_agent("a1", agent_type="researcher")
    reg1.supervisor.heartbeat("a1")
    store1.close()

    store2 = SQLiteAgentStore(db)
    reg2 = AgentRegistry(profile_sources=[iter_default_profiles],
                         store=store2)
    # catalog is empty after "reboot" — re-register adopts the row
    reg2.register_agent("a1", agent_type="researcher")
    assert reg2.agent_view("a1").state is RegistryState.AVAILABLE
    store2.close()


def test_supervisor_pin_mismatch_conflicts(tmp_path):
    db = tmp_path / "agents.sqlite3"
    store = SQLiteAgentStore(db)
    sup = AgentSupervisor(store)
    sup.register("a1", "researcher@1.0.0")
    reg = AgentRegistry(profile_sources=[iter_default_profiles,
                                         lambda: (_v2_profile(),)],
                        supervisor=sup)
    with pytest.raises(ProfilePinConflictError):
        reg.register_agent("a1", "researcher@2.0.0")
    store.close()


# ----------------------------------------------------------------- unit: state

def _agent(reg: AgentRegistry, agent_id="a1", **kw) -> None:
    reg.register_agent(agent_id, agent_type="researcher", **kw)


def test_state_registered_then_available():
    reg = _registry()
    _agent(reg)
    assert reg.agent_view("a1").state is RegistryState.REGISTERED
    reg.supervisor.heartbeat("a1")
    assert reg.agent_view("a1").state is RegistryState.AVAILABLE


def test_state_busy_with_load():
    reg = _registry()
    _agent(reg)
    reg.supervisor.heartbeat("a1")
    reg.supervisor.assign("a1", "task-1")
    view = reg.agent_view("a1")
    assert view.state is RegistryState.BUSY
    assert view.load == 1
    reg.supervisor.start_run("a1", "task-1")
    # handoff path: run -> handoff -> reviewed frees the agent
    reg.supervisor.submit_handoff("a1", "task-1")
    reg.supervisor.mark_reviewed("a1", "task-1")
    assert reg.agent_view("a1").load == 0
    assert reg.agent_view("a1").state is RegistryState.AVAILABLE


def test_state_degraded_and_unhealthy():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    clock = {"t": now}
    reg = AgentRegistry(
        profile_sources=[iter_default_profiles],
        supervisor=AgentSupervisor(
            clock=lambda: clock["t"], lease_ttl_s=10, unhealthy_after_s=100))
    _agent(reg)
    reg.supervisor.heartbeat("a1", at=now)
    clock["t"] = now + timedelta(seconds=20)   # past lease_ttl
    reg.supervisor.sweep()
    assert reg.agent_view("a1").state is RegistryState.DEGRADED
    clock["t"] = now + timedelta(seconds=200)  # past unhealthy_after
    reg.supervisor.sweep()
    assert reg.agent_view("a1").state is RegistryState.UNAVAILABLE


def test_state_quarantined():
    reg = _registry()
    _agent(reg)
    reg.supervisor.heartbeat("a1")
    reg.supervisor.record_invalid_output("a1", "bad")
    reg.supervisor.record_invalid_output("a1", "bad")
    reg.supervisor.record_invalid_output("a1", "bad")  # threshold=3
    assert reg.agent_view("a1").state is RegistryState.QUARANTINED


def test_state_disabled():
    reg = _registry()
    _agent(reg)
    reg.supervisor.heartbeat("a1")
    view = reg.set_disabled("a1")
    assert view.state is RegistryState.DISABLED
    reg.set_disabled("a1", False)
    assert reg.agent_view("a1").state is RegistryState.AVAILABLE


def test_state_disabled_by_cancel_request():
    reg = _registry()
    _agent(reg)
    reg.supervisor.heartbeat("a1")
    reg.supervisor.request_cancel("a1", reason="shutdown")
    assert reg.agent_view("a1").state is RegistryState.DISABLED


def test_state_unavailable_via_availability_callback():
    reg = AgentRegistry(
        profile_sources=[iter_default_profiles],
        availability=lambda r: r.agent_id != "a1")
    _agent(reg)
    _agent(reg, "a2")
    assert reg.agent_view("a1").state is RegistryState.UNAVAILABLE
    assert reg.agent_view("a2").state is RegistryState.REGISTERED


def test_state_unavailable_when_profile_dropped():
    profiles = [iter_default_profiles]
    reg = AgentRegistry(profile_sources=profiles)
    _agent(reg)
    # refresh with an empty source set -> pinned profile no longer resolves
    reg.catalog._sources.clear()          # noqa: SLF001 - test seam
    reg.catalog.refresh()
    assert reg.agent_view("a1").state is RegistryState.UNAVAILABLE


def test_list_agents_sorted_with_counts():
    reg = _registry()
    _agent(reg, "b-agent")
    _agent(reg, "a-agent")
    views = reg.list_agents()
    assert [v.agent_id for v in views] == ["a-agent", "b-agent"]


def test_get_unknown_agent_raises():
    reg = _registry()
    with pytest.raises(UnknownAgentError):
        reg.agent_view("nope")


# ------------------------------------------------------------------ HTTP API

def test_flag_off_returns_404(tmp_path):
    with _client(tmp_path, enabled=False) as c:
        u = register(c, "regoff")
        assert u.req("GET", "/api/v5/agent-catalog").status_code == 404
        assert u.req("GET", "/api/v5/agent-catalog/x").status_code == 404


def test_requires_auth(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        assert c.get("/api/v5/agent-catalog").status_code == 401


def test_api_key_scope_enforced(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        admin = register(c, "regkey")  # first account is the bootstrap admin

        for name, scopes in (
            ("chat-only", ["chat"]),
            ("read-only", ["knowledge:read"]),
        ):
            key = admin.req(
                "POST", "/api/account/api-keys",
                json={"name": name, "scopes": scopes},
            ).json()["key"]
            c.cookies.clear()
            auth = {"Authorization": f"Bearer {key}"}
            assert c.get("/api/v5/agent-catalog", headers=auth).status_code == 403
            assert c.get(
                "/api/v5/agent-catalog/worker-1", headers=auth,
            ).status_code == 403

        admin_key = admin.req(
            "POST", "/api/account/api-keys",
            json={"name": "admin-inventory", "scopes": ["admin"]},
        ).json()["key"]
        c.cookies.clear()
        admin_auth = {"Authorization": f"Bearer {admin_key}"}
        assert c.get("/api/v5/agent-catalog", headers=admin_auth).status_code == 200
        assert c.get(
            "/api/v5/agent-catalog/worker-1", headers=admin_auth,
        ).status_code == 404

        member = register(c, "regkey-member")
        member_key = member.req(
            "POST", "/api/account/api-keys",
            json={"name": "read-only-member", "scopes": ["knowledge:read"]},
        ).json()["key"]
        c.cookies.clear()
        member_auth = {"Authorization": f"Bearer {member_key}"}
        assert c.get("/api/v5/agent-catalog", headers=member_auth).status_code == 403
        assert c.get(
            "/api/v5/agent-catalog/worker-1", headers=member_auth,
        ).status_code == 403

        # The account API also refuses to mint an admin-scoped key for a
        # non-admin, preventing privilege escalation before key use.
        elevation = member.req(
            "POST", "/api/account/api-keys",
            json={"name": "cannot-escalate", "scopes": ["admin"]},
        )
        assert elevation.status_code == 403


def test_list_and_detail_endpoints(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        u = register(c, "reguser")
        # seed one agent through the app.state registry
        c.get("/api/v5/agent-catalog")  # force lazy build
        registry = c.app.state.v5_agent_registry
        registry.register_agent("worker-1", agent_type="researcher")
        registry.supervisor.heartbeat("worker-1")

        r = u.req("GET", "/api/v5/agent-catalog")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["total"] == 1
        agent = body["agents"][0]
        assert agent["agent_id"] == "worker-1"
        assert agent["profile_key"] == "researcher@1.0.0"
        assert agent["state"] == "available"
        assert agent["load"] == 0
        assert body["counts"] == {"available": 1}

        r = u.req("GET", "/api/v5/agent-catalog/worker-1")
        assert r.status_code == 200
        assert r.json()["agent_id"] == "worker-1"
        assert r.json()["supervisor_health"] == "available"

        assert u.req("GET", "/api/v5/agent-catalog/ghost").status_code == 404



# ------------------------------------------------ member agent discovery API


def test_member_discovery_preserves_auth_then_hides_flag_off_surface(tmp_path):
    with _client(tmp_path, enabled=False) as c:
        assert c.get("/api/v5/agents/discovery").status_code == 401
        register(c, "agent-discovery-off-bootstrap-admin")
        user = register(c, "agent-discovery-off")
        response = user.req("GET", "/api/v5/agents/discovery")
        assert response.status_code == 404, response.text
        # Both operational and registry inventories stay absent while
        # their feature flag is off, before any role check is evaluated.
        assert user.req("GET", "/api/v5/agents").status_code == 404
        assert user.req("GET", "/api/v5/agent-catalog").status_code == 404
        assert user.req("GET", "/api/v5/agent-catalog/worker-1").status_code == 404


def test_member_discovery_returns_only_safe_catalog_fields(tmp_path, monkeypatch):
    with _client(tmp_path, enabled=True) as c:
        # The first registered account is the bootstrap administrator; use a
        # second account to prove ordinary-member access stays read-only.
        register(c, "agent-discovery-bootstrap-admin")
        user = register(c, "agent-discovery-on")
        runtime = SimpleNamespace(
            catalog=SimpleNamespace(
                list_agents=lambda: [
                    SimpleNamespace(
                        agent_id="worker-1",
                        profile_key="researcher@1.0.0",
                        metadata={"internal_secret": "must-not-leak"},
                    )
                ],
                list_profiles=lambda: [
                    SimpleNamespace(
                        profile_key="researcher@1.0.0",
                        agent_type="researcher",
                        capabilities={"knowledge.search", "source.get"},
                        tool_ids={"context.retrieve"},
                    )
                ],
            ),
            supervisor=SimpleNamespace(
                health=lambda _agent_id: SimpleNamespace(value="available"),
            ),
        )
        monkeypatch.setattr(
            v5_agents.composition,
            "get_agent_runtime",
            lambda _state: runtime,
        )

        # A verified ordinary member may discover safe profile data but
        # cannot read the operational inventory endpoint.
        assert user.req("GET", "/api/v5/agents").status_code == 403
        assert user.req("GET", "/api/v5/agent-catalog").status_code == 403
        assert user.req("GET", "/api/v5/agent-catalog/worker-1").status_code == 403
        response = user.req("GET", "/api/v5/agents/discovery")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload == {
            "agents": [{
                "agent_id": "worker-1",
                "profile_key": "researcher@1.0.0",
                "health": "available",
            }],
            "profiles": [{
                "profile_key": "researcher@1.0.0",
                "agent_type": "researcher",
                "capabilities": ["knowledge.search", "source.get"],
                "tool_ids": ["context.retrieve"],
            }],
        }
        assert "internal_secret" not in response.text


def test_member_discovery_requires_knowledge_read_scope_for_api_keys(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        register(c, "agent-discovery-key-bootstrap-admin")
        member = register(c, "agent-discovery-key-member")

        chat_key = member.req(
            "POST", "/api/account/api-keys",
            json={"name": "chat-only", "scopes": ["chat"]},
        ).json()["key"]
        c.cookies.clear()
        response = c.get(
            "/api/v5/agents/discovery",
            headers={"Authorization": f"Bearer {chat_key}"},
        )
        assert response.status_code == 403

        read_key = member.req(
            "POST", "/api/account/api-keys",
            json={"name": "agent-discovery-read", "scopes": ["knowledge:read"]},
        ).json()["key"]
        c.cookies.clear()
        response = c.get(
            "/api/v5/agents/discovery",
            headers={"Authorization": f"Bearer {read_key}"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["agents"] == []
        assert response.json()["profiles"]


def test_member_discovery_reports_503_only_when_enabled_runtime_is_unavailable(
    tmp_path, monkeypatch,
):
    with _client(tmp_path, enabled=True) as c:
        user = register(c, "agent-discovery-unavailable")
        monkeypatch.setattr(
            v5_agents.composition,
            "get_agent_runtime",
            lambda _state: None,
        )
        response = user.req("GET", "/api/v5/agents/discovery")
        assert response.status_code == 503
        assert response.json()["detail"] == "Agent runtime unavailable."



def test_registry_rehydrates_across_app_restarts_and_closes_store(tmp_path):
    """The HTTP catalog must restore durable registrations without manual reseeding."""
    s = _settings(tmp_path, True)
    with TestClient(create_app(s, frontend_dist=tmp_path / "nodist")) as c1:
        register(c1, "regpersist")
        c1.get("/api/v5/agent-catalog")
        c1.app.state.v5_agent_registry.register_agent(
            "durable-1", agent_type="validator")
        c1.app.state.v5_agent_registry.supervisor.heartbeat("durable-1")

    s2 = _settings(tmp_path, True)
    store2 = None
    with TestClient(create_app(s2, frontend_dist=tmp_path / "nodist")) as c2:
        user = register(c2, "regpersist2")
        body = user.req("GET", "/api/v5/agent-catalog").json()
        store2 = c2.app.state.v5_agent_registry_store
        states = {a["agent_id"]: a["state"] for a in body["agents"]}
        assert states["durable-1"] == "available"
        assert body["total"] == 1

    assert store2 is not None
    with pytest.raises(RuntimeError, match="closed"):
        store2.get("durable-1")
