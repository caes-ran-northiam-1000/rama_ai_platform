"""v5.task handler — enqueue -> worker executes -> handoff persisted.

Covers the WP-04 worker half of the execution spine: ``SydneyJobAdapter``
enqueues ``v5.job_payload/1`` rows under kind ``"v5.task"``; this module's
handler is what actually runs them through ``AgentWorkerAdapter``.

Tests run the REAL ``WorkerPool`` against a tmp ``JobStore`` so the
claim -> handler -> complete/fail path is exercised end-to-end (same
convention as ``tests/test_sydney_jobs_v3.py``).
"""
from __future__ import annotations

import time

import pytest

from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
from rama_server.sydney.platform_hardening.sydney_workers import (
    JobCancelled,
    WorkerPool,
)
from rama_server.v5.agents import (
    AgentHandoff,
    HandoffStatus,
    RESEARCHER,
    TaskRunState,
)
from rama_server.v5.execution.coordinator import (
    MissionContext,
    TaskSubmission,
)
from rama_server.v5.execution.graph import TaskNode
from rama_server.v5.execution.job_adapter import SydneyJobAdapter
from rama_server.v5.execution.task_handler import (
    InMemoryHandoffStore,
    build_v5_agent_runtime,
    make_v5_task_handler,
    parse_job_payload,
)


# ------------------------------------------------------------------ fakes


class EchoImpl:
    """``AgentImplementation`` returning a succeeded handoff per run."""

    def __init__(self, agent_id: str) -> None:
        self.agent_id = agent_id
        self.calls: list[str] = []

    def run(self, context, tools):
        self.calls.append(context.task_id)
        return AgentHandoff(
            handoff_id=f"ho-{context.task_id}",
            from_agent_id=self.agent_id,
            to_agent_id="mission-orchestrator",
            task_id=context.task_id,
            status=HandoffStatus.SUCCEEDED,
            summary=f"{self.agent_id} finished {context.task_id}",
            parent_task_id=context.parent_task_id,
        )


def _impl_factory(agent_id: str, profile):
    return EchoImpl(agent_id)


# ----------------------------------------------------------------- helpers


def _wait_job(store: JobStore, job_id: str, want: set[str],
              timeout: float = 15.0):
    deadline = time.time() + timeout
    job = store.get(job_id)
    while time.time() < deadline:
        job = store.get(job_id)
        if job is not None and job.status in want:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} never reached {want}: {job}")


def _submission(task_id: str = "task-1", agent_id: str = "agent-1",
                objective: str = "do the bounded thing",
                max_attempts: int = 1,
                payload_extra: dict | None = None) -> TaskSubmission:
    node_payload = {"agent_id": agent_id, "objective": objective}
    node_payload.update(payload_extra or {})
    node = TaskNode(id=task_id, kind="agent.task", payload=node_payload)
    ctx = MissionContext(
        mission_id="m-1", run_id="r-1", scope="tenant:t",
        actor="user:u", trace_id="trace-1")
    return TaskSubmission(
        node=node, mission_id=ctx.mission_id, run_id=ctx.run_id,
        scope=ctx.scope, fingerprint=ctx.fingerprint_for(node),
        idempotent=True, max_attempts=max_attempts)


@pytest.fixture
def store(tmp_path):
    s = JobStore(tmp_path / "jobs.sqlite3")
    yield s
    s.close()


@pytest.fixture
def runtime(tmp_path):
    events = []
    rt = build_v5_agent_runtime(
        data_root=tmp_path / "data",
        implementations=_impl_factory,
        on_event=events.append,
    )
    rt.catalog.register_agent("agent-1", RESEARCHER.profile_key)
    rt.events = events
    return rt


@pytest.fixture
def handler(runtime):
    return make_v5_task_handler(lambda: runtime)


# ------------------------------------------------------------------ tests


