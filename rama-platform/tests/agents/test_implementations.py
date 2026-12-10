"""P0.3/P0.4 — researcher AgentImplementation over AnswerPipeline.

P0.4 adds resource-scoped retrieval: ``context.authorized_resources``
resolve to scoped calls on the worker-provided tool gateway only.
"""
from __future__ import annotations

import asyncio
import threading

from types import SimpleNamespace

import pytest

from rama_server.v5.agents.context import AgentTaskContext
from rama_server.v5.agents.handoff import HandoffStatus
from rama_server.v5.agents.implementations import (
    ResearcherImplementation, pipeline_implementations)
from rama_server.v5.agents.worker import UnknownImplementationError
from rama_server.v5.contracts import ResourceRef, ResourceScope, ResourceType


def _ctx(task_id="t-1", objective="summarize X", resources=(),
         tools=None):
    return AgentTaskContext(
        task_id=task_id, objective=objective,
        authorized_resources=tuple(resources),
        permitted_tool_ids=tools or frozenset())


def _ref(rtype, rid, owner="u-1"):
    return ResourceRef(
        type=rtype, id=rid,
        scope=ResourceScope(owner_id=owner))


class _FakePipeline:
    """Minimal AnswerPipeline stand-in emitting token* + done events."""

    def __init__(self, answer="the answer", error=None, cancelled=False):
        self.answer, self.error, self.cancelled = answer, error, cancelled
        self.requests = []

    async def run(self, req, cancel):
        self.requests.append(req)
        yield {"type": "token", "text": "partial"}
        yield {"type": "done", "answer": self.answer,
               "cancelled": self.cancelled, "error": self.error}


class _RecordingTools:
    """Fake scoped gateway: records invokes, returns canned results.

    Mirrors the PUBLIC ``ScopedToolGateway.cancelled()`` surface."""

    def __init__(self, results=None, cancel=None):
        self.calls = []
        self.results = results or {}
        self._cancel_token = cancel

    def cancelled(self):
        token = self._cancel_token
        fn = getattr(token, "cancelled", None)
        return bool(fn()) if callable(fn) else False

    def invoke(self, tool_id, params=None):
        self.calls.append((tool_id, dict(params or {})))
        return self.results.get(tool_id, {})


class _Flag:
    def __init__(self):
        self.value = False

    def cancelled(self):
        return self.value


def _impl(pipeline):
    return ResearcherImplementation("agent-1", lambda: pipeline)


def test_objective_goes_to_pipeline_and_handoff_is_valid():
    pipe = _FakePipeline(answer="real model output")
    impl = _impl(pipe)
    ctx = _ctx(objective="do the thing")
    ho = impl.run(ctx, tools=None)
    # objective submitted as the request question; nothing else injected
    assert pipe.requests[0].question == "do the thing"
    assert pipe.requests[0].history == []
    assert pipe.requests[0].memories == []
    assert pipe.requests[0].collection_ids == []
    assert pipe.requests[0].use_knowledge is False
    assert pipe.requests[0].attachments_text == ""
    assert ho.task_id == "t-1"
    assert ho.from_agent_id == "agent-1"
    assert ho.status is HandoffStatus.SUCCEEDED
    assert ho.summary == "real model output"
    assert ho.evidence == ()
    assert ho.parent_task_id is None and ho.trace_id is None


def test_no_authorized_resources_means_no_tool_calls():
    pipe = _FakePipeline()
    tools = _RecordingTools()
    impl = _impl(pipe)
    impl.run(_ctx(), tools=tools)
    assert tools.calls == []
    assert pipe.requests[0].attachments_text == ""


def test_source_resource_retrieved_via_scoped_gateway():
    pipe = _FakePipeline()
    tools = _RecordingTools(results={
        "source.get": {"source": {
            "source_id": "src-1", "name": "Spec Doc",
            "kind": "local_doc", "uri": "/docs/spec.pdf",
            "status": "ready", "version": 3}},
    })
    ctx = _ctx(
        resources=[_ref(ResourceType.SOURCE, "src-1")],
        tools=frozenset({"source.get"}))
    ho = _impl(pipe).run(ctx, tools=tools)
    # exactly one scoped call, narrowed to the resource id
    assert tools.calls == [
        ("source.get", {"source_id": "src-1", "include_content": True})]
    # evidence reached the pipeline request with provenance preserved
    att = pipe.requests[0].attachments_text
    assert "rama://source/src-1" in att
    assert "Spec Doc" in att and "/docs/spec.pdf" in att
    # and is mirrored onto the handoff as an evidence ref
    assert [e.evidence_id for e in ho.evidence] == ["rama://source/src-1"]


