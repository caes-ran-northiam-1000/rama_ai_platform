"""P0.8 — durable mission lifecycle over JobRuntimePort."""
from __future__ import annotations

import pytest

from rama_server.v5.execution.coordinator import MissionContext
from rama_server.v5.execution.graph import TaskNode
from rama_server.v5.execution.mission_service import MissionExecutionService


class _FakeRuntime:
    """In-memory JobRuntimePort stand-in with real status semantics."""

    def __init__(self):
        self.jobs = {}
        self.n = 0
        self.submitted = []

    def submit(self, submission):
        self.n += 1
        jid = f"job-{self.n}"
        # idempotent: same fingerprint -> same job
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


def _ctx(mid="m-1"):
    return MissionContext(mission_id=mid, run_id="r-1",
                          scope="tenant:t", actor={"user_id": "u-1"})


def _svc(tmp_path):
    rt = _FakeRuntime()
    svc = MissionExecutionService(tmp_path / "missions.sqlite3", rt)
    return svc, rt


def test_independent_tasks_submit_together(tmp_path):
    svc, rt = _svc(tmp_path)
    nodes = [TaskNode(id="a", kind="agent.task",
                      payload={"agent_id": "x", "objective": "1"}),
             TaskNode(id="b", kind="agent.task",
                      payload={"agent_id": "x", "objective": "2"})]
    snap = svc.start(nodes, _ctx())
    assert snap["state"] == "running"
    assert len(rt.submitted) == 2
    assert {t["task_id"] for t in snap["tasks"]} == {"a", "b"}
    assert all(t["job_id"] for t in snap["tasks"])
    svc.close()


def test_dependency_waits_for_success(tmp_path):
    svc, rt = _svc(tmp_path)
    nodes = [TaskNode(id="a"), TaskNode(id="b"),
             TaskNode(id="c", dependencies=("a", "b"))]
    snap = svc.start(nodes, _ctx())
    assert len(rt.submitted) == 2  # c not dispatched
    # succeed a and b -> advance submits c
    for t in snap["tasks"]:
        if t["task_id"] in ("a", "b"):
            rt.succeed(t["job_id"])
    snap2 = svc.advance("m-1")
    assert len(rt.submitted) == 3
    c = [t for t in snap2["tasks"] if t["task_id"] == "c"][0]
    assert c["job_id"] is not None
    svc.close()


def test_advance_idempotent_no_duplicate_jobs(tmp_path):
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx())
    svc.advance("m-1")
    svc.advance("m-1")
    assert len(rt.submitted) == 1
    svc.close()


def test_failed_dependency_blocks_dependent(tmp_path):
    svc, rt = _svc(tmp_path)
    nodes = [TaskNode(id="a"), TaskNode(id="c", dependencies=("a",))]
    snap = svc.start(nodes, _ctx())
    a = [t for t in snap["tasks"] if t["task_id"] == "a"][0]
    rt.fail(a["job_id"])
    snap2 = svc.advance("m-1")
    c = [t for t in snap2["tasks"] if t["task_id"] == "c"][0]
    assert c["state"] == "blocked"
    assert c["job_id"] is None
    assert snap2["state"] in ("failed", "partially_succeeded")
    svc.close()


def test_mixed_outcomes_partial(tmp_path):
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a"), TaskNode(id="b")], _ctx())
    snap = svc.status("m-1")
    for t in snap["tasks"]:
        (rt.succeed if t["task_id"] == "a" else rt.fail)(t["job_id"])
    snap2 = svc.advance("m-1")
    assert snap2["state"] == "partially_succeeded"
    svc.close()


def test_all_succeeded(tmp_path):
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx())
    snap = svc.status("m-1")
    rt.succeed(snap["tasks"][0]["job_id"])
    assert svc.advance("m-1")["state"] == "succeeded"
    svc.close()