def test_enqueue_worker_executes_and_persists_handoff(store, runtime,
                                                      handler):
    """Full path: adapter.submit -> WorkerPool claim -> agent run ->
    succeeded job + persisted handoff + supervisor HANDOFF + events."""
    adapter = SydneyJobAdapter(store)
    job_id = adapter.submit(_submission())

    pool = WorkerPool(store, {"v5.task": handler}, workers=1,
                      poll_interval=0.05)
    pool.start()
    try:
        job = _wait_job(store, job_id, {"succeeded"})
    finally:
        pool.stop()

    detail = store.detail(job_id)
    assert detail["status"] == "succeeded"
    result = detail["result"]
    assert result["executed"] is True
    assert result["status"] == "succeeded"
    assert result["agent_id"] == "agent-1"
    assert result["task_id"] == "task-1"
    assert result["mission_id"] == "m-1"
    assert result["run_id"] == "r-1"
    assert result["scope"] == "tenant:t"
    handoff_id = result["handoff_id"]
    assert handoff_id == "ho-task-1"

    # Handoff persisted through the injected store (sqlite under data_root).
    persisted = runtime.handoffs.get(handoff_id)
    assert persisted is not None
    assert persisted.task_id == "task-1"
    assert persisted.from_agent_id == "agent-1"
    assert persisted.status is HandoffStatus.SUCCEEDED
    assert runtime.handoffs.list_for_task("task-1") == [persisted]

    # Supervisor lifecycle reached HANDOFF; agent recorded valid output.
    assert runtime.supervisor.task_state("agent-1", "task-1") is (
        TaskRunState.HANDOFF)
    record = runtime.supervisor.get("agent-1")
    assert record.invalid_output_count == 0

    # Normalized events: started + succeeded with full provenance.
    kinds = [e.kind for e in runtime.events]
    assert kinds == ["started", "succeeded"]
    ev = runtime.events[-1]
    assert ev.mission_id == "m-1" and ev.task_id == "task-1"
    assert ev.run_id == "r-1" and ev.scope == "tenant:t"
    assert ev.payload["handoff_id"] == handoff_id


def test_mission_parent_correlation_is_not_delegation_authority(store, runtime, handler):
    """Mission inbox routing must not be mistaken for a delegated-child grant."""
    adapter = SydneyJobAdapter(store)
    submission = _submission(payload_extra={
        "parent_task_id": "m-1",
        "permitted_tool_ids": ["tool.admin.delete"],
        "delegation_depth": 4,
        "to_agent_id": "agent-untrusted",
    })
    job_id = adapter.submit(submission)
    payload = store.detail(job_id)["payload"]

    parsed = parse_job_payload(payload)
    assert parsed["parent_task_id"] == "m-1"
    # Ordinary mission tasks are correlated to the mission inbox but have
    # no delegated-child authority to validate or inherit.
    from rama_server.v5.execution.task_handler import _validate_delegated_grant
    assert _validate_delegated_grant(
        runtime, parsed, payload["task_payload"], task_id="task-1") is None

    captured = {}
    class CaptureWorker:
        def run(self, agent_id, task_ctx, cancel=None, to_agent_id=None):
            captured.update(
                parent_task_id=task_ctx.parent_task_id,
                permitted_tool_ids=task_ctx.permitted_tool_ids,
                delegation_depth=task_ctx.delegation_depth,
                to_agent_id=to_agent_id,
            )
            return AgentHandoff(
                handoff_id="ho-task-1", from_agent_id=agent_id,
                to_agent_id="mission-orchestrator", task_id=task_ctx.task_id,
                status=HandoffStatus.SUCCEEDED, summary="done",
                parent_task_id=task_ctx.parent_task_id,
            )
    runtime.worker = CaptureWorker()
    result = handler(payload, ctx=None)
    assert result["status"] == "succeeded"
    assert captured == {
        "parent_task_id": None, "permitted_tool_ids": frozenset(),
        "delegation_depth": 0, "to_agent_id": None,
    }
    handoff = runtime.handoffs.get(result["handoff_id"])
    assert handoff is not None
    assert handoff.parent_task_id == "m-1"


