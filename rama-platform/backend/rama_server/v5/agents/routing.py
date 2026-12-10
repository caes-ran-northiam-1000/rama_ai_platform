"""Deterministic agent routing — requirement → candidate selection.

``select_agent`` is a pure function: given an ``AgentRequirement`` and a
pool of ``AgentCandidate``s it returns a ``RouteDecision`` that is always
explicit — either a selected candidate or a documented ``no_route`` with
per-candidate ``rejected_reasons``. There is deliberately **no silent
downgrade**: a candidate that fails any gate is rejected with reasons, and
an empty eligible set yields ``selected=None`` plus a ``no_route_reason``;
the caller must handle it (queue, broaden the requirement, or fail the
task) rather than the router guessing.

Gate order (each failure appends a human-readable reason):

1. capability coverage  — profile.capabilities ⊇ requirement.capabilities
2. tool coverage        — profile.tool_ids ⊇ requirement.tool_ids
3. domain coverage      — profile.domains ⊇ requirement.domains
                          (empty requirement domains = any domain ok)
4. delegation depth     — profile.max_delegation_depth ≥ requirement's
5. checkpointing        — required ⇒ profile.supports_checkpointing
6. cancellation         — required ⇒ profile.supports_cancellation
7. human review         — profile.requires_human_review is rejected when
                          the requirement sets ``allow_requires_human_review=False``
8. load                 — candidate.current_load < profile.max_parallel_tasks

Among eligible candidates the winner is the *least-loaded-first*: lowest
``current_load / max_parallel_tasks`` ratio, tie-broken by ``agent_id`` so
the result is fully deterministic for a given input.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Iterable

from .profiles import AgentProfile, _freeze_strs

SCHEMA_VERSION = "v5.agents.routing/1"


@dataclass(frozen=True)
class AgentCandidate:
    """A dispatchable agent instance: profile + live load observation.

    ``agent_id`` is the runtime instance identity (distinct from the
    profile's ``agent_type``); ``current_load`` is the number of parallel
    tasks already assigned to this instance.
    """

    agent_id: str
    profile: AgentProfile
    current_load: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.agent_id, str) or not self.agent_id.strip():
            raise ValueError("agent_id must be a non-empty string")
        object.__setattr__(self, "agent_id", self.agent_id.strip())
        if not isinstance(self.profile, AgentProfile):
            raise ValueError("profile must be an AgentProfile")
        if (
            not isinstance(self.current_load, int)
            or isinstance(self.current_load, bool)
            or self.current_load < 0
        ):
            raise ValueError("current_load must be a non-negative int")


@dataclass(frozen=True)
class AgentRequirement:
    """What a task needs from an agent — the routing query.

    All set fields are *minimum* requirements: the selected profile must
    cover them. ``domains`` empty means the task is domain-agnostic.
    """

    required_capabilities: frozenset[str] = field(default_factory=frozenset)
    required_tool_ids: frozenset[str] = field(default_factory=frozenset)
    domains: frozenset[str] = field(default_factory=frozenset)
    max_delegation_depth: int = 0
    requires_checkpointing: bool = False
    requires_cancellation: bool = False
    allow_requires_human_review: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "required_capabilities",
            _freeze_strs(self.required_capabilities, "required_capabilities"),
        )
        object.__setattr__(
            self,
            "required_tool_ids",
            _freeze_strs(self.required_tool_ids, "required_tool_ids"),
        )
        object.__setattr__(
            self, "domains", _freeze_strs(self.domains, "domains")
        )
        if (
            not isinstance(self.max_delegation_depth, int)
            or isinstance(self.max_delegation_depth, bool)
            or self.max_delegation_depth < 0
        ):
            raise ValueError("max_delegation_depth must be a non-negative int")
        for name in ("requires_checkpointing", "requires_cancellation",
                     "allow_requires_human_review"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be a bool")


@dataclass(frozen=True)
class RouteDecision:
    """Outcome of ``select_agent`` — always explicit, never ambiguous."""

    requirement: AgentRequirement
    selected: AgentCandidate | None
    rejected_reasons: dict[str, tuple[str, ...]] = field(default_factory=dict)
    no_route_reason: str | None = None
    schema_version: str = SCHEMA_VERSION

    @property
    def routed(self) -> bool:
        return self.selected is not None


def _candidate_key(candidate: AgentCandidate) -> tuple[float, str]:
    """Least-loaded-first ordering: load ratio, then agent_id (deterministic)."""
    ratio = candidate.current_load / candidate.profile.max_parallel_tasks
    return (ratio, candidate.agent_id)


def _gate_reasons(
    candidate: AgentCandidate, requirement: AgentRequirement
) -> list[str]:
    """Collect every gate failure for ``candidate`` (empty = eligible)."""
    profile = candidate.profile
    reasons: list[str] = []

    missing_caps = requirement.required_capabilities - profile.capabilities
    if missing_caps:
        reasons.append(
            "missing capabilities: " + ", ".join(sorted(missing_caps))
        )

    missing_tools = requirement.required_tool_ids - profile.tool_ids
    if missing_tools:
        reasons.append(
            "missing tools: " + ", ".join(sorted(missing_tools))
        )

    missing_domains = requirement.domains - profile.domains
    if missing_domains:
        reasons.append(
            "missing domains: " + ", ".join(sorted(missing_domains))
        )

    if profile.max_delegation_depth < requirement.max_delegation_depth:
        reasons.append(
            f"delegation depth {profile.max_delegation_depth} < required "
            f"{requirement.max_delegation_depth}"
        )

    if requirement.requires_checkpointing and not profile.supports_checkpointing:
        reasons.append("checkpointing required but not supported")

    if requirement.requires_cancellation and not profile.supports_cancellation:
        reasons.append("cancellation required but not supported")

    if (
        profile.requires_human_review
        and not requirement.allow_requires_human_review
    ):
        reasons.append("profile requires human review (not allowed)")

    if candidate.current_load >= profile.max_parallel_tasks:
        reasons.append(
            f"at capacity: load {candidate.current_load}/"
            f"{profile.max_parallel_tasks}"
        )

    return reasons


def select_agent(
    requirement: AgentRequirement,
    candidates: Iterable[AgentCandidate],
) -> RouteDecision:
    """Route ``requirement`` to the least-loaded eligible candidate.

    Deterministic: same inputs always produce the same decision. Rejected
    candidates are reported under their ``agent_id`` (falling back to
    ``profile_key`` when ids collide is not needed — ids are unique by
    contract of the caller; duplicates are still handled by keeping the
    first rejection record per id).
    """
    if not isinstance(requirement, AgentRequirement):
        raise TypeError("requirement must be an AgentRequirement")

    pool = list(candidates)
    rejected: dict[str, tuple[str, ...]] = {}
    eligible: list[AgentCandidate] = []

    for candidate in pool:
        if not isinstance(candidate, AgentCandidate):
            raise TypeError("candidates must be AgentCandidate instances")
        reasons = _gate_reasons(candidate, requirement)
        if reasons:
            rejected.setdefault(candidate.agent_id, tuple(reasons))
        else:
            eligible.append(candidate)

    if not eligible:
        if not pool:
            no_route = "no candidates supplied"
        else:
            no_route = (
                f"no eligible candidate among {len(pool)} "
                f"({len(rejected)} rejected)"
            )
        return RouteDecision(
            requirement=requirement,
            selected=None,
            rejected_reasons=rejected,
            no_route_reason=no_route,
        )

    winner = min(eligible, key=_candidate_key)
    return RouteDecision(
        requirement=requirement,
        selected=winner,
        rejected_reasons=rejected,
        no_route_reason=None,
    )
