"""Agent profile contracts — versioned, immutable capability declarations.

Per the Phase-5 blueprint §4.3 an agent profile is *configuration*, not an
identity credential and not a permission: it declares what an agent *may*
be asked to do, while policy enforcement stays external. Profiles are
versioned so a running task can record the exact ``agent_type@version`` it
was bound to; mutating a profile must never silently change a running task.

This module is pure: frozen dataclasses + validation only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Iterable

SCHEMA_VERSION = "v5.agents.profiles/1"


def _freeze_strs(values: Iterable[str] | None, field_name: str) -> frozenset[str]:
    """Normalize an iterable of strings into a frozenset, rejecting blanks."""
    if values is None:
        return frozenset()
    out: set[str] = set()
    for v in values:
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"{field_name}: entries must be non-empty strings")
        out.add(v.strip())
    return frozenset(out)


@dataclass(frozen=True)
class AgentProfile:
    """Immutable, versioned declaration of an agent's execution envelope.

    Attributes
    ----------
    agent_type:
        Stable logical type (e.g. ``"researcher"``, ``"analyst"``). Two
        profiles with the same ``agent_type`` but different ``version`` are
        distinct bindings.
    version:
        Profile/config revision. Recorded on the task at dispatch time.
    description:
        Human-readable summary; carries no authority.
    capabilities:
        Capability tags the agent declares (e.g. ``"summarize"``,
        ``"extract_claims"``). A requirement may only ask for a subset.
    tool_ids:
        Tool identifiers the agent is *configured* to use. Actual tool
        authorization is still evaluated by the policy layer per action.
    domains:
        Knowledge/work domains the agent is scoped to (e.g. ``"legal"``,
        ``"finance"``). Empty means domain-agnostic.
    max_parallel_tasks:
        Per-profile concurrency ceiling (>0).
    max_delegation_depth:
        How many delegation levels below this agent may still be created.
        ``0`` means the agent may not delegate at all.
    max_child_agents:
        How many *direct* children this agent may still create. ``0``
        means leaf-only.
    supports_checkpointing:
        Whether the agent implementation can produce resumable checkpoints.
    supports_cancellation:
        Whether the agent honors cooperative cancellation.
    requires_human_review:
        Whether this agent's outputs must pass human review before being
        treated as authoritative. Routing may reject such profiles when the
        requirement forbids review-gated output.
    """

    agent_type: str
    version: str
    description: str = ""
    capabilities: frozenset[str] = field(default_factory=frozenset)
    tool_ids: frozenset[str] = field(default_factory=frozenset)
    domains: frozenset[str] = field(default_factory=frozenset)
    max_parallel_tasks: int = 1
    max_delegation_depth: int = 0
    max_child_agents: int = 0
    supports_checkpointing: bool = False
    supports_cancellation: bool = False
    requires_human_review: bool = False
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.agent_type, str) or not self.agent_type.strip():
            raise ValueError("agent_type must be a non-empty string")
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("version must be a non-empty string")
        object.__setattr__(self, "agent_type", self.agent_type.strip())
        object.__setattr__(self, "version", self.version.strip())
        object.__setattr__(
            self, "capabilities", _freeze_strs(self.capabilities, "capabilities")
        )
        object.__setattr__(
            self, "tool_ids", _freeze_strs(self.tool_ids, "tool_ids")
        )
        object.__setattr__(
            self, "domains", _freeze_strs(self.domains, "domains")
        )
        for name in (
            "max_parallel_tasks",
            "max_delegation_depth",
            "max_child_agents",
        ):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a non-negative int")
        if self.max_parallel_tasks < 1:
            raise ValueError("max_parallel_tasks must be >= 1")
        for name in (
            "supports_checkpointing",
            "supports_cancellation",
            "requires_human_review",
        ):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be a bool")

    @property
    def profile_key(self) -> str:
        """Canonical ``agent_type@version`` binding identifier."""
        return f"{self.agent_type}@{self.version}"

    def covers(self, other: AgentProfile) -> bool:
        """True when this profile's envelope fully contains ``other``'s.

        Used by delegation validation: a child profile must never exceed
        its parent's declared envelope.
        """
        return (
            other.capabilities <= self.capabilities
            and other.tool_ids <= self.tool_ids
            and other.domains <= self.domains
            and other.max_delegation_depth <= self.max_delegation_depth
            and other.max_child_agents <= self.max_child_agents
        )