def test_cancel_blocks_dispatch_and_is_idempotent(tmp_path):
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a"), TaskNode(id="b", dependencies=("a",))],
              _ctx())
    r1 = svc.cancel("m-1")
    r2 = svc.cancel("m-1")  # idempotent
    assert r1["cancelled_jobs"] >= 1
    snap = svc.advance("m-1")  # no new dispatch after cancel
    assert len(rt.submitted) == 1
    assert snap["state"] == "cancelled"
    svc.close()


def test_resume_recovers_without_duplicate(tmp_path):
    path = tmp_path / "missions.sqlite3"
    rt = _FakeRuntime()
    svc1 = MissionExecutionService(path, rt)
    svc1.start([TaskNode(id="a"), TaskNode(id="b", dependencies=("a",))],
               _ctx())
    svc1.close()
    # reconstruct — same store, same runtime
    svc2 = MissionExecutionService(path, rt)
    snap = svc2.advance("m-1")
    assert len(rt.submitted) == 1  # a's job recovered, b still waiting
    a = [t for t in snap["tasks"] if t["task_id"] == "a"][0]
    assert a["job_id"] is not None and a["state"] == "queued"
    svc2.close()


def test_actor_bound_into_submission(tmp_path):
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx())
    assert rt.submitted[0].actor == {"user_id": "u-1"}
    svc.close()


def test_cancel_running_job_stays_running_until_confirmed(tmp_path):
    """P0.8.1: a running job that only RECEIVED a cancel request is not
    reported cancelled — mission stays running until job store confirms."""
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx())
    snap = svc.status("m-1")
    jid = snap["tasks"][0]["job_id"]
    rt.jobs[jid]["state"] = "running"
    svc.advance("m-1")

    class _CoopCancel(_FakeRuntime):
        def cancel(self, job_id):
            # cooperative: flag set, job still running
            self.jobs[job_id]["cancel_requested"] = True
            return True
    svc2_rt = _CoopCancel()
    svc2_rt.jobs = rt.jobs  # share job rows
    svc2 = MissionExecutionService(tmp_path / "m2.sqlite3", svc2_rt)
    # seed same mission into svc2's store by starting identically is
    # complex — instead verify on svc with monkeypatched runtime cancel
    svc._runtime = _CoopCancel()
    svc._runtime.jobs = rt.jobs
    svc.cancel("m-1")
    snap2 = svc.advance("m-1")
    # job still 'running' in store -> mission must NOT claim cancelled
    assert snap2["state"] == "running"
    a = snap2["tasks"][0]
    assert a["state"] == "running"
    svc.close(); svc2.close()


def test_snapshot_actor_is_structured(tmp_path):
    """08.1a: snapshot actor comes from context_json (dict), not the
    str(context.actor) TEXT column — ownership checks must see
    {'user_id': ...}, not a repr string."""
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx())
    snap = svc.status("m-1")
    assert snap["actor"] == {"user_id": "u-1"}
    svc.close()


def test_start_owner_enforcement_on_resume(tmp_path):
    """08.1a: reusing another user's mission_id cannot advance it."""
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx(), owner_user_id="u-1")
    with pytest.raises(PermissionError):
        svc.start([TaskNode(id="a")], _ctx(), owner_user_id="u-2")
    # owner CAN resume
    snap = svc.start([TaskNode(id="a")], _ctx(), owner_user_id="u-1")
    assert snap["mission_id"] == "m-1"
    # admin path (None) bypasses
    snap2 = svc.start([TaskNode(id="a")], _ctx(), owner_user_id=None)
    assert snap2["mission_id"] == "m-1"
    svc.close()


# ------------------------------------------------- P0.9 orchestration

from rama_server.v5.execution.orchestration import (
    OrchestrationContext, OrchestrationDecision, FollowUpTask)


class _ScriptedEvaluator:
    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.seen = []

    def evaluate(self, ctx: OrchestrationContext):
        self.seen.append(ctx)
        return self.decisions.pop(0)


def _orch():
    return {"objective": "research topic X",
            "completion_criteria": ["find evidence", "synthesize"],
            "max_rounds": 3, "max_tasks_per_round": 2,
            "max_total_tasks": 6}


