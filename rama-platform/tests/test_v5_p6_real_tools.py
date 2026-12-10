"""Part-6 real-tools tests — gateway executors + worker wiring.

Covers: the three registered read-only tools end-to-end (real
V5IndexService / SourceIntakeService / ContextService behind the gateway),
Principal→ToolCaller mapping (session vs api_key scopes), cross-scope
denial at the service layer, audit events on allow/deny, flag gating of
``build_tool_gateway``, the V4 approval bridge, and a full
``AgentWorkerAdapter`` run whose implementation invokes tools through the
bound gateway.
"""
from __future__ import annotations

import pytest

from rama_server.rag.index import KnowledgeIndex
from rama_server.security import Principal
from rama_server.settings import Settings
from rama_server.v5.agents.catalog import CatalogService
from rama_server.v5.agents.context import build_task_context
from rama_server.v5.agents.handoff import AgentHandoff, HandoffStatus
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.agents.worker import (
    AgentWorkerAdapter,
    ToolDenied,
)
from rama_server.v5.context.service import ContextService
from rama_server.v5.contracts import DataClass
from rama_server.v5.index_service import V5IndexService
from rama_server.v5.intake.service import SourceIntakeService
from rama_server.v5.tools import (
    CapabilityDenied,
    InMemoryAuditSink,
    InMemoryToolGateway,
    ToolCaller,
    ToolExecutionError,
    ToolServiceBundle,
    bind_for_principal,
    build_tool_gateway,
    caller_from_principal,
    v4_approval_check,
)
from rama_server.v5.tools.real_tools import REAL_TOOL_SPECS


# ------------------------------------------------------------------ fixtures

def _settings(tmp_path, **raw) -> Settings:
    return Settings(
        project_root=tmp_path,
        data_root=tmp_path / "data",
        users_root=tmp_path / "users",
        feedback_path=tmp_path / "feedback.jsonl",
        knowledge_paths=[],
        raw=raw,
    )


def _index(tmp_path):
    return KnowledgeIndex(tmp_path / "k.sqlite3")


def _seed_index(tmp_path):
    """Two owner-scoped collections, one ready doc each."""
    idx = _index(tmp_path)
    svc = V5IndexService(idx)
    mine = idx.create_collection("Mine", owner_id="u1")
    theirs = idx.create_collection("Theirs", owner_id="u2")
    for col_id, name, sha in ((mine["collection_id"], "mine.txt", "s1"),
                              (theirs["collection_id"], "theirs.txt", "s2")):
        doc = idx.create_document(col_id, name, "text", sha, 10, "seed")
        idx.add_chunks(doc["document_id"], col_id,
                       [{"text": "quantum zebra knowledge base",
                         "question": "what is it?", "page": 1}],
                       1, None)
    return svc


def _principal(user_id="u1", via="session", scopes=None) -> Principal:
    return Principal(
        user={"user_id": user_id, "is_admin": False},
        via=via,
        scopes=set(scopes or ()),
    )


def _bundle(tmp_path, **kw) -> ToolServiceBundle:
    settings = _settings(tmp_path)
    index = _seed_index(tmp_path / "idx")
    intake = SourceIntakeService(settings)
    context = ContextService(tmp_path / "ctx.sqlite3")
    return ToolServiceBundle(index=index, intake=intake,
                             context=context, **kw)


def _gateway(tmp_path, **kw) -> InMemoryToolGateway:
    sink = kw.pop("audit_sink", None) or InMemoryAuditSink()
    gw = build_tool_gateway(services=_bundle(tmp_path),
                            audit_sink=sink, **kw)
    assert gw is not None
    return gw


# ------------------------------------------------------------- specs/registry

def test_real_specs_are_read_only_internal():
    assert {s.id for s in REAL_TOOL_SPECS} == {
        "knowledge.search", "source.get", "context.retrieve"}
    for spec in REAL_TOOL_SPECS:
        assert spec.side_effect.value == "read"
        assert spec.data_class_ceiling is DataClass.INTERNAL
        assert not spec.requires_approval