def test_conversation_resource_maps_to_context_retrieve():
    pipe = _FakePipeline()
    tools = _RecordingTools(results={
        "context.retrieve": {"items": [
            {"context_id": "ci-9", "kind": "fact",
             "scope": "conversation", "conversation_id": "conv-7",
             "content": "user prefers metric units"}],
            "count": 1, "labels": [], "dropped": {}},
    })
    ctx = _ctx(
        resources=[_ref(ResourceType.CONVERSATION, "conv-7")],
        tools=frozenset({"context.retrieve"}))
    _impl(pipe).run(ctx, tools=tools)
    assert tools.calls == [
        ("context.retrieve", {"conversation_id": "conv-7", "limit": 20})]
    att = pipe.requests[0].attachments_text
    assert "rama://conversation/conv-7" in att
    assert "metric units" in att


def test_project_resource_maps_to_context_retrieve():
    pipe = _FakePipeline()
    tools = _RecordingTools(results={
        "context.retrieve": {"items": [], "count": 0,
                             "labels": [], "dropped": {}}})
    ctx = _ctx(
        resources=[_ref(ResourceType.PROJECT, "proj-2")],
        tools=frozenset({"context.retrieve"}))
    _impl(pipe).run(ctx, tools=tools)
    assert tools.calls == [
        ("context.retrieve", {"project_id": "proj-2", "limit": 20})]
    # empty result -> honest skip, no fabricated evidence
    assert pipe.requests[0].attachments_text == ""


def test_unpermitted_tool_is_never_invoked():
    """A resource whose serving tool is outside permitted_tool_ids is
    skipped — the impl does not even attempt the call (the scoped
    gateway would deny it anyway)."""
    pipe = _FakePipeline()
    tools = _RecordingTools()
    ctx = _ctx(
        resources=[_ref(ResourceType.SOURCE, "src-1")],
        tools=frozenset({"knowledge.search"}))  # source.get NOT permitted
    _impl(pipe).run(ctx, tools=tools)
    assert tools.calls == []
    assert pipe.requests[0].attachments_text == ""


def test_unsupported_resource_type_is_honest_skip():
    pipe = _FakePipeline()
    tools = _RecordingTools()
    ctx = _ctx(
        resources=[_ref(ResourceType.MISSION, "m-1"),
                   _ref(ResourceType.DATASET, "d-1")],
        tools=frozenset({"source.get", "context.retrieve"}))
    _impl(pipe).run(ctx, tools=tools)
    assert tools.calls == []
    assert pipe.requests[0].attachments_text == ""


def test_mixed_resources_only_mapped_kinds_retrieve():
    pipe = _FakePipeline()
    tools = _RecordingTools(results={
        "source.get": {"source": {"source_id": "src-1", "name": "N"}},
    })
    ctx = _ctx(
        resources=[_ref(ResourceType.SOURCE, "src-1"),
                   _ref(ResourceType.REPORT, "r-1")],
        tools=frozenset({"source.get"}))
    ho = _impl(pipe).run(ctx, tools=tools)
    assert tools.calls == [("source.get", {"source_id": "src-1", "include_content": True})]
    assert len(ho.evidence) == 1


def test_tool_failure_does_not_fail_run_or_fabricate():
    class _Boom:
        def invoke(self, tool_id, params=None):
            raise RuntimeError("backend down")

    pipe = _FakePipeline(answer="still answers")
    ctx = _ctx(
        resources=[_ref(ResourceType.SOURCE, "src-1")],
        tools=frozenset({"source.get"}))
    ho = _impl(pipe).run(ctx, tools=_Boom())
    assert ho.status is HandoffStatus.SUCCEEDED
    assert pipe.requests[0].attachments_text == ""
    assert ho.evidence == ()


def test_pipeline_runtime_error_not_retried_in_thread():
    """A pipeline RuntimeError must NOT trigger the event-loop thread
    fallback — the pipeline would be driven twice."""

    class _BoomPipeline:
        def __init__(self):
            self.calls = 0

        async def run(self, req, cancel):
            self.calls += 1
            raise RuntimeError("pipeline exploded")
            yield  # pragma: no cover - makes this an async generator

    pipe = _BoomPipeline()
    impl = _impl(pipe)
    with pytest.raises(Exception):
        impl.run(_ctx(), tools=None)
    assert pipe.calls == 1


