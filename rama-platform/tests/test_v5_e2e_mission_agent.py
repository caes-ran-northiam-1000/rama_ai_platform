"""V5 end-to-end: mission graph -> dispatch -> agent worker -> validated handoff.

Library-level (no HTTP, no DB, no threads) proof that the Part-3 execution
spine and the Part-4 agent-runtime contracts work together in-process:

    GraphPlan (research -> validate)
      -> ExecutionCoordinator.plan            (validated DispatchPlan)
      -> DispatchRun over a recording fake JobRuntimePort
      -> AgentWorkerAdapter executing fake AgentImplementations
         (catalog-bound profiles, scoped tools, AgentHandoff output)
      -> DispatchReport all-succeeded
      -> validate_handoff with a fake HandoffRefResolver
         (artifacts/evidence resolvable, parent-side acceptance)

Negative coverage: delegation denied on privilege escalation (both the
delegation contract and the worker's least-privilege narrowing), and a
mid-run cooperative cancel that never dispatches the dependent task.
"""
from __future__ import annotations

import pytest

from rama_server.v5.agents import (
    AgentHandoff,
    AgentWorkerAdapter,
    ArtifactRef,
    CatalogService,
    DEFAULT_PROFILES,
    DelegationAuthority,
    DelegationDenied,
    DelegationRequest,
    EvidenceRef,
    HandoffStatus,
    HandoffValidationError,
    PrivilegeDenied,
    RESEARCHER,
    VALIDATOR,
    build_task_context,
    validate_delegation,
    validate_handoff,
)
from rama_server.v5.execution import (
    DispatchRun,
    ExecutionCoordinator,
    MissionContext,
    TaskNode,
    dispatch_plan,
)

# ------------------------------------------------------------------ fakes

PARENT_TASK = "mission-root"
TO_AGENT = "mission-orchestrator"


class RecordingPort:
    """In-memory ``JobRuntimePort`` recording submissions.

    Jobs start ``queued``; the test driver flips them to terminal states
    via :meth:`succeed`/:meth:`fail` after running the bound agent —
    mirroring what a real worker pool does between dispatcher steps.
    """

    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}
        self.submissions: list = []
        self.cancels: list[str] = []
        self._n = 0

    def submit(self, submission) -> str:
        self._n += 1
        job_id = f"job-{self._n}"
        self.jobs[job_id] = {
            "state": "queued",
            "task_id": submission.node.id,
            "attempts": 0,
            "error": None,
        }
        self.submissions.append(submission)
        return job_id

    def status(self, job_id: str) -> dict:
        if job_id not in self.jobs:
            raise KeyError(job_id)
        return dict(self.jobs[job_id])

    def cancel(self, job_id: str) -> bool:
        self.cancels.append(job_id)
        job = self.jobs.get(job_id)
        if job is None or job["state"] in {"succeeded", "failed", "cancelled"}:
            return False
        job["state"] = "cancelled"
        return True

    # -- test drivers ----------------------------------------------------

    def _job_for(self, task_id: str) -> dict:
        for job in self.jobs.values():
            if job["task_id"] == task_id:
                return job
        raise AssertionError(f"no job for {task_id}")

    def succeed(self, task_id: str) -> None:
        job = self._job_for(task_id)
        job["state"] = "succeeded"
        job["attempts"] += 1

    def submitted_ids(self) -> list[str]:
        return [s.node.id for s in self.submissions]


