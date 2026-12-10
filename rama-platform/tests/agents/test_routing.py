"""Agent routing tests — gates, least-loaded selection, explicit no-route."""
from __future__ import annotations

import pytest

from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.agents.routing import (
    AgentCandidate,
    AgentRequirement,
    select_agent,
)


def profile(**kw) -> AgentProfile:
    base = dict(
        agent_type="worker",
        version="1",
        capabilities={"summarize", "extract"},
        tool_ids={"t1", "t2"},
        domains={"legal", "finance"},
        max_parallel_tasks=2,
        max_delegation_depth=1,
        supports_checkpointing=True,
        supports_cancellation=True,
    )
    base.update(kw)
    return AgentProfile(**base)


def candidate(agent_id: str, load: int = 0, **kw) -> AgentCandidate:
    return AgentCandidate(agent_id=agent_id, profile=profile(**kw),
                          current_load=load)


def req(**kw) -> AgentRequirement:
    base = dict(
        required_capabilities={"summarize"},
        required_tool_ids={"t1"},
        domains={"legal"},
    )
    base.update(kw)
    return AgentRequirement(**base)


def test_selects_eligible_candidate():
    c = candidate("a1")
    d = select_agent(req(), [c])
    assert d.routed and d.selected is c
    assert d.no_route_reason is None


def test_least_loaded_first():
    busy = candidate("busy", load=1, max_parallel_tasks=4)
    idle = candidate("idle", load=0, max_parallel_tasks=4)
    mid = candidate("mid", load=1, max_parallel_tasks=2)  # ratio .5 vs .25
    d = select_agent(req(), [busy, mid, idle])
    assert d.selected is idle


def test_least_loaded_uses_ratio_not_raw_count():
    # raw load 2/4=0.5 vs 1/2=0.5 tie → agent_id tiebreak; use clearer case:
    a = candidate("a", load=1, max_parallel_tasks=4)   # 0.25
    b = candidate("b", load=1, max_parallel_tasks=2)   # 0.50
    d = select_agent(req(), [b, a])
    assert d.selected is a


def test_deterministic_tiebreak_by_agent_id():
    a = candidate("aaa", load=0)
    b = candidate("bbb", load=0)
    d1 = select_agent(req(), [b, a])
    d2 = select_agent(req(), [a, b])
    assert d1.selected is d2.selected is a


def test_at_capacity_rejected_with_reason():
    full = candidate("full", load=2, max_parallel_tasks=2)
    d = select_agent(req(), [full])
    assert not d.routed
    assert d.selected is None
    assert d.no_route_reason
    assert any("capacity" in r for r in d.rejected_reasons["full"])


def test_missing_capability_rejected():
    c = candidate("c1", capabilities={"other"})
    d = select_agent(req(), [c])
    assert not d.routed
    assert any("capabilities" in r for r in d.rejected_reasons["c1"])


def test_missing_tool_rejected():
    c = candidate("c1", tool_ids={"nope"})
    d = select_agent(req(), [c])
    assert not d.routed
    assert any("tools" in r for r in d.rejected_reasons["c1"])


def test_missing_domain_rejected():
    c = candidate("c1", domains={"medical"})
    d = select_agent(req(), [c])
    assert not d.routed
    assert any("domains" in r for r in d.rejected_reasons["c1"])


def test_empty_requirement_domains_matches_any():
    c = candidate("c1", domains={"medical"})
    d = select_agent(req(domains=set()), [c])
    assert d.routed


def test_delegation_depth_gate():
    shallow = candidate("s", max_delegation_depth=0)
    d = select_agent(req(max_delegation_depth=2), [shallow])
    assert not d.routed
    assert any("depth" in r for r in d.rejected_reasons["s"])


def test_checkpointing_gate():
    c = candidate("c1", supports_checkpointing=False)
    d = select_agent(req(requires_checkpointing=True), [c])
    assert not d.routed
    assert any("checkpoint" in r for r in d.rejected_reasons["c1"])


def test_cancellation_gate():
    c = candidate("c1", supports_cancellation=False)
    d = select_agent(req(requires_cancellation=True), [c])
    assert not d.routed
    assert any("cancellation" in r for r in d.rejected_reasons["c1"])


def test_human_review_gate():
    c = candidate("c1", requires_human_review=True)
    d = select_agent(req(allow_requires_human_review=False), [c])
    assert not d.routed
    assert any("human review" in r for r in d.rejected_reasons["c1"])
    # allowed → routes fine
    d2 = select_agent(req(), [c])
    assert d2.routed


def test_no_route_is_explicit_never_silent():
    d = select_agent(req(), [])
    assert d.selected is None
    assert d.no_route_reason == "no candidates supplied"
    assert d.rejected_reasons == {}


def test_partial_pool_reports_all_rejections():
    good = candidate("good")
    bad_cap = candidate("bad_cap", capabilities={"x"})
    bad_load = candidate("bad_load", load=99, max_parallel_tasks=2)
    d = select_agent(req(), [bad_cap, good, bad_load])
    assert d.selected is good
    assert set(d.rejected_reasons) == {"bad_cap", "bad_load"}
    assert d.rejected_reasons["bad_cap"]
    assert d.rejected_reasons["bad_load"]
