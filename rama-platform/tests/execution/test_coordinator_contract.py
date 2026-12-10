"""Coordinator plan-only contract + Protocol port conformance."""
from __future__ import annotations

import pytest

from rama_server.v5.execution import (
    DispatchPlan,
    ExecutionCoordinator,
    ExecutionLimits,
    GraphValidationError,
    JobRuntimePort,
    MissionContext,
    ResearchMissionPort,
    RetryPolicy,
    TaskNode,
    TaskSubmission,
)


def _context(**overrides):
    kwargs = dict(mission_id="m1", run_id="r1", scope="tenant:a",
                  actor="user:u1", trace_id="trace-1")
    kwargs.update(overrides)
    return MissionContext(**kwargs)


def _graph_nodes():
    return [
        TaskNode(id="ingest", kind="ingest"),
        TaskNode(id="extract", kind="extract", dependencies=("ingest",)),
        TaskNode(id="synthesize", kind="synthesize",
                 dependencies=("ingest", "extract")),
    ]


class FakeRuntime:
    """Records every call — the coordinator must never make any."""

    def __init__(self):
        self.calls: list[tuple] = []

    def submit(self, submission: TaskSubmission) -> str:
        self.calls.append(("submit", submission.node.id))
        return "job-1"

    def status(self, job_id: str) -> dict:
        self.calls.append(("status", job_id))
        return {}

    def cancel(self, job_id: str) -> bool:
        self.calls.append(("cancel", job_id))
        return True


class FakeMissions:
    def __init__(self):
        self.calls: list[tuple] = []

    def create_mission(self, context, plan):
        self.calls.append(("create_mission",))
        return context.mission_id

    def attach_plan(self, mission_id, plan):
        self.calls.append(("attach_plan", mission_id))


def test_ports_are_runtime_checkable_protocols():
    assert isinstance(FakeRuntime(), JobRuntimePort)
    assert isinstance(FakeMissions(), ResearchMissionPort)


def test_plan_is_plan_only_no_runtime_calls():
    runtime, missions = FakeRuntime(), FakeMissions()
    coord = ExecutionCoordinator(runtime=runtime, missions=missions)
    graph, plan = coord.plan(_graph_nodes(), _context())

    assert runtime.calls == []
    assert missions.calls == []
    assert isinstance(plan, DispatchPlan)
    assert graph.levels == {"ingest": 0, "extract": 1, "synthesize": 2}
    # deterministic order: level asc then insertion order
    assert [e.task_id for e in plan.entries] == ["ingest", "extract", "synthesize"]
    assert [e.level for e in plan.entries] == [0, 1, 2]


def test_plan_fingerprints_are_scope_bound_and_stable():
    _, plan_a = ExecutionCoordinator().plan(_graph_nodes(), _context())
    _, plan_b = ExecutionCoordinator().plan(_graph_nodes(), _context())
    _, plan_c = ExecutionCoordinator().plan(
        _graph_nodes(), _context(scope="tenant:b"))

    fps_a = [e.fingerprint for e in plan_a.entries]
    fps_b = [e.fingerprint for e in plan_b.entries]
    fps_c = [e.fingerprint for e in plan_c.entries]
    assert fps_a == fps_b                     # stable for same context
    assert fps_a != fps_c                     # different scope -> different fp
    assert all(fp.startswith("sha256:") for fp in fps_a)


def test_dispatch_plan_ready_tracks_completion():
    _, plan = ExecutionCoordinator().plan(_graph_nodes(), _context())
    assert plan.ready(()) == ("ingest",)
    assert plan.ready(("ingest",)) == ("extract",)
    assert plan.ready(("ingest", "extract")) == ("synthesize",)
    assert plan.ready(("ingest", "extract", "synthesize")) == ()


def test_submission_for_materializes_context():
    coord = ExecutionCoordinator()
    ctx = _context(retry_policy=RetryPolicy(max_attempts=5),
                   limits=ExecutionLimits(max_attempts_per_task=2))
    graph, plan = coord.plan(_graph_nodes(), ctx)
    sub = plan.submission_for(ctx, graph, "extract")
    assert isinstance(sub, TaskSubmission)
    assert sub.mission_id == "m1" and sub.run_id == "r1"
    assert sub.scope == "tenant:a" and sub.node.id == "extract"
    assert sub.idempotent is True
    assert sub.max_attempts == 2  # limits cap beats policy's 5
    assert sub.fingerprint.startswith("sha256:")
    assert sub.to_dict()["task_id"] == "extract"


def test_non_idempotent_node_flagged():
    nodes = [TaskNode(id="pay", idempotent=False)]
    graph, plan = ExecutionCoordinator().plan(nodes, _context())
    entry = plan.entries[0]
    assert entry.idempotent is False


def test_plan_propagates_graph_validation_errors():
    bad = [TaskNode(id="a", dependencies=("b",)),
           TaskNode(id="b", dependencies=("a",))]
    with pytest.raises(GraphValidationError):
        ExecutionCoordinator().plan(bad, _context())


def test_plan_enforces_max_tasks_limit():
    ctx = _context(limits=ExecutionLimits(max_tasks=2))
    with pytest.raises(ValueError, match="max_tasks"):
        ExecutionCoordinator().plan(_graph_nodes(), ctx)


def test_mission_context_requires_ids():
    with pytest.raises(ValueError):
        MissionContext(mission_id="", run_id="r1", scope="s")
    with pytest.raises(ValueError):
        MissionContext(mission_id="m", run_id="", scope="s")
    with pytest.raises(ValueError):
        MissionContext(mission_id="m", run_id="r", scope="")