def test_build_tool_gateway_flag_gated(tmp_path):
    settings = _settings(tmp_path)  # v5 section empty → flag default OFF
    assert build_tool_gateway(settings=settings) is None
    # depends_on resource_contracts — both must be enabled
    on = _settings(tmp_path, v5={"tool_gateway_v1": True,
                                 "resource_contracts_v1": True})

    # A production gateway must not silently inherit the in-memory audit
    # sink or an allow-all resource authorization policy.
    from rama_server.v5.tools import GatewayConfigurationError

    with pytest.raises(GatewayConfigurationError):
        build_tool_gateway(settings=on)

    class ExternalAuditSink:
        def emit(self, event):
            pass

    gw = build_tool_gateway(
        settings=on,
        audit_sink=ExternalAuditSink(),
        authz_check=lambda spec, caller, params: True,
    )
    assert gw is not None
    assert {s.id for s in gw.specs()} == {
        "knowledge.search", "source.get", "context.retrieve"}


# ------------------------------------------------------------- caller mapping

def test_caller_from_session_principal_gets_read_caps():
    caller = caller_from_principal(_principal("u1"))
    assert caller.principal_id == "u1"
    assert "knowledge:read" in caller.capabilities
    assert caller.data_class is DataClass.INTERNAL
    assert caller.scope["user_id"] == "u1"
    assert caller.scope["via"] == "session"


def test_caller_from_api_key_maps_scopes():
    p = _principal("u9", via="api_key", scopes={"knowledge:read"})
    caller = caller_from_principal(p)
    assert caller.capabilities == frozenset({"knowledge:read"})
    p2 = _principal("u9", via="api_key", scopes={"chat:write"})
    caller2 = caller_from_principal(p2)
    assert "knowledge:read" not in caller2.capabilities


def test_caller_from_principal_rejects_missing_uid():
    with pytest.raises(Exception):
        caller_from_principal({"via": "session"})


# ------------------------------------------------------------------ executors

def test_knowledge_search_end_to_end(tmp_path):
    gw = _gateway(tmp_path)
    bound = bind_for_principal(gw, _principal("u1"))
    out = bound.invoke("knowledge.search", {"query": "quantum zebra"})
    assert out["results"], "expected citation records"
    assert out["results"][0]["document_name"] == "mine.txt"
    assert out["info"]["selected"] == len(out["results"])


def test_knowledge_search_cross_scope_denied(tmp_path):
    """u2 must never see u1's personal collection through the tool."""
    gw = _gateway(tmp_path)
    bound = bind_for_principal(gw, _principal("u2"))
    out = bound.invoke("knowledge.search", {"query": "quantum zebra"})
    assert all(r["document_name"] == "theirs.txt" for r in out["results"])


def test_knowledge_search_requires_query(tmp_path):
    gw = _gateway(tmp_path)
    bound = bind_for_principal(gw, _principal("u1"))
    with pytest.raises(ToolExecutionError):
        bound.invoke("knowledge.search", {})


def test_source_get_end_to_end(tmp_path):
    bundle = _bundle(tmp_path)
    # register an 'api' source (opaque uri — no fetch contract)
    shim = type("P", (), {"user_id": "u1"})()
    rec = bundle.intake.register(kind="api", uri="https://example.test/api",
                                 name="ext api", visibility="private",
                                 principal=shim)
    gw = build_tool_gateway(services=bundle)
    bound = bind_for_principal(gw, _principal("u1"))
    out = bound.invoke("source.get", {"source_id": rec["source_id"]})
    assert out["source"]["source_id"] == rec["source_id"]
    assert out["source"]["owner_id"] == "u1"


def test_source_get_cross_owner_404(tmp_path):
    bundle = _bundle(tmp_path)
    shim = type("P", (), {"user_id": "u1"})()
    rec = bundle.intake.register(kind="api", uri="https://example.test/x",
                                 name="private", visibility="private",
                                 principal=shim)
    gw = build_tool_gateway(services=bundle)
    other = bind_for_principal(gw, _principal("u2"))
    with pytest.raises(Exception):  # IntakeError 404 — never leaks existence
        other.invoke("source.get", {"source_id": rec["source_id"]})


def test_context_retrieve_end_to_end(tmp_path):
    bundle = _bundle(tmp_path)
    actor = {"user_id": "u1", "role": "editor"}
    item = bundle.context.create(
        actor, "user prefers dark mode", kind="explicit_preference",
        scope="user")
    gw = build_tool_gateway(services=bundle)
    bound = bind_for_principal(gw, _principal("u1"))
    out = bound.invoke("context.retrieve", {})
    ids = [i["context_id"] for i in out["items"]]
    assert item["context_id"] in ids


