"""Extra Prompt 06 — AgentScheduler wiring into MissionExecutionService.

Covers: per-agent ``max_parallel_tasks`` enforcement in ``advance()``,
global semaphore, priority/fairness ordering, trace_id propagation onto
JobStore job rows, and graceful degradation (no scheduler, unknown
profiles, scheduler faults, non-agent tasks).
"""
from __future__ import annotations

import pytest

from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.agents.scheduler import (
    AgentScheduler,
    UnknownTaskError,
)
from rama_server.v5.execution.coordinator import MissionContext
from rama_server.v5.execution.graph import TaskNode
from rama_server.v5.execution.job_adapter import SydneyJobAdapter
from rama_server.v5.execution.mission_service import MissionExecutionService


class _FakeRuntime:
    """In-memory JobRuntimePort stand-in (same shape as the mission
    service tests use)."""

    def __init__(self):
        self.jobs = {}
        self.n = 0
        self.submitted = []

    def submit(self, submission):
        self.n += 1
        jid = f"job-{self.n}"
        for j in self.jobs.values():
            if j["fp"] == submission.fingerprint:
                return j["job_id"]
        self.jobs[jid] = {"job_id": jid, "fp": submission.fingerprint,
                          "state": "queued", "cancelled": False}
        self.submitted.append(submission)
        return jid

    def status(self, job_id):
        j = self.jobs[job_id]
        return {"state": j["state"], "status": j["state"]}

    def cancel(self, job_id):
        j = self.jobs[job_id]
        if j["state"] in ("succeeded", "failed", "cancelled"):
            return False
        j["state"] = "cancelled"
        return True

    def succeed(self, job_id):
        self.jobs[job_id]["state"] = "succeeded"

    def fail(self, job_id):
        self.jobs[job_id]["state"] = "failed"

    def job_for_task(self, task_id):
        for s in self.submitted:
            if s.node.id == task_id:
                for jid, j in self.jobs.items():
                    if j["fp"] == s.fingerprint:
                        return jid
        return None


def _profile(agent_type="bot", version="1", max_parallel=1):
    return AgentProfile(agent_type=agent_type, version=version,
                        max_parallel_tasks=max_parallel)


def _scheduler(profiles=None, **kw):
    """Scheduler resolving agent_id -> profile via an injected mapping."""
    table = dict(profiles or {})
    return AgentScheduler(profile_for=lambda aid: table.get(aid), **kw)


def _ctx(mid="m-1", trace_id=""):
    return MissionContext(mission_id=mid, run_id="r-1",
                          scope="tenant:t", actor={"user_id": "u-1"},
                          trace_id=trace_id)


def _agent_task(tid, agent_id="a1", criticality=None):
    meta = {"criticality": criticality} if criticality else {}
    return TaskNode(id=tid, kind="agent.task",
                    payload={"agent_id": agent_id, "objective": tid},
                    metadata=meta)


def _svc(tmp_path, runtime, name="missions.sqlite3", scheduler=None):
    return MissionExecutionService(tmp_path / name, runtime,
                                   scheduler=scheduler)


# ------------------------------------------------------- per-agent caps --


def test_per_agent_cap_enforced_in_advance(tmp_path):
    """profile.max_parallel_tasks=1 serializes same-agent dispatch."""
    rt = _FakeRuntime()
    sched = _scheduler({"a1": _profile(max_parallel=1)})
    svc = _svc(tmp_path, rt, scheduler=sched)
    snap = svc.start([_agent_task("a"), _agent_task("b")], _ctx())
    assert len(rt.submitted) == 1
    states = {t["task_id"]: t["state"] for t in snap["tasks"]}
    assert states["a"] == "queued"
    assert states["b"] == "pending"  # deferred by scheduler, no job yet

    # A second advance without completion must NOT dispatch b.
    svc.advance("m-1")
    assert len(rt.submitted) == 1

    # Completing a frees the slot; the next advance promotes + submits b.
    rt.succeed(rt.job_for_task("a"))
    svc.advance("m-1")
    assert len(rt.submitted) == 2
    assert rt.job_for_task("b") is not None
    svc.close()


def test_profile_parallelism_is_respected(tmp_path):
    """max_parallel_tasks=2 lets two same-agent tasks dispatch together."""
    rt = _FakeRuntime()
    sched = _scheduler({"a1": _profile(max_parallel=2)})
    svc = _svc(tmp_path, rt, scheduler=sched)
    svc.start([_agent_task("a"), _agent_task("b"), _agent_task("c")],
              _ctx())
    assert len(rt.submitted) == 2  # third waits for a free slot
    svc.close()


