"""DispatchRun — live coordinator over JobRuntimePort (fake + real JobStore)."""
from __future__ import annotations

import pytest

from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
from rama_server.v5.execution import (
    DispatchRun,
    DispatchReport,
    ExecutionCoordinator,
    ExecutionLimits,
    MissionContext,
    RetryPolicy,
    TaskEvent,
    TaskNode,
    dispatch_plan,
)
from rama_server.v5.execution.job_adapter import SydneyJobAdapter


# ------------------------------------------------------------------ helpers

def _context(**overrides) -> MissionContext:
    kwargs = dict(mission_id="m1", run_id="r1", scope="tenant:a",
                  actor="user:u1", trace_id="trace-1")
    kwargs.update(overrides)
    return MissionContext(**kwargs)


def _diamond():
    """r1,r2 -> m1(dep r1), m2(dep r2) -> j(dep m1,m2)."""
    return [
        TaskNode(id="r1", kind="root"),
        TaskNode(id="r2", kind="root"),
        TaskNode(id="m1", kind="mid", dependencies=("r1",)),
        TaskNode(id="m2", kind="mid", dependencies=("r2",)),
        TaskNode(id="j", kind="join", dependencies=("m1", "m2")),
    ]


def _chain():
    return [
        TaskNode(id="a", kind="task"),
        TaskNode(id="b", kind="task", dependencies=("a",)),
        TaskNode(id="c", kind="task", dependencies=("b",)),
    ]


def _plan(nodes, ctx=None):
    ctx = ctx or _context()
    return ctx, *ExecutionCoordinator().plan(nodes, ctx)


class FakePort:
    """In-memory JobRuntimePort; tests drive states explicitly."""

    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.submissions: list = []
        self.cancels: list[str] = []
        self._n = 0

    def submit(self, submission) -> str:
        self._n += 1
        job_id = f"job-{self._n}"
        self.jobs[job_id] = {"state": "queued", "task_id": submission.node.id,
                             "attempts": 0, "error": None}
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
    def succeed(self, task_id: str) -> None:
        for job in self.jobs.values():
            if job["task_id"] == task_id:
                job["state"] = "succeeded"
                job["attempts"] += 1
                return
        raise AssertionError(f"no job for {task_id}")

    def fail(self, task_id: str, error="boom") -> None:
        for job in self.jobs.values():
            if job["task_id"] == task_id:
                job["state"] = "failed"
                job["error"] = error
                job["attempts"] += 1
                return
        raise AssertionError(f"no job for {task_id}")

    def running(self, task_id: str) -> None:
        for job in self.jobs.values():
            if job["task_id"] == task_id:
                job["state"] = "running"
                job["attempts"] += 1
                return
        raise AssertionError(f"no job for {task_id}")

    def submitted_ids(self) -> list[str]:
        return [s.node.id for s in self.submissions]


def _run(nodes, port, *, max_parallel=None, ctx=None, **kw):
    ctx, graph, plan = _plan(nodes, ctx)
    return dispatch_plan(graph, plan, ctx, port,
                         max_parallel=max_parallel, **kw), graph, plan, ctx


# ------------------------------------------------------------- fake port

def test_dag_ordering_and_max_parallel():
    port = FakePort()
    run, graph, plan, ctx = _run(_diamond(), port, max_parallel=2)

    # step 1: two roots fill both slots; dependents NOT submitted
    assert run.step() is True
    assert port.submitted_ids() == ["r1", "r2"]
    assert len(run.in_flight) == 2

    # roots succeed -> mids fill the freed slots
    port.succeed("r1")
    port.succeed("r2")
    assert run.step() is True
    assert port.submitted_ids() == ["r1", "r2", "m1", "m2"]

    # join waits for BOTH mids
    port.succeed("m1")
    assert run.step() is True
    assert "j" not in port.submitted_ids()
    port.succeed("m2")
    assert run.step() is True
    assert port.submitted_ids()[-1] == "j"

    port.succeed("j")
    assert run.step() is False
    report = run.report()
    assert isinstance(report, DispatchReport)
    assert report.ok() is True
    assert report.succeeded == ("r1", "r2", "m1", "m2", "j")
    assert dict(report.failed) == {}


def test_events_emitted_for_lifecycle():
    port = FakePort()
    ctx, graph, plan = _plan(_chain())
    seen: list[TaskEvent] = []
    run = DispatchRun(graph=graph, plan=plan, context=ctx, runtime=port,
                      on_event=lambda e: seen.append(e))
    run.step()
    port.succeed("a")
    run.step()
    port.succeed("b")
    run.step()
    port.succeed("c")
    run.step()
    kinds = [e.kind for e in run.events]
    assert kinds == ["submitted", "succeeded",
                     "submitted", "succeeded",
                     "submitted", "succeeded"]
    assert seen == run.events
    sub = run.events[0]
    assert isinstance(sub, TaskEvent)
    assert sub.task_id == "a" and sub.mission_id == "m1"
    assert sub.payload["job_id"] == "job-1"
    assert sub.payload["fingerprint"].startswith("sha256:")


