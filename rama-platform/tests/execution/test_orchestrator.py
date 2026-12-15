"""MissionOrchestrator tests — mission graph -> routed agent runs -> report.

Covers the WP-07/08 adapter contract with fake ports/implementations:

- DAG fan-out: 2 parallel tasks + 1 dependent under ``max_parallel``
- agent resolution via ``select_agent`` over catalog candidates
  (least-loaded-first spread across registered agents)
- ``AgentTaskContext`` construction (mission/task/parent/actor/scope,
  permitted tools intersected with the routed profile)
- ``AgentHandoff`` -> ``validate_handoff`` parent-side gate
- failure propagation: worker failure marks the task failed and blocks
  dependents (no silent loss); no-route fails loudly
- cooperative cancel: pre-run cancel and mid-run (re-entrant) cancel
"""
from __future__ import annotations


from rama_server.v5.agents import (
    AgentHandoff,
    AgentWorkerAdapter,
    ArtifactRef,
    CatalogService,
    DEFAULT_PROFILES,
    EvidenceRef,
    HandoffStatus,
    RESEARCHER,
    VALIDATOR,
)
from rama_server.v5.execution import (
    MissionContext,
    MissionOrchestrator,
    TaskNode,
)

# ------------------------------------------------------------------ fakes

TO_AGENT = "mission-orchestrator"


