"""Delegation contract tests — least-privilege narrowing, denial reasons."""
from __future__ import annotations

import pytest

from rama_server.v5.agents.delegation import (
    DelegationAuthority,
    DelegationDenied,
    DelegationRequest,
    validate_delegation,
)
from rama_server.v5.contracts import TaskBudget


def parent(**kw) -> DelegationAuthority:
    base = dict(
        agent_id="parent-1",
        agent_type="orchestrator",
        capabilities={"plan", "summarize", "verify"},
        tool_ids={"search", "read", "write"},
        domains={"legal", "finance"},
        max_delegation_depth=2,
        max_child_agents=4,
        budget=TaskBudget(max_steps=100, max_duration_seconds=3600,
                          max_cost=5.0),
    )
    base.update(kw)
    return DelegationAuthority(**base)


def request(**kw) -> DelegationRequest:
    base = dict(
        child_agent_id="child-1",
        child_agent_type="researcher",
        capabilities={"summarize"},
        tool_ids={"search"},
        domains={"legal"},
        max_delegation_depth=1,
        max_child_agents=2,
        budget=TaskBudget(max_steps=40, max_duration_seconds=1800,
                          max_cost=2.0),
    )
    base.update(kw)
    return DelegationRequest(**base)


def test_valid_delegation_returns_child_authority():
    child = validate_delegation(parent(), request())
    assert child.agent_id == "child-1"
    assert child.agent_type == "researcher"
    assert child.capabilities == frozenset({"summarize"})
    assert child.tool_ids == frozenset({"search"})
    assert child.domains == frozenset({"legal"})
    assert child.max_delegation_depth == 1
    assert child.max_child_agents == 2
    assert child.budget.max_steps == 40


def test_empty_envelope_is_valid_subset():
    child = validate_delegation(
        parent(),
        request(capabilities=set(), tool_ids=set(), domains=set(),
                max_delegation_depth=0, max_child_agents=0,
                budget=TaskBudget(max_steps=10, max_duration_seconds=60,
                                  max_cost=0.5)),
    )
    assert child.capabilities == frozenset()


def test_self_delegation_denied():
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(parent(), request(child_agent_id="parent-1"))
    assert any("self-delegation" in r for r in ei.value.reasons)


def test_capability_escalation_denied():
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(
            parent(), request(capabilities={"summarize", "admin"})
        )
    assert any("capabilities exceed" in r for r in ei.value.reasons)


def test_tool_escalation_denied():
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(
            parent(), request(tool_ids={"search", "shell"})
        )
    assert any("tools exceed" in r for r in ei.value.reasons)


def test_domain_escalation_denied():
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(
            parent(), request(domains={"legal", "medical"})
        )
    assert any("domains exceed" in r for r in ei.value.reasons)


def test_depth_must_strictly_decrease():
    # parent depth 2 → child may declare at most 1
    ok = validate_delegation(
        parent(), request(max_delegation_depth=1)
    )
    assert ok.max_delegation_depth == 1
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(parent(), request(max_delegation_depth=2))
    assert any("delegation depth" in r for r in ei.value.reasons)


def test_leaf_parent_cannot_delegate():
    leaf = parent(max_delegation_depth=0, max_child_agents=0)
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(
            leaf,
            request(max_delegation_depth=0, max_child_agents=0),
        )
    reasons = " ".join(ei.value.reasons)
    assert "depth" in reasons and "quota" in reasons


def test_child_quota_gate():
    tight = parent(max_child_agents=1)
    # child may not itself declare more children than parent has slots
    with pytest.raises(DelegationDenied):
        validate_delegation(tight, request(max_child_agents=2))
    ok = validate_delegation(tight, request(max_child_agents=1))
    assert ok.max_child_agents == 1


def test_budget_cannot_widen():
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(
            parent(),
            request(budget=TaskBudget(max_steps=500)),
        )
    assert any("exceeds parent" in r for r in ei.value.reasons)


def test_budget_unbounded_dimension_denied_under_bounded_parent():
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(
            parent(),
            request(budget=TaskBudget(max_steps=10)),  # duration/cost None
        )
    assert any("unbounded" in r for r in ei.value.reasons)


def test_child_unbounded_budget_denied():
    with pytest.raises(DelegationDenied):
        validate_delegation(parent(), request(budget=None))


def test_unbounded_parent_allows_bounded_child():
    free = parent(budget=None)
    child = validate_delegation(free, request())
    assert child.budget is not None


def test_multiple_violations_all_reported():
    with pytest.raises(DelegationDenied) as ei:
        validate_delegation(
            parent(max_delegation_depth=0),
            request(child_agent_id="parent-1",
                    capabilities={"admin"},
                    max_delegation_depth=5,
                    budget=None),
        )
    reasons = " ".join(ei.value.reasons)
    assert "self-delegation" in reasons
    assert "capabilities exceed" in reasons
    assert "depth" in reasons
    assert "unbounded" in reasons