def test_run_inside_event_loop_bridges_via_thread():
    pipe = _FakePipeline(answer="bridged")
    impl = _impl(pipe)

    async def main():
        return impl.run(_ctx(), tools=None)

    ho = asyncio.run(main())
    assert ho.status is HandoffStatus.SUCCEEDED
    assert ho.summary == "bridged"


def test_cancel_probe_stops_pipeline_drain():
    """A fired cancel token via the PUBLIC gateway ``cancelled()``
    interface sets the pipeline cancel event -> cancelled done -> no
    handoff."""
    flag = _Flag()
    flag.value = True  # already cancelled before the run starts

    class _CancelAwarePipeline:
        def __init__(self):
            self.saw_cancel = threading.Event()

        async def run(self, req, cancel):
            # wait (bounded) for the watcher to propagate the probe
            for _ in range(200):
                if cancel.is_set():
                    self.saw_cancel.set()
                    break
                await asyncio.sleep(0.01)
            yield {"type": "done", "answer": "",
                   "cancelled": cancel.is_set(), "error": None}

    pipe = _CancelAwarePipeline()
    tools = _RecordingTools(cancel=flag)
    impl = _impl(pipe)
    with pytest.raises(Exception):
        impl.run(_ctx(), tools=tools)
    assert pipe.saw_cancel.is_set()


def test_pipeline_error_fails_not_fabricates():
    impl = _impl(_FakePipeline(error="boom"))
    with pytest.raises(Exception):
        impl.run(_ctx(), tools=None)
    impl2 = _impl(_FakePipeline(answer=""))
    with pytest.raises(Exception):
        impl2.run(_ctx(), tools=None)
    impl3 = _impl(_FakePipeline(cancelled=True))
    with pytest.raises(Exception):
        impl3.run(_ctx(), tools=None)


def test_provider_resolves_only_researcher():
    from types import SimpleNamespace
    prov = pipeline_implementations(lambda: _FakePipeline())
    researcher_profile = SimpleNamespace(agent_type="researcher")
    impl = prov("agent-1", researcher_profile)
    assert isinstance(impl, ResearcherImplementation)
    with pytest.raises(UnknownImplementationError):
        prov("agent-2", SimpleNamespace(agent_type="engineering"))


def test_missing_pipeline_fails_honestly():
    impl = ResearcherImplementation("a", lambda: None)
    with pytest.raises(Exception):
        impl.run(_ctx(), tools=None)


# ------------------------------------------- 04.1 exact-scope filtering


def _ctx_items(*items):
    return {"items": list(items), "count": len(items),
            "labels": [], "dropped": {}}


def test_conversation_excludes_user_and_other_conversation_items():
    """Service may return a wider set; only items provably bound to the
    authorized conversation may become evidence."""
    pipe = _FakePipeline()
    tools = _RecordingTools(results={
        "context.retrieve": _ctx_items(
            # exact match — kept
            {"context_id": "ci-1", "kind": "fact",
             "scope": "conversation", "conversation_id": "conv-7",
             "content": "in-conversation fact"},
            # user scope — excluded
            {"context_id": "ci-2", "kind": "fact",
             "scope": "user", "content": "user-scope secret"},
            # other conversation — excluded
            {"context_id": "ci-3", "kind": "fact",
             "scope": "conversation", "conversation_id": "conv-99",
             "content": "other conversation"},
            # session scope — excluded
            {"context_id": "ci-4", "kind": "fact",
             "scope": "session", "session_id": "s-1",
             "content": "session item"},
            # missing scope metadata — excluded (cannot prove match)
            {"context_id": "ci-5", "kind": "fact",
             "content": "unscoped item"},
        )})
    ctx = _ctx(
        resources=[_ref(ResourceType.CONVERSATION, "conv-7")],
        tools=frozenset({"context.retrieve"}))
    _impl(pipe).run(ctx, tools=tools)
    att = pipe.requests[0].attachments_text
    assert "in-conversation fact" in att
    for excluded in ("user-scope secret", "other conversation",
                     "session item", "unscoped item"):
        assert excluded not in att


