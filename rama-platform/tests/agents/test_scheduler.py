"""Agent scheduler tests — caps, priority, backpressure, fairness, budgets."""
from __future__ import annotations

import pytest

from rama_server.v5.agents.catalog import CatalogService
from rama_server.v5.agents.default_profiles import DEFAULT_PROFILES
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.agents.scheduler import (
    AgentScheduler,
    MissionBudget,
    ScheduleRequest,
    TokenBucket,
    UnknownTaskError,
)


def req(task_id, agent_id="a1", mission_id="m1", **kw):
    return ScheduleRequest(task_id=task_id, agent_id=agent_id,
                           mission_id=mission_id, **kw)


def make_clock(start: float = 1000.0):
    now = [start]
    return now, lambda: now[0]


def profile(agent_type="bot", version="1", max_parallel=1, **kw):
    return AgentProfile(agent_type=agent_type, version=version,
                        max_parallel_tasks=max_parallel, **kw)


# ------------------------------------------------------------- validation --

def test_request_validation():
    with pytest.raises(ValueError):
        req("", agent_id="a")
    with pytest.raises(ValueError):
        req("t1", agent_id="  ")
    with pytest.raises(ValueError):
        req("t1", agent_id="a", estimated_cost=-1)
    with pytest.raises(ValueError):
        req("t1", agent_id="a", deadline="soon")


def test_scheduler_config_validation():
    with pytest.raises(ValueError):
        AgentScheduler(max_concurrent_runs=0)
    with pytest.raises(ValueError):
        AgentScheduler(max_queue_size=-1)
    with pytest.raises(ValueError):
        AgentScheduler(aging_boost=-1)
    with pytest.raises(ValueError):
        MissionBudget(max_tasks=0)
    with pytest.raises(ValueError):
        MissionBudget(max_cost=-0.5)
    with pytest.raises(ValueError):
        TokenBucket(rate_per_second=1, burst=0)


# ------------------------------------------------------- global semaphore --

def test_global_semaphore_caps_dispatch():
    sched = AgentScheduler(max_concurrent_runs=2)
    r1 = sched.submit(req("t1", agent_id="a1"))
    r2 = sched.submit(req("t2", agent_id="a2"))
    r3 = sched.submit(req("t3", agent_id="a3"))
    assert r1.status == r2.status == "dispatched"
    assert r3.status == "queued"
    assert sched.running == ("t1", "t2")
    assert sched.queued == ("t3",)
    assert sched.snapshot()["free_slots"] == 0


def test_release_frees_slot_and_promotes():
    sched = AgentScheduler(max_concurrent_runs=1)
    sched.submit(req("t1"))
    sched.submit(req("t2"))
    assert sched.queued == ("t2",)
    receipt = sched.release("t1", actual_cost=0.5)
    assert receipt.actual_cost == 0.5
    assert sched.running == ("t2",)
    assert sched.queued == ()


def test_release_unknown_raises():
    sched = AgentScheduler()
    with pytest.raises(UnknownTaskError):
        sched.release("nope")
    sched.submit(req("t1"))  # dispatched, not queued
    # queued task cannot be released
    sched2 = AgentScheduler(max_concurrent_runs=1)
    sched2.submit(req("x1"))
    sched2.submit(req("x2"))
    with pytest.raises(UnknownTaskError):
        sched2.release("x2")


# ------------------------------------------------------------ per-agent --

def test_per_agent_cap_via_profile_for():
    caps = {"slow": profile(max_parallel=2), "fast": profile(max_parallel=1)}
    sched = AgentScheduler(max_concurrent_runs=10,
                           profile_for=lambda aid: caps.get(aid))
    assert sched.submit(req("t1", agent_id="slow")).status == "dispatched"
    assert sched.submit(req("t2", agent_id="slow")).status == "dispatched"
    # third task for 'slow' queues despite free global slots
    r3 = sched.submit(req("t3", agent_id="slow"))
    assert r3.status == "queued"
    # 'fast' still dispatches — per-agent caps are independent
    assert sched.submit(req("t4", agent_id="fast")).status == "dispatched"
    assert sched.loads() == {"slow": 2, "fast": 1}