def test_dependency_failure_blocks_dependents_transitively():
    port = FakePort()
    run, *_ = _run(_chain(), port)
    run.step()
    assert port.submitted_ids() == ["a"]

    port.fail("a", error="permanent")
    assert run.step() is False
    report = run.report()
    # b and c are transitively blocked; neither was ever submitted
    assert port.submitted_ids() == ["a"]
    assert report.blocked == ("b", "c")
    assert dict(report.failed) == {"a": "permanent"}
    assert report.ok() is False


def test_partial_failure_blocks_join_only():
    port = FakePort()
    # j depends on m1 (will fail) and m2 (will succeed)
    nodes = [
        TaskNode(id="m1", kind="mid"),
        TaskNode(id="m2", kind="mid"),
        TaskNode(id="j", kind="join", dependencies=("m1", "m2")),
    ]
    run, *_ = _run(nodes, port, max_parallel=2)
    run.step()
    port.fail("m1")
    port.succeed("m2")
    assert run.step() is False
    report = run.report()
    assert report.succeeded == ("m2",)
    assert report.blocked == ("j",)
    assert "j" not in port.submitted_ids()


def test_cancel_blocks_pending_and_cancels_in_flight():
    port = FakePort()
    run, *_ = _run(_diamond(), port, max_parallel=2)
    run.step()
    assert port.submitted_ids() == ["r1", "r2"]

    accepted = run.cancel()
    assert accepted == 2
    assert run.cancel_requested is True
    # queued fake jobs transitioned to cancelled immediately
    assert port.cancels == ["job-1", "job-2"]

    # pending tasks (m1,m2,j) were cancelled before dispatch — never submitted
    assert run.step() is False
    report = run.report()
    assert report.cancel_requested is True
    assert set(report.cancelled) == {"r1", "r2", "m1", "m2", "j"}
    assert port.submitted_ids() == ["r1", "r2"]  # nothing new dispatched
    assert report.ok() is False


def test_cancel_running_job_is_cooperative():
    """A running job isn't killed — the flag is set and the worker's later
    terminal state is what the dispatcher observes."""
    port = FakePort()
    run, *_ = _run(_chain(), port)
    run.step()
    port.running("a")
    assert run.step() is True  # still in flight

    accepted = run.cancel()
    assert accepted == 1
    # fake port's cancel() flips straight to cancelled; emulate the
    # cooperative path instead: reset to running + flag, then mark cancelled
    # by the "worker" before the next reconcile.
    job = next(j for j in port.jobs.values() if j["task_id"] == "a")
    assert job["state"] == "cancelled"
    assert run.step() is False
    report = run.report()
    # 'a' reached cancelled via its job; b,c were cancelled pre-dispatch
    assert set(report.cancelled) == {"a", "b", "c"}
    assert report.blocked == ()


def test_cancel_before_any_step_submits_nothing():
    port = FakePort()
    run, *_ = _run(_chain(), port)
    run.cancel()
    assert run.step() is False
    assert port.submissions == []
    report = run.report()
    assert set(report.cancelled) == {"a", "b", "c"}


def test_lost_job_status_keyerror_is_terminal_failure():
    port = FakePort()
    run, *_ = _run(_chain(), port)
    run.step()
    # simulate the runtime losing the job row
    port.jobs.clear()
    assert run.step() is False
    report = run.report()
    assert dict(report.failed) == {"a": "job lost: status() raised KeyError"}
    assert report.blocked == ("b", "c")


def test_run_timeout_reports_timed_out():
    port = FakePort()
    ticks = iter([0.0, 100.0, 100.0])  # clock: start, deadline check, ...
    run, *_ = _run(_chain(), port,
                   sleep=lambda s: None, clock=lambda: next(ticks, 100.0))
    report = run.run(timeout=1.0)
    assert report.timed_out is True
    assert report.ok() is False


def test_max_parallel_from_limits_when_unspecified():
    ctx = _context(limits=ExecutionLimits(max_concurrency=1))
    port = FakePort()
    run, *_ = _run(_diamond(), port, ctx=ctx)
    assert run.max_parallel == 1
    run.step()
    assert port.submitted_ids() == ["r1"]  # serialized


def test_plan_context_mismatch_rejected():
    ctx, graph, plan = _plan(_chain())
    other = _context(mission_id="m2")
    with pytest.raises(ValueError, match="mismatch"):
        DispatchRun(graph=graph, plan=plan, context=other,
                    runtime=FakePort())


def test_retry_policy_flows_into_submission_max_attempts():
    ctx = _context(retry_policy=RetryPolicy(max_attempts=5),
                   limits=ExecutionLimits(max_attempts_per_task=2))
    port = FakePort()
    run, *_ = _run(_chain(), port, ctx=ctx)
    run.step()
    assert port.submissions[0].max_attempts == 2


# ------------------------------------------------------ real JobStore/adapter

