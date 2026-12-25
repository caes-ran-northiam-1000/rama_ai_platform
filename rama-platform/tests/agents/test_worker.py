"""AgentWorkerAdapter tests — profile binding, least privilege, cancel."""
from __future__ import annotations

import pytest

from rama_server.v5.agents.catalog import CatalogService
from rama_server.v5.agents.context import build_task_context
from rama_server.v5.agents.default_profiles import (
    DEFAULT_PROFILES,
    RESEARCHER,
)
from rama_server.v5.agents.handoff import (
    AgentHandoff,
    ArtifactRef,
    EvidenceRef,
    HandoffStatus,
    HandoffValidationError,
)
from rama_server.v5.agents.worker import (
    AgentCancelled,
    AgentWorkerAdapter,
    PrivilegeDenied,
    ToolDenied,
    UnknownImplementationError,
    WorkerError,
)


# ------------------------------------------------------------------ fakes


class FakeGateway:
    """Records tool invocations; optionally fails on demand."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def invoke(self, tool_id, params=None):
        self.calls.append((tool_id, dict(params or {})))
        return {"tool": tool_id, "ok": True}


class Flag:
    """Simple cancel token."""

    def __init__(self) -> None:
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def cancelled(self) -> bool:
        return self._cancelled


class EchoImpl:
    """Returns a well-formed succeeded handoff bound to the run."""

    def __init__(self, agent_id: str = "agent-1") -> None:
        self.agent_id = agent_id
        self.seen_context = None
        self.seen_tools = None

    def run(self, context, tools):
        self.seen_context = context
        self.seen_tools = tools
        return AgentHandoff(
            handoff_id="h-1",
            from_agent_id=self.agent_id,
            to_agent_id="parent-1",
            task_id=context.task_id,
            status=HandoffStatus.SUCCEEDED,
            summary="done",
            artifacts=(ArtifactRef(artifact_id="art-1"),),
            evidence=(EvidenceRef(evidence_id="ev-1"),),
            parent_task_id=context.parent_task_id,
        )


class ToolCallingImpl:
    """Calls tools in a loop; used for privilege/cancel tests."""

    def __init__(self, calls: int = 3) -> None:
        self.calls = calls

    def run(self, context, tools):
        for i in range(self.calls):
            tools.invoke("knowledge.search", {"q": f"q{i}"})
        return AgentHandoff(
            handoff_id="h-tools",
            from_agent_id="agent-1",
            to_agent_id="parent-1",
            task_id=context.task_id,
            status=HandoffStatus.SUCCEEDED,
            summary="tools done",
        )


class CancelMidRunImpl:
    """Cancels the flag then keeps calling tools — must stop at gateway."""

    def __init__(self, flag: Flag) -> None:
        self.flag = flag

    def run(self, context, tools):
        tools.invoke("knowledge.search", {})
        self.flag.cancel()
        # Next call must raise AgentCancelled inside the gateway.
        tools.invoke("knowledge.search", {})
        raise AssertionError("unreachable — gateway should have raised")


# ------------------------------------------------------------------ helpers


def make_catalog() -> CatalogService:
    catalog = CatalogService(profile_sources=[DEFAULT_PROFILES])
    catalog.register_agent("agent-1", RESEARCHER.profile_key)
    return catalog


def ctx(**kw) -> object:
    base = dict(task_id="task-1", objective="research X")
    base.update(kw)
    return build_task_context(**base)


# -------------------------------------------------------------------- tests


def test_run_returns_validated_handoff_and_binds_profile():
    catalog = make_catalog()
    impl = EchoImpl()
    adapter = AgentWorkerAdapter(
        catalog, tool_gateway=FakeGateway(), implementations={"agent-1": impl}
    )
    handoff = adapter.run("agent-1", ctx(permitted_tool_ids=["knowledge.search"]))
    assert handoff.status is HandoffStatus.SUCCEEDED
    assert handoff.task_id == "task-1"
    # The impl saw the NARROWED context with the pinned profile key.
    assert impl.seen_context.agent_profile_key == RESEARCHER.profile_key
    assert impl.seen_context.permitted_tool_ids == frozenset(
        {"knowledge.search"}
    )


def test_impl_resolution_by_agent_type_and_wildcard():
    catalog = make_catalog()
    by_type = EchoImpl()
    adapter = AgentWorkerAdapter(
        catalog,
        tool_gateway=FakeGateway(),
        implementations={"researcher": by_type},
    )
    adapter.run("agent-1", ctx())
    assert by_type.seen_context is not None

    wildcard = EchoImpl()
    adapter2 = AgentWorkerAdapter(
        catalog,
        tool_gateway=FakeGateway(),
        implementations={"*": wildcard},
    )
    adapter2.run("agent-1", ctx())
    assert wildcard.seen_context is not None


def test_can_execute_checks_implementation_support_without_running_agent():
    catalog = make_catalog()

    class Provider:
        def __call__(self, agent_id, profile):
            if profile.agent_type != "researcher":
                raise UnknownImplementationError(
                    f"no implementation for {profile.agent_type}")
            return EchoImpl(agent_id)

    adapter = AgentWorkerAdapter(
        catalog, tool_gateway=FakeGateway(), implementations=Provider())
    researcher = catalog.get_profile(RESEARCHER.profile_key)
    engineer = catalog.get_profile("engineering@1.0.0")

    assert adapter.can_execute("agent-1", researcher) is True
    assert adapter.can_execute("agent-1", engineer) is False


def test_can_execute_rejects_non_runnable_factory_results():
    catalog = make_catalog()
    adapter = AgentWorkerAdapter(
        catalog, tool_gateway=FakeGateway(), implementations={"agent-1": object()})

    assert adapter.can_execute("agent-1", RESEARCHER) is False


def test_unknown_agent_rejected():
    adapter = AgentWorkerAdapter(make_catalog(), tool_gateway=FakeGateway())
    with pytest.raises(WorkerError):
        adapter.run("ghost", ctx())


def test_unknown_implementation_rejected():
    catalog = make_catalog()
    adapter = AgentWorkerAdapter(catalog, tool_gateway=FakeGateway())
    with pytest.raises(UnknownImplementationError):
        adapter.run("agent-1", ctx())


def test_privilege_denied_when_context_exceeds_profile():
    """Context tool ids must already be ⊆ profile.tool_ids; excess denies."""
    catalog = make_catalog()
    adapter = AgentWorkerAdapter(
        catalog,
        tool_gateway=FakeGateway(),
        implementations={"agent-1": EchoImpl()},
    )
    bad_ctx = ctx(permitted_tool_ids=["engineering.patch.apply"])
    with pytest.raises(PrivilegeDenied) as ei:
        adapter.run("agent-1", bad_ctx)
    assert "engineering.patch.apply" in str(ei.value)


def test_tool_outside_permitted_set_denied_at_gateway():
    """Impl cannot call a tool the narrowed context did not permit."""
    catalog = make_catalog()

    class GreedyImpl:
        def run(self, context, tools):
            tools.invoke("engineering.patch.apply", {})
            raise AssertionError("unreachable")

    adapter = AgentWorkerAdapter(
        catalog,
        tool_gateway=FakeGateway(),
        implementations={"agent-1": GreedyImpl()},
    )
    with pytest.raises(ToolDenied):
        adapter.run(
            "agent-1", ctx(permitted_tool_ids=["knowledge.search"])
        )


def test_permitted_tool_calls_reach_gateway():
    catalog = make_catalog()
    gateway = FakeGateway()
    adapter = AgentWorkerAdapter(
        catalog,
        tool_gateway=gateway,
        implementations={"agent-1": ToolCallingImpl(calls=2)},
    )
    adapter.run(
        "agent-1", ctx(permitted_tool_ids=["knowledge.search"])
    )
    assert [c[0] for c in gateway.calls] == [
        "knowledge.search",
        "knowledge.search",
    ]
    assert gateway.calls[0][1] == {"q": "q0"}


def test_cancel_before_start_stops_run():
    catalog = make_catalog()
    flag = Flag()
    flag.cancel()
    impl = EchoImpl()
    adapter = AgentWorkerAdapter(
        catalog, tool_gateway=FakeGateway(), implementations={"agent-1": impl}
    )
    with pytest.raises(AgentCancelled):
        adapter.run("agent-1", ctx(), cancel=flag)
    assert impl.seen_context is None  # impl never ran


def test_cancel_stops_tool_calls_mid_run():
    catalog = make_catalog()
    flag = Flag()
    gateway = FakeGateway()
    adapter = AgentWorkerAdapter(
        catalog,
        tool_gateway=gateway,
        implementations={"agent-1": CancelMidRunImpl(flag)},
    )
    with pytest.raises(AgentCancelled):
        adapter.run(
            "agent-1",
            ctx(permitted_tool_ids=["knowledge.search"]),
            cancel=flag,
        )
    # Only the first (pre-cancel) call reached the gateway.
    assert len(gateway.calls) == 1


def test_cancel_after_impl_discards_output():
    """If cancel fires during impl.run, the produced handoff is dropped."""
    catalog = make_catalog()
    flag = Flag()

    class SneakyImpl:
        def run(self, context, tools):
            flag.cancel()
            return AgentHandoff(
                handoff_id="h-late",
                from_agent_id="agent-1",
                to_agent_id="parent-1",
                task_id=context.task_id,
                status=HandoffStatus.SUCCEEDED,
                summary="produced after cancel",
            )

    adapter = AgentWorkerAdapter(
        catalog,
        tool_gateway=FakeGateway(),
        implementations={"agent-1": SneakyImpl()},
    )
    with pytest.raises(AgentCancelled):
        adapter.run("agent-1", ctx(), cancel=flag)


def test_handoff_binding_mismatch_rejected():
    catalog = make_catalog()

    class WrongTaskImpl:
        def run(self, context, tools):
            return AgentHandoff(
                handoff_id="h-x",
                from_agent_id="agent-1",
                to_agent_id="parent-1",
                task_id="other-task",
                status=HandoffStatus.SUCCEEDED,
                summary="wrong task",
            )

    adapter = AgentWorkerAdapter(
        catalog,
        tool_gateway=FakeGateway(),
        implementations={"agent-1": WrongTaskImpl()},
    )
    with pytest.raises(HandoffValidationError) as ei:
        adapter.run("agent-1", ctx())
    assert any("task_id" in r for r in ei.value.reasons)


def test_handoff_wrong_from_agent_rejected():
    catalog = make_catalog()

    class Impersonator:
        def run(self, context, tools):
            return AgentHandoff(
                handoff_id="h-imp",
                from_agent_id="agent-2",
                to_agent_id="parent-1",
                task_id=context.task_id,
                status=HandoffStatus.SUCCEEDED,
                summary="spoofed",
            )

    adapter = AgentWorkerAdapter(
        catalog,
        tool_gateway=FakeGateway(),
        implementations={"agent-1": Impersonator()},
    )
    with pytest.raises(HandoffValidationError) as ei:
        adapter.run("agent-1", ctx())
    assert any("from_agent_id" in r for r in ei.value.reasons)


def test_non_terminal_handoff_rejected():
    catalog = make_catalog()

    class PendingImpl:
        def run(self, context, tools):
            return AgentHandoff(
                handoff_id="h-p",
                from_agent_id="agent-1",
                to_agent_id="parent-1",
                task_id=context.task_id,
                status=HandoffStatus.PENDING,
                summary="not done",
            )

    adapter = AgentWorkerAdapter(
        catalog,
        tool_gateway=FakeGateway(),
        implementations={"agent-1": PendingImpl()},
    )
    with pytest.raises(HandoffValidationError) as ei:
        adapter.run("agent-1", ctx())
    assert any("terminal" in r for r in ei.value.reasons)


def test_no_gateway_denies_tool_calls():
    catalog = make_catalog()
    adapter = AgentWorkerAdapter(
        catalog, implementations={"agent-1": ToolCallingImpl(calls=1)}
    )
    with pytest.raises(WorkerError):
        adapter.run(
            "agent-1", ctx(permitted_tool_ids=["knowledge.search"])
        )