def test_per_agent_cap_via_catalog():
    catalog = CatalogService(profile_sources=[DEFAULT_PROFILES])
    catalog.register_agent_type("res1", "researcher")   # max_parallel=2
    catalog.register_agent_type("eng1", "engineering")  # max_parallel=1
    sched = AgentScheduler(max_concurrent_runs=10, catalog=catalog)
    assert sched.agent_cap("res1") == 2
    assert sched.agent_cap("eng1") == 1
    assert sched.submit(req("t1", agent_id="eng1")).status == "dispatched"
    assert sched.submit(req("t2", agent_id="eng1")).status == "queued"
    assert sched.submit(req("t3", agent_id="res1")).status == "dispatched"
    assert sched.submit(req("t4", agent_id="res1")).status == "dispatched"
    assert sched.submit(req("t5", agent_id="res1")).status == "queued"
    # loads() feeds catalog.candidates()
    candidates = catalog.candidates(loads=sched.loads())
    loads = {c.agent_id: c.current_load for c in candidates}
    assert loads["eng1"] == 1 and loads["res1"] == 2


def test_unknown_agent_gets_default_cap():
    sched = AgentScheduler(max_concurrent_runs=5, default_agent_cap=1)
    assert sched.submit(req("t1", agent_id="ghost")).status == "dispatched"
    assert sched.submit(req("t2", agent_id="ghost")).status == "queued"
    assert sched.agent_cap("ghost") == 1


def test_max_parallel_for_dispatch_run():
    sched = AgentScheduler(max_concurrent_runs=3,
                           profile_for=lambda aid: profile(max_parallel=2))
    assert sched.max_parallel_for("a1") == 2
    sched.submit(req("t1"))
    sched.submit(req("t2", agent_id="a2"))
    sched.submit(req("t3", agent_id="a3"))  # saturates global=3? no: caps
    # a1 has 1 running (cap 2), global free = 2 → min(2, 3-? )
    # running: t1(a1), t2(a2 cap2→1 used), t3(a3) → 3 running, free=0
    assert sched.max_parallel_for("a1") == 0


# ------------------------------------------------------------ priority ----

def test_criticality_beats_fifo():
    sched = AgentScheduler(max_concurrent_runs=1)
    sched.submit(req("low1", criticality="low"))
    sched.submit(req("norm1", criticality="normal"))
    sched.submit(req("high1", criticality="high"))
    assert sched.running == ("low1",)
    sched.release("low1")
    # 'high' jumps ahead of 'normal' despite later enqueue
    assert sched.running == ("high1",)
    sched.release("high1")
    assert sched.running == ("norm1",)


def test_int_criticality_and_custom_ranks():
    sched = AgentScheduler(max_concurrent_runs=1,
                           criticality_ranks={"urgent": 10})
    sched.submit(req("a", criticality=5))
    sched.submit(req("b", criticality="urgent"))
    sched.submit(req("c", criticality="low"))
    sched.release("a")
    assert sched.running == ("b",)   # rank 10 > int 5 > low 0
    sched.release("b")
    assert sched.running == ("c",)


def test_deadline_breaks_ties_before_fifo():
    now, clock = make_clock()
    sched = AgentScheduler(max_concurrent_runs=1, clock=clock)
    sched.submit(req("late", criticality="normal", deadline=now[0] + 100))
    sched.submit(req("early", criticality="normal", deadline=now[0] + 10))
    sched.submit(req("none", criticality="normal"))  # no deadline → last
    assert sched.running == ("late",)
    sched.release("late")
    assert sched.running == ("early",)
    sched.release("early")
    assert sched.running == ("none",)


def test_deadline_never_beats_criticality():
    sched = AgentScheduler(max_concurrent_runs=1)
    sched.submit(req("crit_late", criticality="critical", deadline=10**9))
    sched.submit(req("norm_early", criticality="normal", deadline=0))
    sched.release("crit_late")
    # deadline only orders WITHIN a criticality band
    assert sched.running == ("norm_early",)


def test_fifo_within_same_priority():
    sched = AgentScheduler(max_concurrent_runs=1)
    sched.submit(req("first"))
    sched.submit(req("second"))
    sched.submit(req("third"))
    sched.release("first")
    assert sched.running == ("second",)