def _svc_orch(tmp_path, evaluator, mid="m-orch", resolver=None,
              reviewer=None):
    rt = _FakeRuntime()
    svc = MissionExecutionService(
        tmp_path / "missions.sqlite3", rt, evaluator=evaluator,
        agent_resolver=resolver or (lambda t: f"agent-{t}"),
        handoff_reviewer=reviewer)
    return svc, rt


def test_orchestration_continue_then_complete(tmp_path):
    ev = _ScriptedEvaluator([
        OrchestrationDecision(
            verdict="continue",
            follow_ups=(FollowUpTask(id="t2", objective="dig deeper",
                                     dependencies=("a",)),)),
        OrchestrationDecision(verdict="complete", synthesis="final answer",
                              unresolved_criteria=()),
    ])
    svc, rt = _svc_orch(tmp_path, ev)
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    # advance 1: a succeeds -> all terminal -> eval -> continue -> t2 dispatched
    s1 = svc.advance("m-orch")
    assert len(rt.submitted) == 2
    t2 = [t for t in s1["tasks"] if t["task_id"] == "t2"][0]
    assert t2["job_id"] is not None
    # t2 succeeds -> eval round 2 -> complete
    rt.succeed(t2["job_id"])
    s2 = svc.advance("m-orch")
    assert s2["state"] == "succeeded"
    assert s2["orchestration"]["status"] == "completed"
    assert s2["orchestration"]["final_result"]["answer"] == "final answer"
    svc.close()


def test_orchestration_blocked_is_honest(tmp_path):
    ev = _ScriptedEvaluator([
        OrchestrationDecision(verdict="blocked", reason="no capability")])
    svc, rt = _svc_orch(tmp_path, ev)
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    s = svc.advance("m-orch")
    assert s["state"] == "blocked"
    assert s["orchestration"]["final_result"]["reason"] == "no capability"
    svc.close()


def test_orchestration_bounds_stop_honestly(tmp_path):
    # evaluator always says continue -> max_rounds=1 in config
    ev = _ScriptedEvaluator([
        OrchestrationDecision(
            verdict="continue",
            follow_ups=(FollowUpTask(id="t2", objective="more"),))])
    svc, rt = _svc_orch(tmp_path, ev)
    orch = _orch(); orch["max_rounds"] = 0  # no rounds allowed beyond initial
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=orch)
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    s = svc.advance("m-orch")
    assert s["state"] == "failed"
    assert "bounds" in s["orchestration"]["final_result"]["reason"]
    assert len(rt.submitted) == 1  # no follow-up dispatched
    svc.close()


def test_orchestration_invalid_followup_fails(tmp_path):
    ev = _ScriptedEvaluator([
        OrchestrationDecision(
            verdict="continue",
            follow_ups=(FollowUpTask(id="a", objective="dup id"),))])  # 'a' exists
    svc, rt = _svc_orch(tmp_path, ev)
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    s = svc.advance("m-orch")
    assert s["state"] == "failed"
    assert "invalid follow-up" in s["orchestration"]["final_result"]["reason"]
    svc.close()


def test_orchestration_restart_resumes_round(tmp_path):
    path = tmp_path / "missions.sqlite3"
    ev = _ScriptedEvaluator([
        OrchestrationDecision(
            verdict="continue",
            follow_ups=(FollowUpTask(id="t2", objective="more"),)),
        OrchestrationDecision(verdict="complete", synthesis="done")])
    rt = _FakeRuntime()
    svc1 = MissionExecutionService(
        path, rt, evaluator=ev, agent_resolver=lambda t: f"agent-{t}")
    svc1.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc1.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    svc1.advance("m-orch")
    svc1.close()
    # reconstruct — round/follow-ups persisted, no duplicate eval/dispatch
    svc2 = MissionExecutionService(
        path, rt, evaluator=ev, agent_resolver=lambda t: f"agent-{t}")
    s = svc2.advance("m-orch")
    assert len(rt.submitted) == 2  # a + t2, no dupes
    t2 = [t for t in s["tasks"] if t["task_id"] == "t2"][0]
    rt.succeed(t2["job_id"])
    s2 = svc2.advance("m-orch")
    assert s2["state"] == "succeeded"
    svc2.close()