class FakeGateway:
    """Records tool invocations; always succeeds."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def invoke(self, tool_id, params=None):
        self.calls.append((tool_id, dict(params or {})))
        return {"tool": tool_id, "ok": True}


class BoundImpl:
    """Fake ``AgentImplementation`` bound to one agent id.

    Calls one permitted tool through the scoped gateway (proving the
    gateway path end-to-end), then returns a ``succeeded`` ``AgentHandoff``
    carrying resolvable artifact/evidence refs bound to the run.
    """

    def __init__(self, agent_id: str, tool_id: str, artifact_id: str) -> None:
        self.agent_id = agent_id
        self.tool_id = tool_id
        self.artifact_id = artifact_id
        self.seen_context = None

    def run(self, context, tools):
        self.seen_context = context
        tools.invoke(self.tool_id, {"task": context.task_id})
        return AgentHandoff(
            handoff_id=f"handoff-{context.task_id}",
            from_agent_id=self.agent_id,
            to_agent_id=TO_AGENT,
            task_id=context.task_id,
            status=HandoffStatus.SUCCEEDED,
            summary=f"{self.agent_id} completed {context.task_id}",
            artifacts=(ArtifactRef(artifact_id=self.artifact_id),),
            evidence=(EvidenceRef(evidence_id=f"ev-{context.task_id}"),),
            parent_task_id=context.parent_task_id,
        )


class FakeResolver:
    """``HandoffRefResolver`` resolving a fixed set of ids."""

    def __init__(self, artifacts=(), evidence=()):
        self._artifacts = set(artifacts)
        self._evidence = set(evidence)

    def resolve_artifact(self, ref: ArtifactRef):
        return object() if ref.artifact_id in self._artifacts else None

    def resolve_evidence(self, ref: EvidenceRef):
        return object() if ref.evidence_id in self._evidence else None


# ------------------------------------------------------------------ builders


def _catalog() -> CatalogService:
    catalog = CatalogService(profile_sources=[DEFAULT_PROFILES])
    catalog.register_agent("researcher-1", RESEARCHER.profile_key)
    catalog.register_agent("validator-1", VALIDATOR.profile_key)
    return catalog


def _adapter(gateway: FakeGateway) -> AgentWorkerAdapter:
    return AgentWorkerAdapter(
        _catalog(),
        tool_gateway=gateway,
        implementations={
            "researcher-1": BoundImpl(
                "researcher-1", "source.get", "art-research"
            ),
            "validator-1": BoundImpl(
                "validator-1", "knowledge.search", "art-validate"
            ),
        },
    )


def _mission_nodes() -> list[TaskNode]:
    """research -> validate: validate is gated on research's success."""
    return [
        TaskNode(
            id="research",
            kind="agent.task",
            payload={
                "agent_id": "researcher-1",
                "objective": "gather evidence on the mission topic",
            },
        ),
        TaskNode(
            id="validate",
            kind="agent.task",
            dependencies=("research",),
            payload={
                "agent_id": "validator-1",
                "objective": "cross-check research findings",
            },
        ),
    ]


def _context(**overrides) -> MissionContext:
    kwargs = dict(
        mission_id="mission-1",
        run_id="run-1",
        scope="tenant:e2e",
        actor="user:e2e",
        trace_id="trace-e2e",
    )
    kwargs.update(overrides)
    return MissionContext(**kwargs)


def _task_context_for(submission, agent_id: str):
    """Build the least-privilege AgentTaskContext a dispatcher would pass."""
    node = submission.node
    tools = {
        "researcher-1": ["source.get", "context.retrieve"],
        "validator-1": ["knowledge.search"],
    }[agent_id]
    return build_task_context(
        task_id=node.id,
        objective=node.payload["objective"],
        parent_task_id=PARENT_TASK,
        permitted_tool_ids=tools,
        trace_id="trace-e2e",
    )


def _drive(run: DispatchRun, port: RecordingPort,
           adapter: AgentWorkerAdapter) -> dict[str, AgentHandoff]:
    """Step the dispatcher; execute each submitted task through the worker.

    Mirrors the real loop: the runtime claims a job, the agent runs, the
    job reaches ``succeeded``, and the next dispatcher step observes it.
    Returns ``task_id -> AgentHandoff``.
    """
    handoffs: dict[str, AgentHandoff] = {}
    executed = 0
    while run.step():
        while executed < len(port.submissions):
            submission = port.submissions[executed]
            executed += 1
            agent_id = submission.node.payload["agent_id"]
            ctx = _task_context_for(submission, agent_id)
            handoffs[submission.node.id] = adapter.run(agent_id, ctx)
            port.succeed(submission.node.id)
    return handoffs


def _parent_ctx():
    return build_task_context(
        task_id=PARENT_TASK, objective="orchestrate mission-1"
    )


# ------------------------------------------------------------------ tests