def test_project_excludes_user_other_project_and_conversation_items():
    pipe = _FakePipeline()
    tools = _RecordingTools(results={
        "context.retrieve": _ctx_items(
            {"context_id": "pi-1", "kind": "decision",
             "scope": "project", "project_id": "proj-2",
             "content": "project decision"},
            {"context_id": "pi-2", "kind": "fact",
             "scope": "user", "content": "user-scope item"},
            {"context_id": "pi-3", "kind": "fact",
             "scope": "project", "project_id": "proj-99",
             "content": "other project"},
            {"context_id": "pi-4", "kind": "fact",
             "scope": "conversation", "conversation_id": "conv-1",
             "content": "conversation item"},
        )})
    ctx = _ctx(
        resources=[_ref(ResourceType.PROJECT, "proj-2")],
        tools=frozenset({"context.retrieve"}))
    _impl(pipe).run(ctx, tools=tools)
    att = pipe.requests[0].attachments_text
    assert "project decision" in att
    for excluded in ("user-scope item", "other project",
                     "conversation item"):
        assert excluded not in att


def test_all_items_filtered_out_is_honest_empty():
    """A service result containing zero in-scope items produces no
    evidence block and no EvidenceRef — never fabricated."""
    pipe = _FakePipeline()
    tools = _RecordingTools(results={
        "context.retrieve": _ctx_items(
            {"context_id": "ci-9", "kind": "fact",
             "scope": "user", "content": "only user scope"})})
    ctx = _ctx(
        resources=[_ref(ResourceType.CONVERSATION, "conv-7")],
        tools=frozenset({"context.retrieve"}))
    ho = _impl(pipe).run(ctx, tools=tools)
    assert pipe.requests[0].attachments_text == ""
    assert ho.evidence == ()


# ------------------------------------------------- P0.6 parent agent


def _fake_runtime(handoffs=None, supervisor=None):
    return SimpleNamespace(
        handoffs=handoffs, supervisor=supervisor,
        handoff_resolver=None, approval_verifier=None)


def test_orchestrator_synthesizes_only_accepted_children():
    from rama_server.v5.agents.implementations import (
        OrchestratorImplementation, ScopedParentInbox)
    from rama_server.v5.agents.handoff import AgentHandoff, HandoffStatus

    accepted = AgentHandoff(
        handoff_id="ho-c1", from_agent_id="child-1",
        to_agent_id="orchestrator", task_id="child-task",
        status=HandoffStatus.SUCCEEDED, summary="child finding A",
        parent_task_id="parent-1")

    class _Store:
        def list_for_parent(self, pid):
            return [accepted] if pid == "parent-1" else []

    class _Sup:
        def task_state(self, a, t):
            from rama_server.v5.agents.supervisor import TaskRunState
            return TaskRunState.REVIEWED  # already reviewed -> still valid

    rt = _fake_runtime(_Store(), _Sup())
    pipe = _FakePipeline(answer="synthesized parent result")
    impl = OrchestratorImplementation(
        "orch-1", lambda: pipe, lambda: rt)
    ctx = AgentTaskContext(task_id="parent-1", objective="combine results")
    ho = impl.run(ctx, tools=None)
    # synthesis input contains the child summary, not fabricated content
    assert "child finding A" in pipe.requests[0].question
    assert ho.status is HandoffStatus.SUCCEEDED
    assert ho.task_id == "parent-1"
    assert ho.from_agent_id == "orch-1"
    # child handoff id preserved as evidence provenance
    assert [e.evidence_id for e in ho.evidence] == ["ho-c1"]


def test_orchestrator_empty_inbox_is_honest():
    from rama_server.v5.agents.implementations import (
        OrchestratorImplementation)

    class _Store:
        def list_for_parent(self, pid):
            return []

    rt = _fake_runtime(_Store(), None)
    pipe = _FakePipeline(answer="no children found")
    impl = OrchestratorImplementation(
        "orch-1", lambda: pipe, lambda: rt)
    ho = impl.run(
        AgentTaskContext(task_id="p-x", objective="o"), tools=None)
    assert "no validated child handoffs" in pipe.requests[0].question
    assert ho.evidence == ()


def test_orchestrator_rejected_children_excluded():
    from rama_server.v5.agents.implementations import (
        OrchestratorImplementation)
    from rama_server.v5.agents.handoff import AgentHandoff, HandoffStatus

    bad = AgentHandoff(
        handoff_id="ho-bad", from_agent_id="child-9",
        to_agent_id="orchestrator", task_id="child-bad",
        status=HandoffStatus.SUCCEEDED, summary="REJECTED SECRET",
        parent_task_id="wrong-parent")  # belongs to another parent

    class _Store:
        def list_for_parent(self, pid):
            return [] if pid == "parent-1" else [bad]

    rt = _fake_runtime(_Store(), None)
    pipe = _FakePipeline(answer="ok")
    impl = OrchestratorImplementation(
        "orch-1", lambda: pipe, lambda: rt)
    impl.run(AgentTaskContext(task_id="parent-1", objective="o"),
             tools=None)
    assert "REJECTED SECRET" not in pipe.requests[0].question