def test_unknown_criticality_rejected_loudly():
    sched = AgentScheduler()
    with pytest.raises(ValueError):
        sched.submit(req("t", criticality="bogus"))


# --------------------------------------------------------- starvation -----

def test_aging_promotes_starved_low_priority():
    now, clock = make_clock()
    sched = AgentScheduler(max_concurrent_runs=1, clock=clock,
                           aging_interval_seconds=10, aging_boost=1,
                           aging_max_boost=10)
    sched.submit(req("a0", criticality="normal"))
    sched.submit(req("low", criticality="low"))      # queued behind a0
    sched.submit(req("n1", criticality="normal"))    # queued behind a0
    sched.release("a0")
    # 'normal' (rank 1) beats fresh 'low' (rank 0)
    assert sched.running == ("n1",)
    assert sched.queued == ("low",)
    now[0] += 25  # low waited 25s → +2 boost → effective rank 2 > normal 1
    sched.submit(req("n2", criticality="normal"))
    sched.release("n1")
    # aged 'low' now beats the freshly queued 'normal'
    assert sched.running == ("low",)
    assert sched.queued == ("n2",)


def test_aging_disabled_when_interval_zero():
    now, clock = make_clock()
    sched = AgentScheduler(max_concurrent_runs=1, clock=clock,
                           aging_interval_seconds=0)
    sched.submit(req("a0"))
    sched.submit(req("low", criticality="low"))
    sched.submit(req("norm", criticality="normal"))
    sched.release("a0")
    assert sched.running == ("norm",)   # low loses while normal waits
    now[0] += 10_000                     # no aging → low still rank 0
    sched.submit(req("norm2", criticality="normal"))
    sched.release("norm")
    assert sched.running == ("norm2",)
    sched.release("norm2")
    assert sched.running == ("low",)


# ------------------------------------------------------------- fairness ---

def test_round_robin_across_missions():
    sched = AgentScheduler(max_concurrent_runs=1)
    # mission A floods the queue; B and C each have one equal-priority task
    for i in range(4):
        sched.submit(req(f"a{i}", agent_id=f"ag{i}", mission_id="A"))
    sched.submit(req("b0", agent_id="agb", mission_id="B"))
    sched.submit(req("c0", agent_id="agc", mission_id="C"))
    assert sched.running == ("a0",)
    # A already consumed the first slot (a0) before others queued, so the
    # never-served missions B and C go next; A's backlog drains last.
    expected = ["b0", "c0", "a1", "a2", "a3"]
    for tid in expected:
        sched.release(sched.running[0])
        assert sched.running == (tid,), (tid, sched.running)
    assert sched.snapshot()["queued"] == 0


def test_fairness_only_within_same_priority_band():
    sched = AgentScheduler(max_concurrent_runs=1)
    sched.submit(req("a_low", agent_id="aa", mission_id="A", criticality="low"))
    sched.submit(req("b_high", agent_id="ab", mission_id="B", criticality="high"))
    sched.submit(req("a_high", agent_id="aa", mission_id="A", criticality="high"))
    sched.release("a_low")
    # both high items: B never served vs A served once → B wins despite FIFO
    assert sched.running == ("b_high",)


# --------------------------------------------------------- backpressure ---

def test_queue_full_rejects():
    sched = AgentScheduler(max_concurrent_runs=1, max_queue_size=2)
    sched.submit(req("run"))
    assert sched.submit(req("q1")).status == "queued"
    assert sched.submit(req("q2")).status == "queued"
    r = sched.submit(req("q3"))
    assert r.status == "rejected" and r.reason == "queue_full"
    sched.release("run")
    # slot freed → q1 dispatches; queue now holds only q2 → q4 admitted
    assert sched.submit(req("q4")).status == "queued"
    # q1 is now running → resubmitting it is a duplicate
    assert sched.submit(req("q1")).reason == "duplicate_task"