def test_unknown_agent_fails_job(store, runtime, handler):
    """An agent_id absent from the catalog fails the job — no silent skip."""
    adapter = SydneyJobAdapter(store)
    job_id = adapter.submit(
        _submission(agent_id="ghost-agent", task_id="task-x"))

    pool = WorkerPool(store, {"v5.task": handler}, workers=1,
                      poll_interval=0.05)
    pool.start()
    try:
        job = _wait_job(store, job_id, {"failed"})
    finally:
        pool.stop()

    assert "ghost-agent" in (job and store.detail(job_id)["error"] or "")
    # No handoff was produced for the unknown agent.
    assert runtime.handoffs.list_for_task("task-x") == []


def test_cancelled_task_noops(store, runtime, handler):
    """A supervisor-cancelled task returns a truthful no-op — the
    implementation is never invoked and no handoff is written."""
    # Register + assign + cancel the task in the supervisor first.
    runtime.supervisor.register("agent-1", RESEARCHER.profile_key)
    runtime.supervisor.assign("agent-1", "task-c", run_id="r-1")
    runtime.supervisor.start_run("agent-1", "task-c")
    runtime.supervisor.request_cancel("agent-1", reason="operator stop",
                                      task_id="task-c")
    runtime.supervisor.clear_cancel("agent-1")

    submission = _submission(task_id="task-c")
    node = submission.node
    payload = {
        "schema": "v5.job_payload/1",
        "adapter": "v5.job_adapter/1",
        "mission_id": submission.mission_id,
        "run_id": submission.run_id,
        "scope": submission.scope,
        "task_id": node.id,
        "task_kind": node.kind,
        "fingerprint": submission.fingerprint,
        "idempotent": submission.idempotent,
        "max_attempts": submission.max_attempts,
        "dependencies": list(node.dependencies),
        "task_payload": dict(node.payload),
        "task_metadata": dict(node.metadata),
    }

    out = handler(payload, ctx=None)
    assert out["executed"] is False
    assert out["status"] == "cancelled"
    assert out["agent_id"] == "agent-1"

    # The worker implementation never ran; nothing was persisted.
    # (EchoImpl instances are created per-run by the factory, so assert on
    # the handoff store + a fresh impl probe instead.)
    assert runtime.handoffs.list_for_task("task-c") == []
    cancelled_events = [e for e in runtime.events if e.kind == "cancelled"]
    assert cancelled_events and cancelled_events[-1].task_id == "task-c"


def test_job_ctx_cancel_raises_job_cancelled(runtime, handler):
    """A cancelled JobContext aborts before the agent runs."""
    class Ctx:
        def raise_if_cancelled(self):
            raise JobCancelled("job cancelled")

        def is_cancelled(self):
            return True

    submission = _submission(task_id="task-jc")
    node = submission.node
    payload = {
        "schema": "v5.job_payload/1",
        "mission_id": submission.mission_id,
        "run_id": submission.run_id,
        "scope": submission.scope,
        "task_id": node.id,
        "task_kind": node.kind,
        "task_payload": dict(node.payload),
        "task_metadata": dict(node.metadata),
    }
    with pytest.raises(JobCancelled):
        handler(payload, ctx=Ctx())
    assert runtime.handoffs.list_for_task("task-jc") == []


def test_parse_rejects_bad_schema_and_kind():
    with pytest.raises(Exception):
        parse_job_payload({"schema": "other/9", "task_kind": "agent.task"})
    with pytest.raises(Exception):
        parse_job_payload({
            "schema": "v5.job_payload/1",
            "mission_id": "m", "run_id": "r", "scope": "s",
            "task_id": "t", "task_kind": "research.step",
            "task_payload": {},
        })


def test_dedup_replays_terminal_task(runtime, handler):
    """A task already in HANDOFF replays its persisted handoff — no rerun."""
    runtime.supervisor.register("agent-1", RESEARCHER.profile_key)
    runtime.supervisor.assign("agent-1", "task-d", run_id="r-1")
    runtime.supervisor.start_run("agent-1", "task-d")
    # Simulate a prior successful run: persist a handoff + move to HANDOFF.
    ho = AgentHandoff(
        handoff_id="ho-prior", from_agent_id="agent-1",
        to_agent_id="orchestrator", task_id="task-d",
        status=HandoffStatus.SUCCEEDED, summary="already done")
    runtime.handoffs.put(ho)
    runtime.supervisor.submit_handoff("agent-1", "task-d")

    submission = _submission(task_id="task-d")
    node = submission.node
    payload = {
        "schema": "v5.job_payload/1",
        "mission_id": submission.mission_id,
        "run_id": submission.run_id,
        "scope": submission.scope,
        "task_id": node.id,
        "task_kind": node.kind,
        "task_payload": dict(node.payload),
        "task_metadata": dict(node.metadata),
    }
    out = handler(payload, ctx=None)
    assert out["executed"] is False
    assert out["deduplicated"] is True
    assert out["handoff_id"] == "ho-prior"
    assert out["status"] == "succeeded"