def test_global_semaphore_caps_across_agents(tmp_path):
    """max_concurrent_runs bounds total in-flight dispatches."""
    rt = _FakeRuntime()
    sched = _scheduler(
        {"a1": _profile("ta", max_parallel=4),
         "b1": _profile("tb", max_parallel=4)},
        max_concurrent_runs=1)
    svc = _svc(tmp_path, rt, scheduler=sched)
    svc.start([_agent_task("a", "a1"), _agent_task("b", "b1")], _ctx())
    assert len(rt.submitted) == 1
    svc.close()


def test_unknown_agent_gets_default_cap(tmp_path):
    """No resolvable profile -> conservative default cap of 1."""
    rt = _FakeRuntime()
    sched = AgentScheduler()  # no catalog / profile_for at all
    svc = _svc(tmp_path, rt, scheduler=sched)
    svc.start([_agent_task("a", "ghost"), _agent_task("b", "ghost")],
              _ctx())
    assert len(rt.submitted) == 1
    svc.close()


def test_non_agent_tasks_bypass_scheduler(tmp_path):
    """Tasks without agent identity are not governed by per-agent caps."""
    rt = _FakeRuntime()
    sched = _scheduler({"a1": _profile(max_parallel=1)})
    svc = _svc(tmp_path, rt, scheduler=sched)
    plain = TaskNode(id="plain", kind="task", payload={"q": "x"})
    svc.start([_agent_task("a"), plain], _ctx())
    assert len(rt.submitted) == 2  # agent task + ungoverned plain task
    svc.close()


# --------------------------------------------------- priority / fairness --


def test_priority_orders_queued_dispatch(tmp_path):
    """Higher-criticality queued work wins the freed slot."""
    rt = _FakeRuntime()
    sched = _scheduler({"a1": _profile(max_parallel=1)})
    svc = _svc(tmp_path, rt, scheduler=sched)
    nodes = [
        _agent_task("a"),                                  # dispatched
        _agent_task("b", criticality="low"),               # queued, low
        _agent_task("c", criticality="critical"),          # queued, high
    ]
    svc.start(nodes, _ctx())
    assert len(rt.submitted) == 1
    rt.succeed(rt.job_for_task("a"))
    svc.advance("m-1")
    # c (critical) must dispatch before b (low) despite b enqueueing first.
    assert rt.job_for_task("c") is not None
    assert rt.job_for_task("b") is None
    svc.close()


def test_fairness_round_robins_across_missions(tmp_path):
    """Equal-priority queued work rotates across missions (RR), not FIFO."""
    rt1, rt2 = _FakeRuntime(), _FakeRuntime()
    sched = _scheduler({"ag": _profile("bot", max_parallel=8)},
                       max_concurrent_runs=1)
    svc1 = _svc(tmp_path, rt1, "m1.sqlite3", scheduler=sched)
    svc2 = _svc(tmp_path, rt2, "m2.sqlite3", scheduler=sched)

    # m1 fills the single global slot; m1:a2 and m2:b1 queue behind it.
    svc1.start([_agent_task("a1", "ag"), _agent_task("a2", "ag")],
               _ctx("m1"))
    svc2.start([_agent_task("b1", "ag")], _ctx("m2"))
    assert len(rt1.submitted) == 1 and len(rt2.submitted) == 0

    # a1 completes: m2 was never served, so b1 wins over the earlier-
    # enqueued a2 (least-recently-served round-robin beats FIFO).
    rt1.succeed(rt1.job_for_task("a1"))
    svc1.advance("m1")
    svc2.advance("m2")
    assert rt2.job_for_task("b1") is not None
    assert rt1.job_for_task("a2") is None

    # b1 completes -> a2 finally dispatches.
    rt2.succeed(rt2.job_for_task("b1"))
    svc2.advance("m2")
    svc1.advance("m1")
    assert rt1.job_for_task("a2") is not None
    svc1.close()
    svc2.close()