def test_context_retrieve_cross_owner_empty(tmp_path):
    bundle = _bundle(tmp_path)
    bundle.context.create({"user_id": "u1", "role": "editor"},
                          "u1 secret preference", kind="explicit_preference",
                          scope="user")
    gw = build_tool_gateway(services=bundle)
    other = bind_for_principal(gw, _principal("u2"))
    out = other.invoke("context.retrieve", {})
    assert out["items"] == []


# ------------------------------------------------------------- policy + audit

def test_capability_denied_for_unscoped_api_key(tmp_path):
    gw = _gateway(tmp_path)
    caller = ToolCaller(principal_id="u9",
                        capabilities=frozenset({"chat:write"}))
    bound = gw.for_caller(caller)
    with pytest.raises(CapabilityDenied):
        bound.invoke("knowledge.search", {"query": "x"})


def test_data_class_ceiling_still_enforced(tmp_path):
    gw = _gateway(tmp_path)
    caller = ToolCaller(principal_id="u1",
                        capabilities=frozenset({"knowledge:read"}),
                        data_class=DataClass.RESTRICTED)
    bound = gw.for_caller(caller)
    with pytest.raises(Exception):  # DataClassDenied
        bound.invoke("knowledge.search", {"query": "x"})


def test_audit_events_emitted_on_allow_and_deny(tmp_path):
    sink = InMemoryAuditSink()
    gw = _gateway(tmp_path, audit_sink=sink)
    bound = bind_for_principal(gw, _principal("u1"))
    bound.invoke("knowledge.search", {"query": "quantum zebra"})
    assert sink.events[-1].decision == "allow"
    assert sink.events[-1].tool_id == "knowledge.search"
    assert sink.events[-1].principal_id == "u1"
    with pytest.raises(Exception):
        bound.invoke("knowledge.search", {})
    # executor errors happen AFTER the allow audit — the allow stands;
    # a policy deny is what we check next:
    bad = ToolCaller(principal_id="u2", capabilities=frozenset())
    with pytest.raises(CapabilityDenied):
        gw.for_caller(bad).invoke("source.get", {"source_id": "x"})
    assert sink.events[-1].decision == "deny"
    assert sink.events[-1].reason


# ------------------------------------------------------------------ approval

def test_v4_approval_bridge_denies_without_grant(tmp_path):
    """Destructive spec + approval_check → V4 ApprovalService consulted."""
    from rama_server.v5.tools.contracts import SideEffectClass, ToolSpec
    from rama_server.v4.missions.approvals import ApprovalService

    approvals = ApprovalService(tmp_path / "v4.sqlite3")
    check = v4_approval_check(approvals, tenant_id="t1")

    spec = ToolSpec(id="fs.delete", capability="fs.write",
                    side_effect=SideEffectClass.DESTRUCTIVE)
    caller = ToolCaller(principal_id="u1",
                        capabilities=frozenset({"fs.write"}))
    # no approval row → deny reason string
    verdict = check(spec, caller, "tok-1", {"path": "/x"})
    assert verdict is not True and isinstance(verdict, str)


def test_gateway_approval_gate_invokes_v4_check(tmp_path):
    from rama_server.v5.tools.contracts import SideEffectClass, ToolSpec
    from rama_server.v4.missions.approvals import ApprovalService

    approvals = ApprovalService(tmp_path / "v4.sqlite3")
    spec = ToolSpec(id="fs.delete", capability="fs.write",
                    side_effect=SideEffectClass.DESTRUCTIVE)
    seen = []

    def spy(spec_, caller, approval, params):
        seen.append((spec_.id, approval))
        return "no valid approval"

    gw = InMemoryToolGateway(
        [spec],
        capability_check=lambda cap, caller: True,
        approval_check=spy,
        executor=lambda *a: {"ok": True},
    )
    caller = ToolCaller(principal_id="u1",
                        capabilities=frozenset({"fs.write"}))
    with pytest.raises(Exception):
        gw.invoke("fs.delete", {"path": "/x"}, caller=caller,
                  approval="tok")
    assert seen == [("fs.delete", "tok")]
    # approvals service itself is wired through build_tool_gateway:
    bundle = ToolServiceBundle(approvals=approvals)
    gw2 = build_tool_gateway(services=bundle,
                             specs=[ToolSpec(
                                 id="fs.delete", capability="fs.write",
                                 side_effect=SideEffectClass.DESTRUCTIVE)])
    assert gw2 is not None
    caller2 = ToolCaller(principal_id="u1",
                         capabilities=frozenset({"fs.write"}))
    with pytest.raises(Exception):  # ApprovalDenied via V4 check
        gw2.invoke("fs.delete", {"path": "/x"}, caller=caller2,
                   approval="tok")