def test_orchestration_cancel_blocks_next_round(tmp_path):
    ev = _ScriptedEvaluator([
        OrchestrationDecision(
            verdict="continue",
            follow_ups=(FollowUpTask(id="t2", objective="more"),))])
    svc, rt = _svc_orch(tmp_path, ev)
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    svc.cancel("m-orch")
    s = svc.advance("m-orch")
    # cancelled -> no eval, no follow-up dispatch
    assert len(rt.submitted) == 1
    assert ev.seen == []
    svc.close()


# ------------------------------------------------- P0.9.1 real follow-ups


def test_followup_payload_has_agent_id_and_parent(tmp_path):
    """09.1: generated follow-ups carry agent_id (worker contract) and
    parent_task_id=mission_id (inbox correlation); initial tasks too."""
    ev = _ScriptedEvaluator([
        OrchestrationDecision(
            verdict="continue",
            follow_ups=(FollowUpTask(id="t2", objective="more",
                                     agent_type="researcher"),)),
        OrchestrationDecision(verdict="complete", synthesis="done")])
    svc, rt = _svc_orch(tmp_path, ev)
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    s1 = svc.advance("m-orch")
    # initial task payload got parent_task_id injected at submit time
    a_sub = [s for s in rt.submitted if s.node.id == "a"][0]
    assert a_sub.node.payload.get("parent_task_id") == "m-orch"
    t2_sub = [s for s in rt.submitted if s.node.id == "t2"][0]
    assert t2_sub.node.payload["agent_id"] == "agent-researcher"
    assert t2_sub.node.payload["parent_task_id"] == "m-orch"
    svc.close()


def test_unknown_agent_type_fails_honestly(tmp_path):
    def _bad_resolver(t):
        raise KeyError(f"no agent for {t}")
    ev = _ScriptedEvaluator([
        OrchestrationDecision(
            verdict="continue",
            follow_ups=(FollowUpTask(id="t2", objective="x",
                                     agent_type="nonexistent"),))])
    svc, rt = _svc_orch(tmp_path, ev, resolver=_bad_resolver)
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    s = svc.advance("m-orch")
    assert s["state"] == "failed"
    assert "agent resolution failed" in \
        s["orchestration"]["final_result"]["reason"]
    assert len(rt.submitted) == 1  # nothing dispatched
    svc.close()


def test_cyclic_followup_graph_rejected(tmp_path):
    ev = _ScriptedEvaluator([
        OrchestrationDecision(
            verdict="continue",
            follow_ups=(
                FollowUpTask(id="t2", objective="x", dependencies=("t3",)),
                FollowUpTask(id="t3", objective="y", dependencies=("t2",)),
            ))])
    svc, rt = _svc_orch(tmp_path, ev)
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    s = svc.advance("m-orch")
    assert s["state"] == "failed"
    assert "invalid follow-up graph" in \
        s["orchestration"]["final_result"]["reason"]
    assert len(rt.submitted) == 1
    svc.close()


def test_evaluator_receives_validated_handoffs(tmp_path):
    seen = []

    class _Ev:
        def evaluate(self, ctx):
            seen.append(ctx)
            if len(seen) == 1:
                return OrchestrationDecision(
                    verdict="continue",
                    follow_ups=(FollowUpTask(id="t2", objective="more"),))
            return OrchestrationDecision(verdict="complete",
                                         synthesis="done")

    reviewer_calls = []

    def _reviewer(mid):
        reviewer_calls.append(mid)
        return [{"handoff_id": "ho-1", "verdict": "accepted",
                 "content": {"summary": "validated child result"}}]

    svc, rt = _svc_orch(tmp_path, _Ev(), reviewer=_reviewer)
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    svc.advance("m-orch")
    # reviewer invoked with mission_id as parent correlation
    assert reviewer_calls == ["m-orch"]
    # handoff content reached the evaluator context
    assert seen[0].handoff_results[0]["content"]["summary"] == \
        "validated child result"
    svc.close()


# ------------------------------------------------- P0.9.2 corrections