class FakeGateway:
    """Records tool invocations; always succeeds."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def invoke(self, tool_id, params=None):
        self.calls.append((tool_id, dict(params or {})))
        return {"tool": tool_id, "ok": True}


class FakeResolver:
    """``HandoffRefResolver`` resolving a fixed set of ids."""

    def __init__(self, artifacts=(), evidence=()):
        self._artifacts = set(artifacts)
        self._evidence = set(evidence)

    def resolve_artifact(self, ref: ArtifactRef):
        return object() if ref.artifact_id in self._artifacts else None

    def resolve_evidence(self, ref: EvidenceRef):
        return object() if ref.evidence_id in self._evidence else None


class ScriptedImpl:
    """``AgentImplementation`` returning scripted outcomes per task.

    ``behaviors`` maps ``task_id`` -> ``"ok"`` (default), ``"raise"``
    (RuntimeError), or ``"bad_ref"`` (handoff with an unresolvable
    artifact). Every run calls one permitted tool through the scoped
    gateway, records the narrowed context, and echoes
    ``context.parent_task_id`` into the handoff.
    """

    def __init__(self, agent_id, shared, behaviors=None, on_run=None):
        self.agent_id = agent_id
        self._shared = shared
        self._behaviors = behaviors or {}
        self._on_run = on_run

    def run(self, context, tools):
        tid = context.task_id
        self._shared["calls"].append((self.agent_id, tid))
        self._shared["contexts"][tid] = context
        if self._on_run is not None:
            self._on_run(self.agent_id, context)
        tools.invoke("knowledge.search", {"task": tid})

        behavior = self._behaviors.get(tid, "ok")
        if behavior == "raise":
            raise RuntimeError(f"impl exploded on {tid}")

        artifact_id = (
            "art-unresolvable" if behavior == "bad_ref"
            else f"art-{tid}"
        )
        return AgentHandoff(
            handoff_id=f"h-{tid}",
            from_agent_id=self.agent_id,
            to_agent_id=TO_AGENT,
            task_id=tid,
            status=HandoffStatus.SUCCEEDED,
            summary=f"{self.agent_id} completed {tid}",
            artifacts=(ArtifactRef(artifact_id=artifact_id),),
            evidence=(EvidenceRef(evidence_id=f"ev-{tid}"),),
            parent_task_id=context.parent_task_id,
        )


# ------------------------------------------------------------------ builders


def make_catalog() -> CatalogService:
    catalog = CatalogService(profile_sources=[DEFAULT_PROFILES])
    catalog.register_agent("researcher-a", RESEARCHER.profile_key)
    catalog.register_agent("researcher-b", RESEARCHER.profile_key)
    catalog.register_agent("validator-1", VALIDATOR.profile_key)
    return catalog


def make_worker(catalog, shared, behaviors=None, on_run=None,
                gateway=None):
    def factory(agent_id, profile):
        return ScriptedImpl(agent_id, shared, behaviors, on_run)

    return AgentWorkerAdapter(
        catalog,
        tool_gateway=gateway or FakeGateway(),
        implementations=factory,
    )


def make_shared() -> dict:
    return {"calls": [], "contexts": {}}


def _context(**overrides) -> MissionContext:
    kwargs = dict(
        mission_id="mission-1",
        run_id="run-1",
        scope="tenant:t",
        actor="user:u1",
        trace_id="trace-1",
    )
    kwargs.update(overrides)
    return MissionContext(**kwargs)


def _dag_nodes() -> list[TaskNode]:
    """t1,t2 parallel -> t3 dependent on both."""
    return [
        TaskNode(
            id="t1",
            kind="agent.task",
            payload={
                "objective": "research thread A",
                "permitted_tool_ids": ["knowledge.search"],
            },
        ),
        TaskNode(
            id="t2",
            kind="agent.task",
            payload={
                "objective": "research thread B",
                "permitted_tool_ids": ["knowledge.search"],
            },
        ),
        TaskNode(
            id="t3",
            kind="agent.task",
            dependencies=("t1", "t2"),
            payload={
                "objective": "synthesize A+B",
                "permitted_tool_ids": ["knowledge.search"],
            },
        ),
    ]


def _orchestrator(nodes=None, *, ctx=None, catalog=None, shared=None,
                  behaviors=None, on_run=None, gateway=None,
                  resolver=None, max_parallel=2, **kwargs):
    ctx = ctx or _context()
    catalog = catalog or make_catalog()
    shared = shared if shared is not None else make_shared()
    worker = make_worker(catalog, shared, behaviors, on_run, gateway)
    if resolver is None:
        resolver = FakeResolver(
            artifacts={"art-t1", "art-t2", "art-t3"},
            evidence={"ev-t1", "ev-t2", "ev-t3"},
        )
    return MissionOrchestrator.from_nodes(
        nodes if nodes is not None else _dag_nodes(),
        context=ctx,
        catalog=catalog,
        worker=worker,
        resolver=resolver,
        max_parallel=max_parallel,
        parent_agent_id=TO_AGENT,
        **kwargs,
    ), shared, catalog


# -------------------------------------------------------------------- tests


def test_dag_two_parallel_one_dependent_all_succeed():
    """2 parallel roots fan out under max_parallel; dependent runs last."""
    orch, shared, _ = _orchestrator()
    report = orch.run()

    assert report.ok() is True
    assert report.dispatch.succeeded == ("t1", "t2", "t3")
    assert report.dispatch.failed == ()
    assert report.dispatch.blocked == ()
    assert report.dispatch.pending == ()

    # Parent mission sees every child state + agent binding.
    assert [o.task_id for o in report.outcomes] == ["t1", "t2", "t3"]
    assert all(o.state == "succeeded" for o in report.outcomes)
    assert all(o.handoff is not None for o in report.outcomes)
    assert all(
        o.handoff.status is HandoffStatus.SUCCEEDED for o in report.outcomes
    )

    # Least-loaded-first routing spread the parallel wave across the two
    # researcher registrations, then reused the first for the dependent.
    agents = {o.task_id: o.agent_id for o in report.outcomes}
    assert agents == {
        "t1": "researcher-a",
        "t2": "researcher-b",
        "t3": "researcher-a",
    }
    assert all(
        o.profile_key == RESEARCHER.profile_key for o in report.outcomes
    )

    # Execution order: both roots before the dependent.
    assert [tid for _, tid in shared["calls"]] == ["t1", "t2", "t3"]


def test_task_context_carries_mission_parent_actor_scope_and_tools():
    orch, shared, _ = _orchestrator()
    orch.run()

    ctx_t1 = shared["contexts"]["t1"]
    # Mission/task/parent binding.
    assert ctx_t1.task_id == "t1"
    assert ctx_t1.objective == "research thread A"
    assert ctx_t1.parent_task_id == "mission-1"
    assert ctx_t1.agent_profile_key == RESEARCHER.profile_key
    # Actor/scope propagated as explicit parameters (never authority).
    assert ctx_t1.parameters["mission_id"] == "mission-1"
    assert ctx_t1.parameters["run_id"] == "run-1"
    assert ctx_t1.parameters["scope"] == "tenant:t"
    assert ctx_t1.parameters["actor"] == "user:u1"
    assert ctx_t1.trace_id == "trace-1"
    # Permitted tools pre-intersected with the routed profile.
    assert ctx_t1.permitted_tool_ids == frozenset({"knowledge.search"})


def test_scoped_tool_gateway_exercised_per_run():
    gateway = FakeGateway()
    orch, _, _ = _orchestrator(gateway=gateway)
    orch.run()
    assert ("knowledge.search", {"task": "t1"}) in gateway.calls
    assert ("knowledge.search", {"task": "t3"}) in gateway.calls


def test_step_drives_dispatch_and_execution_deterministically():
    orch, shared, _ = _orchestrator()

    assert orch.step() is True   # submits+executes t1,t2
    assert [tid for _, tid in shared["calls"]] == ["t1", "t2"]
    assert set(orch.in_flight) == {"t1", "t2"}

    assert orch.step() is True   # reconciles t1,t2; submits+executes t3
    assert [tid for _, tid in shared["calls"]] == ["t1", "t2", "t3"]

    assert orch.step() is False  # reconciles t3 -> all terminal
    report = orch.report()
    assert report.ok() is True
    assert report.dispatch.succeeded == ("t1", "t2", "t3")


def test_handoff_validation_gate_fails_unresolvable_refs():
    """Parent-side gate: artifact that cannot resolve -> task failed."""
    # Resolver knows t2's refs but NOT t1's artifact.
    resolver = FakeResolver(
        artifacts={"art-t2", "art-t3"},
        evidence={"ev-t1", "ev-t2", "ev-t3"},
    )
    # t1 produces an artifact the resolver cannot resolve.
    orch, _, _ = _orchestrator(
        behaviors={"t1": "bad_ref"}, resolver=resolver,
    )
    report = orch.run()

    assert report.ok() is False
    assert report.dispatch.succeeded == ("t2",)
    failed = dict(report.dispatch.failed)
    assert set(failed) == {"t1"}
    assert "art-unresolvable" in failed["t1"]
    # t3 depended on t1 -> permanently blocked, never executed.
    assert report.dispatch.blocked == ("t3",)

    t1_outcome = report.outcome_for("t1")
    assert t1_outcome.state == "failed"
    assert t1_outcome.failure_class == "handoff_validation"
    assert "handoff validation failed" in (t1_outcome.error or "")
    # The raw handoff is retained for audit but the task did NOT succeed.
    assert t1_outcome.handoff is not None
    assert t1_outcome.handoff.status is HandoffStatus.SUCCEEDED


def test_worker_failure_marks_failed_and_blocks_dependents():
    """An impl exception settles the task failed; dependents block."""
    orch, shared, _ = _orchestrator(behaviors={"t1": "raise"})
    report = orch.run()

    assert report.ok() is False
    assert report.dispatch.succeeded == ("t2",)
    failed = dict(report.dispatch.failed)
    assert set(failed) == {"t1"}
    assert "RuntimeError" in failed["t1"]
    assert "impl exploded" in failed["t1"]
    assert report.dispatch.blocked == ("t3",)

    t1_outcome = report.outcome_for("t1")
    assert t1_outcome.state == "failed"
    assert t1_outcome.failure_class == "RuntimeError"
    assert t1_outcome.agent_id == "researcher-a"
    # t3 never reached an agent — no silent loss, explicit blocked state.
    t3_outcome = report.outcome_for("t3")
    assert t3_outcome.state == "blocked"
    assert t3_outcome.agent_id is None


def test_no_route_fails_task_loudly():
    """Unsatisfiable requirement -> failed at submit, dependents blocked."""
    nodes = [
        TaskNode(
            id="t1",
            kind="agent.task",
            payload={
                "objective": "impossible",
                "agent_requirement": {
                    "required_capabilities": ["nonexistent.capability"],
                },
            },
        ),
        TaskNode(
            id="t2",
            kind="agent.task",
            dependencies=("t1",),
            payload={"objective": "dependent"},
        ),
    ]
    orch, shared, _ = _orchestrator(nodes=nodes)
    report = orch.run()

    assert report.ok() is False
    failed = dict(report.dispatch.failed)
    assert set(failed) == {"t1"}
    assert "no eligible agent" in failed["t1"]
    assert report.dispatch.blocked == ("t2",)
    # No agent ever ran.
    assert shared["calls"] == []
    t1_outcome = report.outcome_for("t1")
    assert t1_outcome.failure_class == "no_route"


def test_agent_id_pin_restricts_candidates():
    """payload['agent_id'] pins routing to one registration."""
    nodes = [
        TaskNode(
            id="t1",
            kind="agent.task",
            payload={
                "objective": "pinned",
                "agent_id": "validator-1",
                "permitted_tool_ids": ["knowledge.search"],
            },
        ),
    ]
    orch, shared, _ = _orchestrator(nodes=nodes)
    report = orch.run()

    assert report.ok() is True
    outcome = report.outcome_for("t1")
    assert outcome.agent_id == "validator-1"
    assert outcome.profile_key == VALIDATOR.profile_key
    # The impl still ran under the pinned agent id.
    assert shared["calls"] == [("validator-1", "t1")]


def test_pin_to_unregistered_agent_fails_loudly():
    nodes = [
        TaskNode(
            id="t1",
            kind="agent.task",
            payload={"objective": "ghost", "agent_id": "ghost-agent"},
        ),
    ]
    orch, shared, _ = _orchestrator(nodes=nodes)
    report = orch.run()
    assert report.ok() is False
    assert "no eligible agent" in dict(report.dispatch.failed)["t1"]
    assert shared["calls"] == []


def test_cancel_before_run_cancels_everything():
    """Pre-run cancel: nothing is submitted or executed."""
    orch, shared, _ = _orchestrator()
    accepted = orch.cancel()
    report = orch.run()

    assert report.dispatch.cancel_requested is True
    assert set(report.dispatch.cancelled) == {"t1", "t2", "t3"}
    assert report.dispatch.succeeded == ()
    assert report.ok() is False
    assert shared["calls"] == []
    # t3 was never submitted -> no port.cancel for it; t1/t2 likewise
    # never submitted, so accepted counts only already-known jobs (0).
    assert accepted == 0


def test_cancel_mid_run_cancels_running_and_queued_siblings():
    """Re-entrant cancel: running job cancelled, queued siblings skipped."""
    state = {"orch": None}

    def on_run(agent_id, context):
        if context.task_id == "t1":
            state["orch"].cancel()

    orch, shared, _ = _orchestrator(on_run=on_run)
    state["orch"] = orch
    report = orch.run()

    assert report.dispatch.cancel_requested is True
    # t1 cancelled mid-run (post-run token check discarded its handoff),
    # t2 cancelled while still queued, t3 cancelled pre-dispatch.
    assert set(report.dispatch.cancelled) == {"t1", "t2", "t3"}
    assert report.dispatch.succeeded == ()
    assert report.ok() is False
    # Only t1 ever reached an implementation.
    assert [tid for _, tid in shared["calls"]] == ["t1"]
    for outcome in report.outcomes:
        assert outcome.state == "cancelled"


def test_report_to_dict_is_serializable_shape():
    orch, _, _ = _orchestrator()
    report = orch.run()
    data = report.to_dict()
    assert data["ok"] is True
    assert data["mission_id"] == "mission-1"
    assert data["dispatch"]["succeeded"] == ["t1", "t2", "t3"]
    assert len(data["outcomes"]) == 3
    assert data["outcomes"][0]["handoff"]["status"] == "succeeded"

def test_mission_orchestrator_persists_and_resumes_successful_tasks(tmp_path):
    from rama_server.v5.execution.checkpoints import InMemoryCheckpointStore

    store = InMemoryCheckpointStore()
    first, first_shared, _ = _orchestrator(checkpoint_store=store)
    first_report = first.run()
    assert first_report.ok()
    assert len(first_shared["calls"]) == 3

    resumed, resumed_shared, _ = _orchestrator(
        checkpoint_store=store, resume_from_checkpoints=True,
    )
    resumed_report = resumed.run()
    assert resumed_report.ok()
    assert resumed_report.dispatch.succeeded == ("t1", "t2", "t3")
    assert resumed_shared["calls"] == []

def test_independent_agent_tasks_execute_concurrently():
    import threading

    barrier = threading.Barrier(2, timeout=5)
    def synchronize(_agent_id, context):
        if context.task_id in {"t1", "t2"}:
            barrier.wait()

    orch, shared, _ = _orchestrator(
        on_run=synchronize, max_parallel=2, concurrent_workers=2,
    )
    report = orch.run(timeout=15)
    assert report.ok()
    assert set(tid for _agent, tid in shared["calls"]) == {"t1", "t2", "t3"}
