"""Agent profile contract tests — validation and versioned identity."""
from __future__ import annotations

import pytest

from rama_server.v5.agents.profiles import AgentProfile


def make_profile(**overrides) -> AgentProfile:
    base = dict(
        agent_type="researcher",
        version="1.0.0",
        capabilities={"summarize", "extract_claims"},
        tool_ids={"search", "read_doc"},
        domains={"legal"},
        max_parallel_tasks=2,
        max_delegation_depth=1,
        max_child_agents=3,
    )
    base.update(overrides)
    return AgentProfile(**base)


def test_minimal_profile_defaults():
    p = AgentProfile(agent_type="analyst", version="0.1")
    assert p.capabilities == frozenset()
    assert p.max_parallel_tasks == 1
    assert p.max_delegation_depth == 0
    assert p.max_child_agents == 0
    assert p.supports_checkpointing is False
    assert p.requires_human_review is False
    assert p.profile_key == "analyst@0.1"


def test_profile_key_includes_version():
    assert make_profile(version="2.0").profile_key == "researcher@2.0"


@pytest.mark.parametrize("bad", ["", "   ", None, 123])
def test_agent_type_required(bad):
    with pytest.raises((ValueError, TypeError)):
        AgentProfile(agent_type=bad, version="1")


@pytest.mark.parametrize("bad", ["", "  ", None])
def test_version_required(bad):
    with pytest.raises((ValueError, TypeError)):
        AgentProfile(agent_type="x", version=bad)


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_parallel_tasks", 0),
        ("max_parallel_tasks", -1),
        ("max_delegation_depth", -1),
        ("max_child_agents", -2),
        ("max_parallel_tasks", True),
    ],
)
def test_numeric_caps_non_negative(field, value):
    with pytest.raises(ValueError):
        make_profile(**{field: value})


def test_string_sets_frozen_and_normalized():
    p = make_profile(capabilities=[" summarize ", "extract_claims", "summarize"])
    assert p.capabilities == frozenset({"summarize", "extract_claims"})
    with pytest.raises(Exception):
        p.capabilities.add("x")  # type: ignore[attr-defined]


def test_blank_entries_rejected():
    with pytest.raises(ValueError):
        make_profile(tool_ids={"search", "  "})


def test_bool_flags_typed():
    with pytest.raises(ValueError):
        make_profile(supports_checkpointing="yes")


def test_covers_subset_semantics():
    parent = make_profile()
    child = make_profile(
        agent_type="researcher",
        capabilities={"summarize"},
        tool_ids={"search"},
        domains={"legal"},
        max_delegation_depth=0,
        max_child_agents=1,
    )
    assert parent.covers(child)
    escalated = make_profile(
        capabilities={"summarize", "delete_everything"},
        max_delegation_depth=1,
        max_child_agents=3,
    )
    assert not parent.covers(escalated)
