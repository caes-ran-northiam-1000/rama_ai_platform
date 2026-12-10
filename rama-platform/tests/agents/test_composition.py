"""MT-4 WP-02/03 tests — V5 agent-runtime composition root.

Covers ``rama_server.v5.agents.composition``:

- flag OFF → ``build_agent_runtime`` returns ``None`` (and the lazy
  accessor caches the unavailable result);
- flag ON → the full stack composes: CatalogService over the default
  profiles, AgentSupervisor over ``v5_agents.sqlite3``, worker adapter,
  handoff ref/approval adapters, durable tool-audit sink;
- supervisor health is bound into catalog availability (quarantined /
  unknown agents are not dispatch candidates);
- registrations persisted in the SQLite store are rehydrated into the
  catalog on restart;
- the /api/v5/agents surface is flag-gated (404 off, 503 when the
  runtime cannot compose, 200 with live health when it can).
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.agents import composition
from rama_server.v5.agents.catalog import UnknownAgentError
from rama_server.v5.agents.composition import (
    AgentRuntime,
    AgentRuntimeError,
    ResourceBackedHandoffResolver,
    SQLiteToolAuditSink,
    V4ApprovalVerifier,
    build_agent_runtime,
    get_agent_runtime,
)
from rama_server.v5.agents.supervisor import (
    AgentHealth,
    AgentSupervisor,
    SQLiteAgentStore,
)
from rama_server.v5.agents.worker import AgentWorkerAdapter
from rama_server.v5.flags import flag_enabled


# ----------------------------------------------------------------- helpers


class _Settings:
    """Minimal settings stand-in: ``data_root`` + ``section("v5")``."""

    def __init__(self, data_root: Path, v5: dict | None = None) -> None:
        self.data_root = Path(data_root)
        self.data_root.mkdir(parents=True, exist_ok=True)
        self._v5 = dict(v5 or {})
        self.raw = {"v5": dict(self._v5)}

    def section(self, name: str) -> dict:
        return dict(self._v5) if name == "v5" else {}


def _state(settings: _Settings) -> SimpleNamespace:
    return SimpleNamespace(settings=settings, index=None)


ON = {"resource_contracts_v1": True, "agent_runtime_v1": True}


# ------------------------------------------------------------ flag gating


def test_flag_off_returns_none(tmp_path):
    settings = _Settings(tmp_path / "data", {})
    assert not flag_enabled(settings, composition.AGENT_RUNTIME_FLAG)
    assert build_agent_runtime(settings, _state(settings)) is None


def test_flag_depends_on_resource_contracts(tmp_path):
    """agent_runtime without resource_contracts stays OFF (dependency)."""
    settings = _Settings(tmp_path / "data",
                         {"agent_runtime_v1": True})
    assert not flag_enabled(settings, composition.AGENT_RUNTIME_FLAG)
    assert build_agent_runtime(settings, _state(settings)) is None


def test_get_agent_runtime_caches_unavailable(tmp_path):
    state = _state(_Settings(tmp_path / "data", {}))
    assert get_agent_runtime(state) is None
    # second call must not rebuild — cached None
    assert state.v5_agent_runtime is None
    assert get_agent_runtime(state) is None


# ------------------------------------------------------------ composition


def test_composition_builds_full_stack(tmp_path):
    settings = _Settings(tmp_path / "data", ON)
    state = _state(settings)
    rt = build_agent_runtime(settings, state)
    try:
        assert isinstance(rt, AgentRuntime)
        assert isinstance(rt.catalog, composition.CatalogService)
        assert isinstance(rt.supervisor, AgentSupervisor)
        assert isinstance(rt.store, SQLiteAgentStore)
        assert rt.store.path == settings.data_root / "v5_agents.sqlite3"
        assert isinstance(rt.worker, AgentWorkerAdapter)
        # default profiles are loaded into the catalog
        keys = {p.profile_key for p in rt.catalog.list_profiles()}
        assert {"researcher@1.0.0", "engineering@1.0.0", "validator@1.0.0"} <= keys
        # handoff adapters are wired (resolver always; verifier needs the
        # V4 approvals DB which composition opens under data_root)
        assert isinstance(rt.handoff_resolver, ResourceBackedHandoffResolver)
        assert isinstance(rt.approval_verifier, V4ApprovalVerifier)
        assert rt.approvals is not None
        # tool gateway flag is off → honestly no gateway
        assert rt.tool_gateway is None
        rt.worker_for_principal(SimpleNamespace(user_id="u1"))
    finally:
        rt.close()


def test_tool_gateway_composes_when_its_flag_is_on(tmp_path):
    settings = _Settings(
        tmp_path / "data",
        {**ON, "tool_gateway_v1": True},
    )
    rt = build_agent_runtime(settings, _state(settings))
    try:
        assert rt.tool_gateway is not None
        assert {s.id for s in rt.tool_gateway.specs()} == {
            "knowledge.search", "source.get", "context.retrieve"}
        assert isinstance(rt.audit_sink, SQLiteToolAuditSink)
        # durable audit file exists under data_root
        assert (settings.data_root / "v5_tool_audit.sqlite3").exists()
        # per-principal binding produces a worker-port gateway
        bound = rt.bind_for_principal(
            SimpleNamespace(user_id="u1", via="session"))
        assert bound is not None
    finally:
        rt.close()


def test_supervisor_health_binds_catalog_availability(tmp_path):
    settings = _Settings(tmp_path / "data", ON)
    rt = build_agent_runtime(settings, _state(settings))
    try:
        rt.supervisor.register("a1", "researcher@1.0.0")
        rt.catalog.register_agent("a1", "researcher@1.0.0")
        reg = rt.catalog.get_registration("a1")
        # REGISTERED is dispatchable
        assert rt.catalog.is_available(reg)
        # unknown agent → not available (fail closed)
        rt.catalog.register_agent("ghost", "researcher@1.0.0")
        # remove the supervisor record so health lookup fails
        rt.store.delete("ghost")
        # supervisor still holds it in memory; emulate unknown via a
        # registration the supervisor never saw
        rt.catalog.register_agent("never-seen", "researcher@1.0.0")
        assert not rt.catalog.is_available(
            rt.catalog.get_registration("never-seen"))
        with pytest.raises(UnknownAgentError):
            rt.catalog.get_registration("does-not-exist")
    finally:
        rt.close()


def test_registrations_rehydrate_across_restart(tmp_path):
    data = tmp_path / "data"
    settings = _Settings(data, ON)

    rt1 = build_agent_runtime(settings, _state(settings))
    rt1.supervisor.register("agent-1", "researcher@1.0.0", owner="ops")
    rt1.supervisor.heartbeat("agent-1")
    rt1.catalog.register_agent("agent-1", "researcher@1.0.0", owner="ops")
    rt1.close()

    rt2 = build_agent_runtime(settings, _state(settings))
    try:
        # supervisor state survived the restart
        assert rt2.supervisor.health("agent-1") is AgentHealth.AVAILABLE
        # catalog registration was rehydrated from the durable record
        reg = rt2.catalog.get_registration("agent-1")
        assert reg.profile_key == "researcher@1.0.0"
        assert rt2.rehydrated_agents >= 1
        # and it is dispatchable through the bound availability check
        assert rt2.catalog.is_available(reg)
    finally:
        rt2.close()


def test_rehydration_skips_unknown_profiles(tmp_path):
    """A persisted agent whose profile no longer exists is skipped, not fatal."""
    data = tmp_path / "data"
    settings = _Settings(data, ON)

    # plant a record for a profile that is not in DEFAULT_PROFILES
    store = SQLiteAgentStore(data / "v5_agents.sqlite3")
    store.put({
        "agent_id": "legacy-agent",
        "profile_key": "removed-type@9.9.9",
        "health": "available",
        "registered_at": "2026-01-01T00:00:00+00:00",
        "last_heartbeat_at": None,
        "tasks": {},
        "invalid_output_count": 0,
        "last_invalid_reason": "",
        "cancel_requested": False,
        "cancel_reason": "",
        "metadata": {},
        "schema_version": "v5.agents.supervisor/1",
    })
    store.close()

    rt = build_agent_runtime(settings, _state(settings))
    try:
        # supervisor still sees the record; catalog honestly has no binding
        assert rt.supervisor.health("legacy-agent") is AgentHealth.AVAILABLE
        with pytest.raises(UnknownAgentError):
            rt.catalog.get_registration("legacy-agent")
    finally:
        rt.close()


def test_mandatory_store_failure_is_loud(tmp_path, monkeypatch):
    """A mandatory-dependency failure raises AgentRuntimeError — callers
    (get_agent_runtime) translate that into 'unavailable'."""
    settings = _Settings(tmp_path / "data", ON)

    def _boom(path):
        raise OSError("disk gone")

    monkeypatch.setattr(composition, "SQLiteAgentStore", _boom)
    with pytest.raises(AgentRuntimeError):
        build_agent_runtime(settings, _state(settings))

    # the lazy accessor must NOT propagate — capability unavailable
    state = _state(settings)
    assert get_agent_runtime(state) is None


def test_close_is_idempotent_and_releases_handles(tmp_path):
    settings = _Settings(tmp_path / "data", ON)
    rt = build_agent_runtime(settings, _state(settings))
    rt.close()
    rt.close()  # no raise
    # store is closed — further writes fail
    with pytest.raises(RuntimeError):
        rt.store.put({"agent_id": "x"})


# ------------------------------------------------------------- audit sink


def test_audit_sink_persists_events(tmp_path):
    from rama_server.v5.tools.gateway import ToolAuditEvent

    sink = SQLiteToolAuditSink(tmp_path / "audit.sqlite3")
    event = ToolAuditEvent(
        ts=1.0, tool_id="knowledge.search", tool_version="1",
        principal_id="u1", decision="allow", trace_id="t1")
    sink.emit(event)
    sink.close()

    conn = sqlite3.connect(tmp_path / "audit.sqlite3")
    try:
        rows = conn.execute(
            "SELECT tool_id, decision, principal_id FROM v5_tool_audit_events"
        ).fetchall()
    finally:
        conn.close()
    assert rows == [("knowledge.search", "allow", "u1")]


# ------------------------------------------------------------- HTTP surface


def _v5_settings(tmp_path: Path, v5: dict) -> object:
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": v5}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _admin(client: TestClient):
    from conftest import register
    return register(client, "agent-admin")


def test_agents_endpoint_flag_off_404(client):
    """Default app (all v5 flags off): authenticated admin → 404."""
    admin = _admin(client)
    assert admin.req("GET", "/api/v5/agents").status_code == 404


def test_agents_endpoint_flag_on_lists_runtime(tmp_path):
    app = create_app(
        _v5_settings(tmp_path, {"resource_contracts_v1": True,
                                "agent_runtime_v1": True}),
        frontend_dist=tmp_path / "nodist")
    with TestClient(app) as c:
        admin = _admin(c)
        r = admin.req("GET", "/api/v5/agents")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["tool_gateway"] is False
        assert set(body["profiles"]) >= {
            "researcher@1.0.0", "engineering@1.0.0", "validator@1.0.0"}
        # lazy init cached the runtime on app.state for shutdown
        rt = c.app.state.v5_agent_runtime
        assert isinstance(rt, AgentRuntime)
        rt.catalog.register_agent("http-agent", "researcher@1.0.0")
        rt.supervisor.register("http-agent", "researcher@1.0.0")
        r2 = admin.req("GET", "/api/v5/agents")
        rows = {a["agent_id"]: a for a in r2.json()["agents"]}
        assert rows["http-agent"]["health"] == "registered"


# ------------------------------------------------- unified runtime (P0.1)


def test_runtime_exposes_shared_handoff_store(tmp_path):
    """The canonical runtime owns the same durable handoff store the
    v5.task handler persists through — one file, one authority."""
    from rama_server.v5.agents.handoff import AgentHandoff, HandoffStatus
    from rama_server.v5.execution.task_handler import SQLiteHandoffStore

    settings = _Settings(tmp_path / "data", ON)
    rt = build_agent_runtime(settings, _state(settings))
    try:
        assert isinstance(rt.handoffs, SQLiteHandoffStore)
        assert rt.handoffs.path == (
            settings.data_root / "v5_agent_handoffs.sqlite3")
        ho = AgentHandoff(
            handoff_id="ho-shared", from_agent_id="a1",
            to_agent_id="orchestrator", task_id="t-1",
            status=HandoffStatus.SUCCEEDED, summary="done")
        rt.handoffs.put(ho)
    finally:
        rt.close()

    # restart: a fresh runtime over the same data_root sees the handoff
    rt2 = build_agent_runtime(settings, _state(settings))
    try:
        rows = rt2.handoffs.list_for_task("t-1")
        assert [h.handoff_id for h in rows] == ["ho-shared"]
    finally:
        rt2.close()


def test_v5_task_resolver_uses_canonical_runtime(tmp_path):
    """jobs_runtime._v5_handlers must resolve the SAME cached
    AgentRuntime the HTTP surface uses — never a competing builder."""
    from rama_server.sydney import jobs_runtime
    from rama_server.v5.execution.task_handler import V5_TASK_JOB_KIND

    settings = _Settings(tmp_path / "data", ON)
    state = _state(settings)
    # HTTP-side lazy build first
    http_rt = get_agent_runtime(state)
    assert isinstance(http_rt, AgentRuntime)

    handlers = jobs_runtime._v5_handlers(state)
    assert V5_TASK_JOB_KIND in handlers

    # The registered handler resolves through get_agent_runtime — prove it
    # by invoking it with an unknown agent: the failure proves the resolver
    # produced the canonical runtime (catalog lookup happens inside).
    payload = {
        "schema": "v5.job_payload/1",
        "mission_id": "m-1", "run_id": "r-1", "scope": "tenant:t",
        "task_id": "t-x", "task_kind": "agent.task",
        "task_payload": {"agent_id": "no-such-agent",
                         "objective": "x"},
    }
    with pytest.raises(Exception):
        handlers[V5_TASK_JOB_KIND](payload, None)

    # still the same cached object — no second runtime was constructed
    assert get_agent_runtime(state) is http_rt
    http_rt.close()


def test_implementations_seam_from_app_state(tmp_path):
    """app_state.v5_agent_implementations reaches the canonical runtime —
    the provider seam for real agent implementations."""
    sentinel = object()
    settings = _Settings(tmp_path / "data", ON)
    state = _state(settings)
    state.v5_agent_implementations = sentinel
    rt = get_agent_runtime(state)
    try:
        assert rt.implementations is sentinel
    finally:
        rt.close()


def test_runtime_review_parent_handoffs(tmp_path):
    """Canonical runtime exposes the parent receiving contract."""
    from rama_server.v5.agents.context import build_task_context
    from rama_server.v5.agents.handoff import AgentHandoff, HandoffStatus

    settings = _Settings(tmp_path / "data", ON)
    rt = build_agent_runtime(settings, _state(settings))
    try:
        rt.catalog.register_agent("child-1", "researcher@1.0.0")
        rt.supervisor.register("child-1", "researcher@1.0.0")
        rt.supervisor.assign("child-1", "task-c", run_id="r-1")
        rt.supervisor.start_run("child-1", "task-c")
        ho = AgentHandoff(
            handoff_id="ho-p", from_agent_id="child-1",
            to_agent_id="mission-orchestrator", task_id="task-c",
            status=HandoffStatus.SUCCEEDED, summary="done",
            parent_task_id="parent-9")
        rt.handoffs.put(ho)
        rt.supervisor.submit_handoff("child-1", "task-c")

        outcomes = rt.review_parent_handoffs(
            "parent-9",
            build_task_context(task_id="parent-9", objective="p"))
        assert outcomes[0]["verdict"] == "accepted"
        assert rt.supervisor.task_state("child-1", "task-c").value \
            == "reviewed"
    finally:
        rt.close()