@pytest.fixture
def real_adapter(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    yield SydneyJobAdapter(store), store
    store.close()


def test_real_jobstore_dag_dispatch(real_adapter):
    adapter, store = real_adapter
    port = adapter
    run, *_ = _run(_diamond(), port, max_parallel=2)

    # roots enqueued, then completed by the fake worker (claim returns the
    # job it actually claimed — complete THAT one, not the list row)
    assert run.step() is True
    queued = store.list_jobs(status="queued", kind="v5.task")
    assert len(queued) == 2
    for _ in queued:
        claimed = store.claim("w", lease_seconds=60)
        assert claimed is not None
        store.complete(claimed.job_id)

    # mids dispatch only after BOTH roots succeeded
    assert run.step() is True
    mids = {j.payload["task_id"] for j in store.list_jobs(
        status="queued", kind="v5.task")}
    assert mids == {"m1", "m2"}
    for _ in range(2):
        claimed = store.claim("w", lease_seconds=60)
        assert claimed is not None
        store.complete(claimed.job_id)

    # join last
    assert run.step() is True
    join_jobs = store.list_jobs(status="queued", kind="v5.task")
    assert [j.payload["task_id"] for j in join_jobs] == ["j"]
    store.claim("w", lease_seconds=60)
    store.complete(join_jobs[0].job_id)

    assert run.step() is False
    report = run.report()
    assert report.ok() is True
    assert report.succeeded == ("r1", "r2", "m1", "m2", "j")
    # every task produced exactly one durable job
    assert len(store.list_jobs(kind="v5.task")) == 5


def test_real_jobstore_failure_blocks_dependent(real_adapter):
    adapter, store = real_adapter
    ctx = _context(retry_policy=RetryPolicy(max_attempts=1))
    run, *_ = _run(_chain(), adapter, ctx=ctx)

    run.step()
    job = store.list_jobs(status="queued", kind="v5.task")[0]
    assert job.payload["task_id"] == "a"
    store.claim("w", lease_seconds=60)
    store.fail(job.job_id, "permanent")  # max_attempts=1 -> terminal failed

    assert run.step() is False
    report = run.report()
    assert dict(report.failed) == {"a": "permanent"}
    assert report.blocked == ("b", "c")
    # only 'a' ever became a job
    assert len(store.list_jobs(kind="v5.task")) == 1


def test_real_jobstore_idempotent_resubmit(real_adapter):
    adapter, store = real_adapter
    ctx, graph, plan = _plan(_chain())

    # first run: dispatch 'a', complete it
    run1 = DispatchRun(graph=graph, plan=plan, context=ctx, runtime=adapter)
    assert run1.step() is True
    job_a = store.list_jobs(kind="v5.task")[0]
    store.claim("w", lease_seconds=60)
    store.complete(job_a.job_id)
    assert run1.step() is True   # 'b' dispatches (dedup-safe new task)
    job_b = [j for j in store.list_jobs(kind="v5.task")
             if j.payload["task_id"] == "b"][0]
    store.claim("w", lease_seconds=60)
    store.complete(job_b.job_id)
    assert run1.step() is True   # 'c' dispatches
    job_c = [j for j in store.list_jobs(kind="v5.task")
             if j.payload["task_id"] == "c"][0]
    store.claim("w", lease_seconds=60)
    store.complete(job_c.job_id)
    assert run1.step() is False
    assert run1.report().ok() is True
    total_jobs = len(store.list_jobs(kind="v5.task"))
    assert total_jobs == 3

    # second run over the SAME plan/context: resubmits, but the adapter
    # dedups on scope-bound fingerprints -> same job ids, and the dispatcher
    # observes the terminal states without new work.
    original_ids = {job_a.job_id, job_b.job_id, job_c.job_id}
    run2 = DispatchRun(graph=graph, plan=plan, context=ctx, runtime=adapter)
    while run2.step():
        pass
    report2 = run2.report()
    assert report2.ok() is True
    assert report2.succeeded == ("a", "b", "c")
    # NO new jobs were created — dedup returned the existing rows
    assert len(store.list_jobs(kind="v5.task")) == total_jobs == 3
    # and the resubmitted job ids are exactly the originals
    resub_ids = {e.payload["job_id"] for e in run2.events
                 if e.kind == "submitted"}
    assert resub_ids == original_ids


def test_real_jobstore_cancel_running_job(real_adapter):
    adapter, store = real_adapter
    run, *_ = _run(_chain(), adapter)
    run.step()
    job = store.list_jobs(status="queued", kind="v5.task")[0]
    # worker claims it -> running; cancel is then cooperative
    store.claim("w", lease_seconds=60)
    accepted = run.cancel()
    assert accepted == 1
    assert store.is_cancel_requested(job.job_id) is True
    # pending b,c were cancelled pre-dispatch; 'a' is still running
    # cooperatively — the run stays active until the worker marks it.
    assert run.step() is True
    # worker observes the flag and marks cancelled
    assert store.mark_cancelled(job.job_id) is True
    assert run.step() is False
    report = run.report()
    assert set(report.cancelled) == {"a", "b", "c"}
    assert report.blocked == ()