def test_mission_to_validated_handoffs_end_to_end():
    """Full spine: plan -> dispatch -> agent runs -> report -> handoffs."""
    ctx = _context()
    graph, plan = ExecutionCoordinator().plan(_mission_nodes(), ctx)

    # Plan is deterministic and dependency-ordered.
    assert [e.task_id for e in plan.entries] == ["research", "validate"]
    assert plan.entries[1].dependencies == ("research",)

    port = RecordingPort()
    gateway = FakeGateway()
    adapter = _adapter(gateway)
    run = dispatch_plan(graph, plan, ctx, port)

    handoffs = _drive(run, port, adapter)
    report = run.report()

    # DispatchReport: every task succeeded, in plan order.
    assert report.ok() is True
    assert report.succeeded == ("research", "validate")
    assert report.failed == ()
    assert report.cancelled == ()
    assert report.blocked == ()
    assert report.pending == ()
    # Dependency gating held: validate was never submitted before research
    # reached a terminal state — submissions are strictly ordered.
    assert port.submitted_ids() == ["research", "validate"]

    # Each task ran under its catalog-bound profile with a narrowed context.
    research_handoff = handoffs["research"]
    validate_handoff_ = handoffs["validate"]
    assert research_handoff.status is HandoffStatus.SUCCEEDED
    assert validate_handoff_.status is HandoffStatus.SUCCEEDED
    assert research_handoff.task_id == "research"
    assert validate_handoff_.task_id == "validate"
    assert research_handoff.parent_task_id == PARENT_TASK

    # Scoped tool gateway was actually exercised per run.
    assert ("source.get", {"task": "research"}) in gateway.calls
    assert ("knowledge.search", {"task": "validate"}) in gateway.calls

    # Parent-side acceptance: every handoff validates against the fake
    # resolver covering exactly the produced artifact/evidence ids.
    resolver = FakeResolver(
        artifacts={"art-research", "art-validate"},
        evidence={"ev-research", "ev-validate"},
    )
    for handoff in handoffs.values():
        assert validate_handoff(_parent_ctx(), handoff, resolver=resolver) is handoff


def test_handoff_with_unresolvable_artifact_is_rejected():
    """Parent-side gate fails closed when a produced ref cannot resolve."""
    ctx = _context()
    graph, plan = ExecutionCoordinator().plan(_mission_nodes(), ctx)
    port = RecordingPort()
    run = dispatch_plan(graph, plan, ctx, port)
    handoffs = _drive(run, port, _adapter(FakeGateway()))

    # Resolver knows evidence but NOT the artifacts -> rejection.
    resolver = FakeResolver(evidence={"ev-research", "ev-validate"})
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(_parent_ctx(), handoffs["research"], resolver=resolver)
    assert any("art-research" in r for r in ei.value.reasons)


def test_delegation_denied_for_privilege_escalation():
    """A child asking for authority outside the parent is denied loudly."""
    parent = DelegationAuthority(
        agent_id="researcher-1",
        agent_type="researcher",
        capabilities=frozenset({"source.get", "context.retrieve"}),
        tool_ids=frozenset({"source.get"}),
        max_delegation_depth=1,
        max_child_agents=1,
        budget=None,
    )
    request = DelegationRequest(
        child_agent_id="child-esc",
        child_agent_type="engineering",
        capabilities=frozenset({"engineering.patch.apply"}),  # escalation
        tool_ids=frozenset({"source.get", "shell.execute"}),
        max_delegation_depth=0,
        max_child_agents=1,
    )
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(parent, request)
    reasons = " ".join(ei.value.reasons)
    assert "engineering.patch.apply" in reasons
    assert "shell.execute" in reasons


def test_worker_denies_context_exceeding_profile():
    """Even with a valid delegation story, the worker narrows by profile."""
    adapter = _adapter(FakeGateway())
    bad_ctx = build_task_context(
        task_id="research",
        objective="escalate",
        parent_task_id=PARENT_TASK,
        permitted_tool_ids=["engineering.patch.apply"],  # outside profile
    )
    with pytest.raises(PrivilegeDenied) as ei:
        adapter.run("researcher-1", bad_ctx)
    assert "engineering.patch.apply" in str(ei.value)


def test_cancel_mid_run_blocks_dependent_task():
    """Cooperative cancel: in-flight job cancelled, dependent never runs."""
    ctx = _context()
    graph, plan = ExecutionCoordinator().plan(_mission_nodes(), ctx)
    port = RecordingPort()
    run = dispatch_plan(graph, plan, ctx, port)

    assert run.step() is True
    assert port.submitted_ids() == ["research"]

    accepted = run.cancel()
    assert accepted == 1
    assert run.cancel_requested is True

    # The dependent task was cancelled before dispatch — never submitted.
    assert run.step() is False
    assert port.submitted_ids() == ["research"]

    report = run.report()
    assert report.cancel_requested is True
    assert set(report.cancelled) == {"research", "validate"}
    assert report.succeeded == ()
    assert report.blocked == ()
    assert report.ok() is False