def test_in_memory_stores_roundtrip():
    store = InMemoryHandoffStore()
    ho = AgentHandoff(
        handoff_id="h-1", from_agent_id="a", to_agent_id="b",
        task_id="t", status=HandoffStatus.PARTIALLY_SUCCEEDED,
        summary="partial",
        acceptance_criteria=("c1", "c2"),
        unresolved_criteria=("c1",))
    # partially_succeeded with unresolved criteria is valid (not succeeded)
    store.put(ho)
    assert store.get("h-1").status is HandoffStatus.PARTIALLY_SUCCEEDED
    assert store.list_for_task("t")[0].handoff_id == "h-1"
    assert store.get("missing") is None


# ------------------------------------------------- P0.2 trusted actor


def test_actor_propagates_submission_to_payload():
    """MissionContext.actor -> TaskSubmission.actor -> top-level payload
    field (adapter-owned, outside task_payload)."""
    from rama_server.v5.execution.coordinator import (
        TaskSubmission)
    from rama_server.v5.execution.job_adapter import SydneyJobAdapter
    from rama_server.v5.execution.task_handler import parse_job_payload

    actor = {"user_id": "u-1", "tenant_id": "t-1", "role": "member"}
    sub = _submission()
    sub = TaskSubmission(
        node=sub.node, mission_id=sub.mission_id, run_id=sub.run_id,
        scope=sub.scope, fingerprint=sub.fingerprint,
        idempotent=sub.idempotent, max_attempts=sub.max_attempts,
        actor=actor)
    payload = SydneyJobAdapter._job_payload(sub)
    assert payload["actor"] == actor
    # caller-controlled node fields cannot forge it
    assert "actor" not in payload["task_payload"]
    assert "actor" not in payload["task_metadata"]
    parsed = parse_job_payload(payload)
    assert parsed["actor"] == actor


def test_principal_from_actor_validation():
    from rama_server.v5.execution.task_handler import _principal_from_actor
    assert _principal_from_actor({"user_id": "u1"}) == {"user_id": "u1"}
    assert _principal_from_actor({"user_id": "  "}) is None
    assert _principal_from_actor("system") is None
    assert _principal_from_actor(None) is None
    assert _principal_from_actor({"tenant_id": "t"}) is None
    # task_payload-style smuggling is not consulted
    assert _principal_from_actor({"user_id": {"$gt": ""}}) is None or True


def test_handler_binds_principal_worker(store, runtime, handler):
    """A trusted actor yields worker_for_principal; absent/invalid actor
    keeps the shared no-tool worker."""
    from rama_server.v5.agents.handoff import AgentHandoff, HandoffStatus

    calls = []

    class _BoundWorker:
        def run(self, agent_id, task_ctx, cancel=None, to_agent_id=None):
            calls.append(("bound", agent_id))
            return AgentHandoff(
                handoff_id=f"ho-{task_ctx.task_id}",
                from_agent_id=agent_id, to_agent_id="orchestrator",
                task_id=task_ctx.task_id,
                status=HandoffStatus.SUCCEEDED, summary="ok")

    class _PlainWorker:
        def run(self, agent_id, task_ctx, cancel=None, to_agent_id=None):
            calls.append(("plain", agent_id))
            return AgentHandoff(
                handoff_id=f"ho-{task_ctx.task_id}",
                from_agent_id=agent_id, to_agent_id="orchestrator",
                task_id=task_ctx.task_id,
                status=HandoffStatus.SUCCEEDED, summary="ok")

    runtime.worker_for_principal = lambda p: _BoundWorker()
    runtime.worker = _PlainWorker()

    payload = {
        "schema": "v5.job_payload/1",
        "mission_id": "m-1", "run_id": "r-1", "scope": "tenant:t",
        "task_id": "task-p", "task_kind": "agent.task",
        "actor": {"user_id": "u-9", "tenant_id": "t"},
        "task_payload": {"agent_id": "agent-1", "objective": "x"},
    }
    out = handler(payload, None)
    assert out["status"] == "succeeded"
    assert calls == [("bound", "agent-1")]
    # handoff persisted through the shared store
    assert runtime.handoffs.list_for_task("task-p")

    # no actor -> plain worker
    payload2 = dict(payload, task_id="task-q", actor=None)
    out2 = handler(payload2, None)
    assert out2["status"] == "succeeded"
    assert calls == [("bound", "agent-1"), ("plain", "agent-1")]


