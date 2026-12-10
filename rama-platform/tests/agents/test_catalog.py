"""Agent catalog tests — profile sources, registration, candidates."""
from __future__ import annotations

import pytest

from rama_server.v5.agents.catalog import (
    AgentRegistration,
    CatalogService,
    DuplicateAgentError,
    ForbiddenCapabilityError,
    UnknownAgentError,
    UnknownProfileError,
)
from rama_server.v5.agents.default_profiles import (
    DEFAULT_PROFILES,
    ENGINEER,
    FORBIDDEN_CAPABILITIES,
    RESEARCHER,
)
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.agents.routing import (
    AgentRequirement,
    select_agent,
)


def extra_profile(**kw) -> AgentProfile:
    base = dict(
        agent_type="custom",
        version="0.1",
        capabilities={"knowledge.search"},
    )
    base.update(kw)
    return AgentProfile(**base)


# ------------------------------------------------------------- defaults

def test_default_profiles_cover_only_real_v5_capabilities():
    allowed = {
        "research.retrieve",
        "research.synthesize",
        "engineering.inspect",
        "engineering.patch.propose",
        "knowledge.search",
    }
    for profile in DEFAULT_PROFILES:
        assert profile.capabilities <= allowed, profile.profile_key
        assert not (profile.capabilities & FORBIDDEN_CAPABILITIES)
        assert not (profile.tool_ids & FORBIDDEN_CAPABILITIES)


def test_default_profile_keys():
    keys = {p.profile_key for p in DEFAULT_PROFILES}
    assert keys == {
        "researcher@1.0.0",
        "engineering@1.0.0",
        "validator@1.0.0",
        "orchestrator@1.0.0",
    }


def test_engineer_has_no_apply_or_deploy_caps():
    assert "engineering.patch.apply" not in ENGINEER.capabilities
    assert "engineering.merge" not in ENGINEER.capabilities
    assert "engineering.deploy" not in ENGINEER.capabilities
    # patch.propose is present; apply is not.
    assert "engineering.patch.propose" in ENGINEER.capabilities


# ------------------------------------------------------------- catalog

def test_catalog_loads_default_profiles():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    assert len(cat.list_profiles()) == 4
    assert cat.get_profile("researcher@1.0.0") is RESEARCHER


def test_catalog_accepts_callable_source():
    cat = CatalogService(profile_sources=[lambda: iter([extra_profile()])])
    assert cat.get_profile("custom@0.1").agent_type == "custom"


def test_refresh_picks_up_source_changes():
    state = {"profiles": [extra_profile(version="0.1")]}
    cat = CatalogService(profile_sources=[lambda: state["profiles"]])
    assert cat.profile_keys_for("custom") == ("custom@0.1",)
    state["profiles"] = [extra_profile(version="0.2")]
    cat.refresh()
    assert cat.profile_keys_for("custom") == ("custom@0.2",)


def test_forbidden_capability_rejected():
    bad = extra_profile(capabilities={"engineering.patch.apply"})
    with pytest.raises(ForbiddenCapabilityError):
        CatalogService(profile_sources=[[bad]])


def test_duplicate_profile_key_last_source_wins():
    p1 = extra_profile(version="1")
    p2 = extra_profile(version="1", description="v2")
    cat = CatalogService(profile_sources=[[p1], [p2]])
    assert cat.get_profile("custom@1").description == "v2"


def test_get_profile_unknown():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    with pytest.raises(UnknownProfileError):
        cat.get_profile("nope@9")


def test_resolve_by_type_and_version():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    assert cat.resolve("researcher").profile_key == "researcher@1.0.0"
    assert cat.resolve("engineering", "1.0.0").profile_key == (
        "engineering@1.0.0"
    )
    with pytest.raises(UnknownProfileError):
        cat.resolve("ghost")


# ---------------------------------------------------------- registration

def test_register_and_list_agents():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    reg = cat.register_agent("agent-1", "researcher@1.0.0", region="eu")
    assert isinstance(reg, AgentRegistration)
    assert reg.agent_id == "agent-1"
    assert cat.list_agents()[0].agent_id == "agent-1"
    assert cat.get_registration("agent-1").metadata["region"] == "eu"


def test_register_agent_type_convenience():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    reg = cat.register_agent_type("a1", "validator")
    assert reg.profile_key == "validator@1.0.0"


def test_duplicate_agent_rejected():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    cat.register_agent("a1", "researcher@1.0.0")
    with pytest.raises(DuplicateAgentError):
        cat.register_agent("a1", "validator@1.0.0")


def test_register_unknown_profile_rejected():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    with pytest.raises(UnknownProfileError):
        cat.register_agent("a1", "ghost@1")


def test_unregister():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    cat.register_agent("a1", "researcher@1.0.0")
    cat.unregister_agent("a1")
    assert cat.list_agents() == ()
    with pytest.raises(UnknownAgentError):
        cat.get_registration("a1")


# ----------------------------------------------------------- candidates

def test_candidates_include_registered_agents():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    cat.register_agent("r1", "researcher@1.0.0")
    cat.register_agent("e1", "engineering@1.0.0")
    cands = cat.candidates()
    assert {c.agent_id for c in cands} == {"r1", "e1"}
    by_id = {c.agent_id: c for c in cands}
    assert by_id["r1"].profile.agent_type == "researcher"
    assert by_id["e1"].profile.agent_type == "engineering"


def test_candidates_respect_loads():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    cat.register_agent("r1", "researcher@1.0.0")
    cands = cat.candidates(loads={"r1": 2})
    assert cands[0].current_load == 2
    assert cat.candidates()[0].current_load == 0


def test_candidates_skip_unavailable_via_callback():
    down = {"r1"}
    cat = CatalogService(
        profile_sources=[DEFAULT_PROFILES],
        availability=lambda reg: reg.agent_id not in down,
    )
    cat.register_agent("r1", "researcher@1.0.0")
    cat.register_agent("v1", "validator@1.0.0")
    assert [c.agent_id for c in cat.candidates()] == ["v1"]


def test_candidates_feed_select_agent():
    cat = CatalogService(profile_sources=[DEFAULT_PROFILES])
    cat.register_agent("r1", "researcher@1.0.0")
    cat.register_agent("e1", "engineering@1.0.0")
    decision = select_agent(
        AgentRequirement(required_capabilities={"research.retrieve"}),
        cat.candidates(),
    )
    assert decision.routed
    assert decision.selected.agent_id == "r1"


def test_candidates_skip_agents_whose_profile_vanished():
    state = {"profiles": [RESEARCHER]}
    cat = CatalogService(profile_sources=[lambda: state["profiles"]])
    cat.register_agent("r1", "researcher@1.0.0")
    assert len(cat.candidates()) == 1
    state["profiles"] = []
    cat.refresh()
    # Registration survives; candidate pool empties rather than crashing.
    assert cat.candidates() == []
    assert cat.get_registration("r1").profile_key == "researcher@1.0.0"