def test_failure_cascade_leaves_no_leaked_admissions(tmp_path):
    """A failed dependency blocks dependents AND frees scheduler slots;
    no queued admission is left behind for work that can never run."""
    rt = _FakeRuntime()
    sched = _scheduler({"a1": _profile(max_parallel=1),
                        "b1": _profile("tb", max_parallel=1)})
    svc = _svc(tmp_path, rt, scheduler=sched)
    nodes = [
        _agent_task("dep", "a1"),
        # mid shares dep's agent -> scheduler-queued behind the cap.
        TaskNode(id="mid", kind="agent.task",
                 payload={"agent_id": "a1", "objective": "m"}),
        # leaf depends on dep -> blocks when dep fails (never admitted).
        TaskNode(id="leaf", kind="agent.task",
                 payload={"agent_id": "b1", "objective": "l"},
                 dependencies=("dep",)),
    ]
    snap = svc.start(nodes, _ctx())
    # dep dispatched; mid queued on a1's cap; leaf waits on dep.
    assert len(rt.submitted) == 1
    rt.fail(rt.job_for_task("dep"))
    snap = svc.advance("m-1")
    states = {t["task_id"]: t["state"] for t in snap["tasks"]}
    assert states["dep"] == "failed"
    assert states["leaf"] == "blocked"
    # dep's slot freed -> mid was promoted and submitted; leaf, which
    # was never admitted, leaves nothing queued behind.
    assert rt.job_for_task("mid") is not None
    assert sched.queued == ()
    svc.close()


def test_cancel_withdraws_queued_admission(tmp_path):
    rt = _FakeRuntime()
    sched = _scheduler({"a1": _profile(max_parallel=1)})
    svc = _svc(tmp_path, rt, scheduler=sched)
    svc.start([_agent_task("a"), _agent_task("b")], _ctx())
    assert len(sched.queued) == 1  # b waiting on the cap
    svc.cancel("m-1")
    svc.advance("m-1")
    assert sched.queued == ()
    assert sched.running == ()
    svc.close()


# -------------------------------------------------------- trace_id --------


def test_trace_id_lands_on_job_rows(tmp_path):
    """MissionContext.trace_id reaches the JobStore row + payload."""
    store = JobStore(tmp_path / "jobs.sqlite3")
    try:
        adapter = SydneyJobAdapter(store)
        sched = _scheduler({"a1": _profile(max_parallel=2)})
        svc = _svc(tmp_path, adapter, scheduler=sched)
        svc.start([_agent_task("a")], _ctx(trace_id="trace-abc-123"))
        rows = store.list_details(kind="v5.task")
        assert len(rows) == 1
        row = rows[0]
        # top-level additive field + payload + task_metadata all carry it
        assert row["trace_id"] == "trace-abc-123"
        assert row["payload"]["trace_id"] == "trace-abc-123"
        assert row["payload"]["task_metadata"]["trace_id"] == \
            "trace-abc-123"
        # adapter-normalized status surface exposes it too
        assert adapter.get(row["job_id"])["trace_id"] == "trace-abc-123"
        svc.close()
    finally:
        store.close()


def test_empty_trace_id_stays_none(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    try:
        adapter = SydneyJobAdapter(store)
        svc = _svc(tmp_path, adapter)
        svc.start([_agent_task("a")], _ctx())  # trace_id=""
        row = store.list_details(kind="v5.task")[0]
        assert row["trace_id"] is None
        svc.close()
    finally:
        store.close()


# ---------------------------------------------------- degradation ---------


class _BrokenScheduler:
    """Scheduler stand-in that fails every consult — must degrade to
    ungoverned dispatch, never stall the mission."""

    running = ()
    queued = ()

    def submit(self, request):  # pragma: no cover - exercised via svc
        raise RuntimeError("scheduler exploded")

    def release(self, task_id):
        raise UnknownTaskError(task_id)

    def cancel(self, task_id):
        raise UnknownTaskError(task_id)


def test_broken_scheduler_degrades_to_dispatch(tmp_path):
    rt = _FakeRuntime()
    svc = _svc(tmp_path, rt, scheduler=_BrokenScheduler())
    svc.start([_agent_task("a"), _agent_task("b")], _ctx())
    assert len(rt.submitted) == 2
    svc.close()


def test_no_scheduler_preserves_unbounded_dispatch(tmp_path):
    """Default (scheduler=None) keeps pre-EP06 behavior."""
    rt = _FakeRuntime()
    svc = _svc(tmp_path, rt)
    svc.start([_agent_task("a"), _agent_task("b"), _agent_task("c")],
              _ctx())
    assert len(rt.submitted) == 3
    svc.close()