def test_duplicate_task_rejected():
    sched = AgentScheduler(max_concurrent_runs=2)
    assert sched.submit(req("dup")).status == "dispatched"
    r = sched.submit(req("dup", agent_id="other"))
    assert r.status == "rejected" and r.reason == "duplicate_task"
    # also duplicates against QUEUED items
    sched2 = AgentScheduler(max_concurrent_runs=1)
    sched2.submit(req("r1"))
    sched2.submit(req("qd"))
    r2 = sched2.submit(req("qd", agent_id="x"))
    assert r2.reason == "duplicate_task"


def test_cancel_queued_and_running():
    sched = AgentScheduler(max_concurrent_runs=1)
    sched.submit(req("run"))
    sched.submit(req("wait"))
    assert sched.cancel("wait") is True
    assert sched.queued == ()
    assert sched.cancel("run") is False      # running cannot be recalled
    with pytest.raises(UnknownTaskError):
        sched.cancel("ghost")
    sched.release("run")
    assert sched.snapshot()["queued"] == 0


# -------------------------------------------------------- mission budget --

def test_mission_max_tasks_budget():
    sched = AgentScheduler(
        max_concurrent_runs=10,
        mission_budgets={"m1": MissionBudget(max_tasks=2)},
        profile_for=lambda aid: profile(max_parallel=10),
    )
    assert sched.submit(req("t1", mission_id="m1")).status == "dispatched"
    assert sched.submit(req("t2", mission_id="m1")).status == "dispatched"
    r = sched.submit(req("t3", mission_id="m1"))
    assert r.status == "rejected" and r.reason == "mission_task_budget"
    # other missions unaffected
    assert sched.submit(req("t4", mission_id="m2")).status == "dispatched"
    # releasing frees budget
    sched.release("t1")
    assert sched.submit(req("t5", mission_id="m1")).status in ("dispatched", "queued")


def test_mission_max_cost_budget():
    sched = AgentScheduler(
        max_concurrent_runs=2,
        mission_budgets={"m1": MissionBudget(max_cost=1.0)},
        profile_for=lambda aid: profile(max_parallel=10),
    )
    assert sched.submit(req("t1", mission_id="m1", estimated_cost=0.6)).status == "dispatched"
    # 0.6 spent-committed + 0.6 > 1.0 → reject
    r = sched.submit(req("t2", mission_id="m1", estimated_cost=0.6))
    assert r.status == "rejected" and r.reason == "mission_cost_budget"
    # smaller estimate fits the remaining 0.4
    assert sched.submit(req("t3", mission_id="m1", estimated_cost=0.4)).status == "dispatched"
    # actual spend reconciles: release t1 at 0.7 actual → spent 0.7,
    # committed = 0.7 + 0.4(t3 running) = 1.1 > 1.0 → new submits rejected
    sched.release("t1", actual_cost=0.7)
    r2 = sched.submit(req("t4", mission_id="m1", estimated_cost=0.01))
    assert r2.status == "rejected" and r2.reason == "mission_cost_budget"


def test_mission_budget_dict_coercion_and_snapshot():
    sched = AgentScheduler(
        mission_budgets={"m1": {"max_tasks": 3, "max_cost": 5.0}},
    )
    sched.submit(req("t1", mission_id="m1", estimated_cost=1.5))
    snap = sched.snapshot()
    m = snap["missions"]["m1"]
    assert m["max_tasks"] == 3 and m["max_cost"] == 5.0
    assert m["admitted"] == 1 and m["running"] == 1
    sched.release("t1", actual_cost=2.0)
    snap = sched.snapshot()
    assert snap["missions"]["m1"]["spent_cost"] == pytest.approx(2.0)


# --------------------------------------------------------- rate limits ----

def test_provider_token_bucket_gates_dispatch():
    now, clock = make_clock()
    bucket = TokenBucket(rate_per_second=1.0, burst=1, clock=clock)
    sched = AgentScheduler(max_concurrent_runs=4,
                           profile_for=lambda aid: profile(max_parallel=10),
                           rate_limiters={"openai": bucket}, clock=clock)
    r1 = sched.submit(req("t1", provider="openai"))
    assert r1.status == "dispatched"          # consumed the burst token
    r2 = sched.submit(req("t2", provider="openai"))
    assert r2.status == "queued"              # bucket empty
    # a different provider is unaffected
    assert sched.submit(req("t3", provider="anthropic")).status == "dispatched"
    # no provider → unlimited
    assert sched.submit(req("t4")).status == "dispatched"
    # refill after 1.5s → tick dispatches t2
    now[0] += 1.5
    assert sched.tick() == ("t2",)