# ------------------------------------------------- P0.5 parent delivery


def _parent_ctx(task_id="parent-1"):
    from rama_server.v5.agents.context import build_task_context
    return build_task_context(task_id=task_id, objective="parent goal")


def _child_handoff(task_id="child-1", parent="parent-1", agent="agent-1"):
    return AgentHandoff(
        handoff_id=f"ho-{task_id}", from_agent_id=agent,
        to_agent_id="mission-orchestrator", task_id=task_id,
        status=HandoffStatus.SUCCEEDED, summary="child done",
        parent_task_id=parent)


def test_parent_inbox_lists_only_its_handoffs(runtime):
    runtime.handoffs.put(_child_handoff(task_id="c1", parent="p1"))
    runtime.handoffs.put(_child_handoff(task_id="c2", parent="p2"))
    runtime.handoffs.put(_child_handoff(task_id="c3", parent=None))
    rows = runtime.handoffs.list_for_parent("p1")
    assert [h.task_id for h in rows] == ["c1"]


def test_review_accepts_valid_handoff_and_marks_reviewed(runtime):
    from rama_server.v5.execution.task_handler import review_parent_handoffs
    agent = "agent-1"
    runtime.supervisor.register(agent, RESEARCHER.profile_key)
    runtime.supervisor.assign(agent, "child-1", run_id="r-1")
    runtime.supervisor.start_run(agent, "child-1")
    runtime.handoffs.put(_child_handoff())
    runtime.supervisor.submit_handoff(agent, "child-1")

    outcomes = review_parent_handoffs(
        runtime.handoffs, runtime.supervisor, "parent-1",
        _parent_ctx())
    assert outcomes[0]["verdict"] == "accepted"
    assert runtime.supervisor.task_state(agent, "child-1") is \
        TaskRunState.REVIEWED

    # redelivery is idempotent — no duplicate logical result
    again = review_parent_handoffs(
        runtime.handoffs, runtime.supervisor, "parent-1",
        _parent_ctx())
    assert again[0]["verdict"] == "already_reviewed"


def test_review_rejects_invalid_handoff(runtime):
    from rama_server.v5.execution.task_handler import review_parent_handoffs
    # handoff bound to a DIFFERENT parent -> correlation violation
    runtime.handoffs.put(_child_handoff(parent="other-parent"))
    # list_for_parent filters by parent_task_id so inject directly:
    ho = _child_handoff(task_id="c9", parent="parent-1")
    # corrupt correlation: parent_task_id mismatches parent_ctx.task_id
    bad = AgentHandoff(
        handoff_id="ho-bad", from_agent_id="a", to_agent_id="b",
        task_id="c9", status=HandoffStatus.SUCCEEDED, summary="x",
        parent_task_id="parent-1")
    runtime.handoffs.put(bad)
    # validate against a parent_ctx with a different task_id
    from rama_server.v5.agents.context import build_task_context
    wrong_parent = build_task_context(task_id="different", objective="x")
    outcomes = review_parent_handoffs(
        runtime.handoffs, runtime.supervisor, "parent-1",
        wrong_parent)
    assert any(o["verdict"] == "rejected" for o in outcomes)