# ------------------------------------------------------- worker integration

class _SearchImpl:
    """Agent implementation that exercises the real tool through the port."""

    def __init__(self, agent_id="agent-tools"):
        self.agent_id = agent_id
        self.result = None

    def run(self, context, tools):
        self.result = tools.invoke(
            "knowledge.search", {"query": "quantum zebra", "limit": 5})
        return AgentHandoff(
            handoff_id="h-1",
            from_agent_id=self.agent_id,
            to_agent_id="parent-1",
            task_id=context.task_id,
            status=HandoffStatus.SUCCEEDED,
            summary="searched",
        )


_TOOL_PROFILE = AgentProfile(
    agent_type="tool-user",
    version="1.0.0",
    description="test profile bound to the real read tools",
    tool_ids=frozenset({"knowledge.search", "source.get",
                        "context.retrieve"}),
)


def _worker(tmp_path, principal):
    catalog = CatalogService(profile_sources=[(_TOOL_PROFILE,)])
    catalog.register_agent("agent-tools", _TOOL_PROFILE.profile_key)
    gw = _gateway(tmp_path)
    bound = bind_for_principal(gw, principal)
    impl = _SearchImpl()
    adapter = AgentWorkerAdapter(
        catalog, tool_gateway=bound, implementations={"agent-tools": impl})
    return adapter, impl


def test_worker_end_to_end_tool_invoke(tmp_path):
    adapter, impl = _worker(tmp_path, _principal("u1"))
    ctx = build_task_context(
        task_id="t-1", objective="find zebra docs",
        permitted_tool_ids=["knowledge.search"])
    handoff = adapter.run("agent-tools", ctx)
    assert handoff.status is HandoffStatus.SUCCEEDED
    assert impl.result["results"], "real search returned no citations"
    assert impl.result["results"][0]["document_name"] == "mine.txt"


def test_worker_denies_tool_outside_permitted_set(tmp_path):
    class Greedy:
        def run(self, context, tools):
            tools.invoke("source.get", {"source_id": "x"})
            raise AssertionError("unreachable")

    catalog = CatalogService(profile_sources=[(_TOOL_PROFILE,)])
    catalog.register_agent("agent-tools", _TOOL_PROFILE.profile_key)
    bound = bind_for_principal(_gateway(tmp_path), _principal("u1"))
    adapter = AgentWorkerAdapter(
        catalog, tool_gateway=bound, implementations={"agent-tools": Greedy()})
    ctx = build_task_context(
        task_id="t-2", objective="x",
        permitted_tool_ids=["knowledge.search"])  # source.get not permitted
    with pytest.raises(ToolDenied):
        adapter.run("agent-tools", ctx)


def test_worker_denies_tool_outside_profile(tmp_path):
    """Context asking for a tool the profile doesn't declare → PrivilegeDenied."""
    adapter, _ = _worker(tmp_path, _principal("u1"))
    ctx = build_task_context(
        task_id="t-3", objective="x",
        permitted_tool_ids=["fs.delete"])  # not in profile.tool_ids
    from rama_server.v5.agents.worker import PrivilegeDenied
    with pytest.raises(PrivilegeDenied):
        adapter.run("agent-tools", ctx)


def test_worker_audit_carries_principal(tmp_path):
    sink = InMemoryAuditSink()
    settings = _settings(tmp_path)
    bundle = _bundle(tmp_path)
    gw = build_tool_gateway(services=bundle, audit_sink=sink)
    catalog = CatalogService(profile_sources=[(_TOOL_PROFILE,)])
    catalog.register_agent("agent-tools", _TOOL_PROFILE.profile_key)
    bound = bind_for_principal(gw, _principal("u1"), trace_id="tr-1")
    impl = _SearchImpl()
    adapter = AgentWorkerAdapter(
        catalog, tool_gateway=bound, implementations={"agent-tools": impl})
    adapter.run("agent-tools", build_task_context(
        task_id="t-4", objective="x",
        permitted_tool_ids=["knowledge.search"]))
    assert sink.events and sink.events[-1].decision == "allow"
    assert sink.events[-1].principal_id == "u1"
    assert sink.events[-1].trace_id == "tr-1"