def test_token_bucket_refill_and_available():
    now, clock = make_clock()
    b = TokenBucket(rate_per_second=2.0, burst=3, clock=clock)
    assert b.available() == pytest.approx(3.0)
    assert b.try_take(2.0)              # 1 token remains
    assert not b.try_take(2.0)
    assert b.try_take(1.0)              # drains the last token
    assert not b.try_take(0.1)
    now[0] += 1.0                       # +2 tokens, capped at burst 3 → 2 avail
    assert b.available() == pytest.approx(2.0)
    assert b.try_take(2.0)
    assert not b.try_take(0.1)


# ------------------------------------------------------------- misc -------

def test_tick_returns_newly_dispatched():
    sched = AgentScheduler(max_concurrent_runs=1)
    sched.submit(req("t1"))
    sched.submit(req("t2"))
    assert sched.tick() == ()          # nothing new can dispatch
    sched.release("t1")                # auto-promotes t2
    assert sched.running == ("t2",)


def test_submit_accepts_mapping():
    sched = AgentScheduler()
    r = sched.submit({"task_id": "m1", "agent_id": "a", "mission_id": "mm"})
    assert r.status == "dispatched"
    assert sched.running == ("m1",)


def test_snapshot_shape():
    sched = AgentScheduler(max_concurrent_runs=2)
    sched.submit(req("t1"))
    sched.submit(req("t2", agent_id="a2", mission_id="m2"))
    sched.submit(req("t3", agent_id="a3", mission_id="m2"))
    snap = sched.snapshot()
    assert snap["schema_version"] == "v5.agents.scheduler/1"
    assert snap["running"] == 2 and snap["queued"] == 1
    assert snap["free_slots"] == 0
    assert snap["per_agent_loads"] == {"a1": 1, "a2": 1}
    assert snap["missions"]["m2"]["admitted"] == 2
    assert snap["queued_task_ids"] == ["t3"]


def test_aged_item_capped_boost_still_loses_to_higher_crit():
    now, clock = make_clock()
    sched = AgentScheduler(max_concurrent_runs=1, clock=clock,
                           aging_interval_seconds=5, aging_boost=1,
                           aging_max_boost=1)
    sched.submit(req("blocker", criticality="normal"))
    sched.submit(req("old_low", criticality="low"))   # queued, rank 0
    sched.submit(req("hi", criticality="high"))       # queued, rank 2
    sched.release("blocker")
    assert sched.running == ("hi",)          # crit 2 > low 0
    now[0] += 1000                            # uncapped would be +200 ranks
    sched.submit(req("hi2", criticality="high"))
    sched.release("hi")
    # boost capped at +1 → old_low effective rank 1 < high rank 2
    assert sched.running == ("hi2",)
    assert "old_low" in sched.queued
    sched.release("hi2")
    assert sched.running == ("old_low",)      # eventually dispatches

@pytest.mark.parametrize("kwargs", [
    {"deadline": float("nan")},
    {"deadline": float("inf")},
    {"estimated_cost": float("nan")},
    {"estimated_cost": float("inf")},
])
def test_request_rejects_non_finite_deadlines_and_costs(kwargs):
    with pytest.raises(ValueError):
        req("invalid", **kwargs)


@pytest.mark.parametrize("kwargs", [
    {"max_cost": float("nan")},
    {"max_cost": float("inf")},
])
def test_mission_budget_rejects_non_finite_cost(kwargs):
    with pytest.raises(ValueError):
        MissionBudget(**kwargs)


@pytest.mark.parametrize("rate,burst", [
    (float("nan"), 1),
    (1, float("inf")),
    (float("inf"), 1),
])
def test_token_bucket_rejects_non_finite_configuration(rate, burst):
    with pytest.raises(ValueError):
        TokenBucket(rate_per_second=rate, burst=burst)