def test_parent_task_id_is_mission_owned(tmp_path):
    """09.2: a node payload trying to set its own parent_task_id is
    overridden by the server-side mission id."""
    svc, rt = _svc(tmp_path)
    node = TaskNode(id="a", payload={"parent_task_id": "evil-parent"})
    svc.start([node], _ctx())
    sub = rt.submitted[0]
    assert sub.node.payload["parent_task_id"] == "m-1"
    svc.close()


def test_reviewer_failure_is_fail_closed(tmp_path):
    """09.2: reviewer exception -> honest failed orchestration, evaluator
    NEVER called with an empty handoff list."""
    class _Ev:
        def __init__(self):
            self.calls = 0
        def evaluate(self, ctx):
            self.calls += 1
            return OrchestrationDecision(verdict="complete",
                                         synthesis="should not happen")
    ev = _Ev()

    def _bad_reviewer(mid):
        raise RuntimeError("handoff store corrupted")

    svc, rt = _svc_orch(tmp_path, ev, reviewer=_bad_reviewer)
    svc.start([TaskNode(id="a")], _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    rt.succeed(snap["tasks"][0]["job_id"])
    s = svc.advance("m-orch")
    assert s["state"] == "failed"
    assert "handoff review failed" in \
        s["orchestration"]["final_result"]["reason"]
    assert ev.calls == 0  # evaluator never ran
    svc.close()


def test_real_adapter_payload_passes_worker_parser(tmp_path):
    """09.2: MissionExecutionService -> SydneyJobAdapter -> JobStore ->
    parse_job_payload — the REAL serialization/parse boundary."""
    from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
    from rama_server.v5.execution.job_adapter import SydneyJobAdapter
    from rama_server.v5.execution.task_handler import parse_job_payload

    store = JobStore(tmp_path / "jobs.sqlite3")
    rt = SydneyJobAdapter(store)
    svc = MissionExecutionService(tmp_path / "m.sqlite3", rt,
                                  evaluator=_ScriptedEvaluator([
                                      OrchestrationDecision(
                                          verdict="continue",
                                          follow_ups=(FollowUpTask(
                                              id="t2", objective="dig",
                                              agent_type="researcher"),)),
                                      OrchestrationDecision(
                                          verdict="complete",
                                          synthesis="done")]),
                                  agent_resolver=lambda t: "agent-researcher")
    svc.start([TaskNode(id="a", kind="agent.task",
                        payload={"agent_id": "agent-a",
                                 "objective": "start"})],
              _ctx("m-orch"), orchestration=_orch())
    snap = svc.status("m-orch")
    jid_a = snap["tasks"][0]["job_id"]
    detail = store.detail(jid_a)
    parsed = parse_job_payload(detail["payload"])
    assert parsed["agent_id"] == "agent-a"
    assert parsed["parent_task_id"] == "m-orch"
    # run a through the REAL store lifecycle the workers use:
    # claim (queued->running) then complete (running->succeeded)
    claimed = store.claim("test-worker")
    assert claimed is not None and claimed.job_id == jid_a
    assert store.complete(jid_a, {"status": "succeeded"})
    svc.advance("m-orch")
    snap2 = svc.status("m-orch")
    t2 = [t for t in snap2["tasks"] if t["task_id"] == "t2"][0]
    assert t2["job_id"] is not None
    detail2 = store.detail(t2["job_id"])
    parsed2 = parse_job_payload(detail2["payload"])
    assert parsed2["agent_id"] == "agent-researcher"
    assert parsed2["objective"] == "dig"
    assert parsed2["parent_task_id"] == "m-orch"
    assert parsed2["task_id"] == "t2"
    svc.close(); store.close()


# ------------------------------------------------- P0.10/10.1 driver


def test_driver_actually_advances_in_background(tmp_path):
    """10.1: the real thread calls advance() — no manual test-side call."""
    import threading
    from rama_server.v5.execution.mission_service import MissionProgressDriver
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx("m-1"))
    # complete the job so the next advance terminates the mission
    snap = svc.status("m-1")
    rt.succeed(snap["tasks"][0]["job_id"])
    progressed = threading.Event()
    orig = svc.advance
    def _spy(mid):
        out = orig(mid)
        progressed.set()
        return out
    svc.advance = _spy
    driver = MissionProgressDriver(svc, interval=0.05)
    driver.start()
    try:
        assert progressed.wait(timeout=5), "driver never advanced"
        assert svc.status("m-1")["state"] == "succeeded"
    finally:
        driver.stop()
    assert not driver.running
    svc.close()