def test_orchestrator_provider_requires_runtime_getter():
    prov = pipeline_implementations(lambda: _FakePipeline())
    from types import SimpleNamespace
    with pytest.raises(UnknownImplementationError):
        prov("o1", SimpleNamespace(agent_type="orchestrator"))
    prov2 = pipeline_implementations(
        lambda: _FakePipeline(), runtime_getter=lambda: None)
    impl = prov2("o1", SimpleNamespace(agent_type="orchestrator"))
    assert impl.agent_id == "o1"


def test_orchestrator_cancel_watcher_stops_pipeline():
    """06.1: worker cancel (via public gateway cancelled()) propagates to
    the orchestrator's pipeline cancel event; no successful handoff."""
    import threading as _t
    from rama_server.v5.agents.implementations import OrchestratorImplementation

    flag = _Flag()
    flag.value = True

    class _Store:
        def list_for_parent(self, pid):
            return []

    class _CancelAwarePipeline:
        def __init__(self):
            self.saw_cancel = _t.Event()

        async def run(self, req, cancel):
            for _ in range(200):
                if cancel.is_set():
                    self.saw_cancel.set()
                    break
                await asyncio.sleep(0.01)
            yield {"type": "done", "answer": "",
                   "cancelled": cancel.is_set(), "error": None}

    pipe = _CancelAwarePipeline()
    rt = _fake_runtime(_Store(), None)
    impl = OrchestratorImplementation(
        "orch-1", lambda: pipe, lambda: rt)
    tools = _RecordingTools(cancel=flag)
    with pytest.raises(Exception):
        impl.run(AgentTaskContext(task_id="p-c", objective="o"),
                 tools=tools)
    assert pipe.saw_cancel.is_set()


# ------------------------------------------------- P0.7 source content


def test_source_extracted_text_becomes_evidence():
    pipe = _FakePipeline()
    tools = _RecordingTools(results={
        "source.get": {
            "source": {"source_id": "src-1", "name": "Spec"},
            "content": {
                "status": "complete", "chars": 5000, "truncated": False,
                "text": "Full document text about quarterly revenue.",
                "snapshot": {"snapshot_version": 3,
                             "content_hash": "abc123",
                             "fetched_at": "2026-01-01T00:00:00Z"}}}})
    ctx = _ctx(resources=[_ref(ResourceType.SOURCE, "src-1")],
               tools=frozenset({"source.get"}))
    ho = _impl(pipe).run(ctx, tools=tools)
    att = pipe.requests[0].attachments_text
    assert "Full document text about quarterly revenue." in att
    assert "content_hash=abc123" in att and "snapshot_version=3" in att
    assert [e.evidence_id for e in ho.evidence] == ["rama://source/src-1"]


def test_source_metadata_only_is_honest_skip():
    """capture_required/failed/metadata-only content -> no evidence."""
    for status in ("capture_required", "unsupported", "failed",
                   "metadata-only"):
        pipe = _FakePipeline()
        tools = _RecordingTools(results={
            "source.get": {
                "source": {"source_id": "src-1", "name": "S"},
                "content": {"status": status, "text": ""}}})
        ctx = _ctx(resources=[_ref(ResourceType.SOURCE, "src-1")],
                   tools=frozenset({"source.get"}))
        ho = _impl(pipe).run(ctx, tools=tools)
        assert pipe.requests[0].attachments_text == "", status
        assert ho.evidence == (), status


def test_source_truncated_reports_cap():
    pipe = _FakePipeline()
    tools = _RecordingTools(results={
        "source.get": {
            "source": {"source_id": "src-1"},
            "content": {"status": "truncated", "chars": 99999,
                        "truncated": True, "text": "partial doc",
                        "snapshot": {}}}})
    ctx = _ctx(resources=[_ref(ResourceType.SOURCE, "src-1")],
               tools=frozenset({"source.get"}))
    _impl(pipe).run(ctx, tools=tools)
    att = pipe.requests[0].attachments_text
    assert "partial doc" in att and "truncated" in att