def test_driver_restart_and_no_duplicate_threads(tmp_path):
    from rama_server.v5.execution.mission_service import MissionProgressDriver
    svc, _ = _svc(tmp_path)
    d = MissionProgressDriver(svc, interval=0.05)
    d.start(); d.start()  # idempotent
    t1 = d._thread
    d.stop()
    assert not d.running
    d.start()  # restart works (stop event reset)
    t2 = d._thread
    assert t2 is not None and t2.is_alive() and t2 is not t1
    d.stop()
    svc.close()


def test_driver_bad_interval_rejected(tmp_path):
    from rama_server.v5.execution.mission_service import MissionProgressDriver
    svc, _ = _svc(tmp_path)
    for bad in (0, -1, None):
        with pytest.raises(ValueError):
            MissionProgressDriver(svc, interval=bad)
    svc.close()


def test_driver_one_bad_mission_does_not_block_others(tmp_path):
    from rama_server.v5.execution.mission_service import MissionProgressDriver
    svc, rt = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx("m-bad"))
    svc.start([TaskNode(id="b")], _ctx("m-good"))
    # break m-bad's advance by closing its store? simpler: monkeypatch
    orig = svc.advance
    def _flaky(mid):
        if mid == "m-bad":
            raise RuntimeError("boom")
        return orig(mid)
    svc.advance = _flaky
    n = MissionProgressDriver(svc, interval=0.05).sweep_once()
    assert n == 2  # both attempted despite m-bad raising
    svc.close()


# ------------------------------------------------- P0.10.2 stop safety


def test_stop_during_sweep_blocks_next_mission(tmp_path):
    """10.2: stop requested mid-sweep -> in-flight advance finishes, next
    mission is NOT advanced."""
    import threading
    from rama_server.v5.execution.mission_service import MissionProgressDriver
    svc, _ = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx("m-1"))
    svc.start([TaskNode(id="b")], _ctx("m-2"))
    d = MissionProgressDriver(svc, interval=0.05)
    advanced = []
    orig = svc.advance
    first_done = threading.Event()
    def _spy(mid):
        out = orig(mid)
        advanced.append(mid)
        if len(advanced) == 1:
            d._stop.set()          # request stop during first advance
            first_done.set()
        return out
    svc.advance = _spy
    n = d.sweep_once()
    assert first_done.is_set()
    assert advanced == ["m-1"]     # m-2 never started
    assert n == 1
    svc.close()


def test_stop_timeout_keeps_thread_ref_and_blocks_dup(tmp_path):
    """10.2: timed-out stop keeps the live reference; start() won't
    spawn a duplicate while it runs; after exit, start works."""
    import threading
    import time
    from rama_server.v5.execution.mission_service import MissionProgressDriver
    svc, _ = _svc(tmp_path)
    svc.start([TaskNode(id="a")], _ctx("m-1"))
    svc.start([TaskNode(id="b")], _ctx("m-2"))
    release = threading.Event()
    d = MissionProgressDriver(svc, interval=0.02)
    # make advance block so join times out
    def _slow(mid):
        release.wait(timeout=5)
    svc.advance = _slow
    d.start()
    time.sleep(0.2)                 # let thread enter sweep"
    assert d.stop(timeout=0.05) is False   # still alive -> False
    assert d._thread is not None and d._thread.is_alive()
    d.start()                       # must NOT create a second thread
    assert d._thread.is_alive()
    release.set()
    time.sleep(0.2)
    assert d.stop(timeout=2) is True
    d.start()                       # restart after real exit
    assert d.running
    d.stop()
    svc.close()
