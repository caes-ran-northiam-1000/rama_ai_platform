"""Least-privilege delegation contracts — parent/child authority narrowing.

Per the Phase-5 blueprint §4.2/§70: "a delegated agent receives a narrower
subset, never a broader one". ``validate_delegation`` is the pure contract
check a dispatcher must run *before* creating a child task:

- the child's requested envelope (capabilities, tool ids, domains,
  delegation depth, child quota, budget) must be a strict subset of the
  parent's remaining ``DelegationAuthority``;
- self-delegation (``child_agent_id == parent agent_id``) is denied;
- depth strictly decreases: the child may declare at most
  ``parent.max_delegation_depth - 1`` further levels, so delegation chains
  are finite by construction;
- a bounded parent budget cannot be widened: every budget dimension the
  child leaves ``None`` (unbounded) under a bounded parent is denied.

On success the function returns the child's ``DelegationAuthority`` —
the *only* envelope the child may be granted. Any violation raises
``DelegationDenied`` carrying every reason found (no partial grants, no
silent clamping).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Iterable

from ..contracts import TaskBudget
from .profiles import _freeze_strs

SCHEMA_VERSION = "v5.agents.delegation/1"

_BUDGET_FIELDS = ("max_steps", "max_duration_seconds", "max_cost")


class DelegationDenied(Exception):
    """Raised when a delegation request exceeds or violates parent authority.

    ``reasons`` lists *every* violation found — callers should surface them
    verbatim rather than collapsing to a generic failure.
    """

    def __init__(self, reasons: Iterable[str]):
        self.reasons: tuple[str, ...] = tuple(reasons)
        super().__init__("; ".join(self.reasons) or "delegation denied")


@dataclass(frozen=True)
class DelegationAuthority:
    """Remaining authority envelope of an agent instance.

    This is the *runtime accounting* view of a profile's declared caps:
    ``capabilities``/``tool_ids``/``domains`` are what the agent may still
    exercise or pass on; ``max_delegation_depth`` is how many further
    delegation levels may be created below this agent; ``max_child_agents``
    is how many direct children may still be created; ``budget`` is the
    remaining task budget (``None`` fields = unbounded, ``None`` budget =
    fully unbounded).
    """

    agent_id: str
    agent_type: str
    capabilities: frozenset[str] = field(default_factory=frozenset)
    tool_ids: frozenset[str] = field(default_factory=frozenset)
    domains: frozenset[str] = field(default_factory=frozenset)
    max_delegation_depth: int = 0
    max_child_agents: int = 0
    budget: TaskBudget | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("agent_id", "agent_type"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        object.__setattr__(
            self, "capabilities", _freeze_strs(self.capabilities, "capabilities")
        )
        object.__setattr__(
            self, "tool_ids", _freeze_strs(self.tool_ids, "tool_ids")
        )
        object.__setattr__(
            self, "domains", _freeze_strs(self.domains, "domains")
        )
        for name in ("max_delegation_depth", "max_child_agents"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a non-negative int")
        if self.budget is not None and not isinstance(self.budget, TaskBudget):
            raise ValueError("budget must be a contracts.TaskBudget or None")


@dataclass(frozen=True)
class DelegationRequest:
    """A child's requested envelope — must fit inside parent authority."""

    child_agent_id: str
    child_agent_type: str
    capabilities: frozenset[str] = field(default_factory=frozenset)
    tool_ids: frozenset[str] = field(default_factory=frozenset)
    domains: frozenset[str] = field(default_factory=frozenset)
    max_delegation_depth: int = 0
    max_child_agents: int = 0
    budget: TaskBudget | None = None
    reason: str = ""
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("child_agent_id", "child_agent_type"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        object.__setattr__(
            self, "capabilities", _freeze_strs(self.capabilities, "capabilities")
        )
        object.__setattr__(
            self, "tool_ids", _freeze_strs(self.tool_ids, "tool_ids")
        )
        object.__setattr__(
            self, "domains", _freeze_strs(self.domains, "domains")
        )
        for name in ("max_delegation_depth", "max_child_agents"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a non-negative int")
        if self.budget is not None and not isinstance(self.budget, TaskBudget):
            raise ValueError("budget must be a contracts.TaskBudget or None")


def _budget_violations(
    parent: TaskBudget | None, child: TaskBudget | None
) -> list[str]:
    """Budget narrowing check — a child may never widen any dimension."""
    reasons: list[str] = []
    if child is None:
        # Child asks for unbounded budget.
        if parent is not None:
            bounded = [
                f for f in _BUDGET_FIELDS if getattr(parent, f) is not None
            ]
            if bounded:
                reasons.append(
                    "child budget unbounded under bounded parent "
                    f"({', '.join(bounded)})"
                )
        return reasons
    if parent is None:
        return reasons  # unbounded parent may grant any bounded child budget
    for f in _BUDGET_FIELDS:
        p_val = getattr(parent, f)
        c_val = getattr(child, f)
        if c_val is None:
            if p_val is not None:
                reasons.append(
                    f"child budget.{f} unbounded under bounded parent "
                    f"({p_val})"
                )
        elif p_val is not None and c_val > p_val:
            reasons.append(
                f"child budget.{f}={c_val} exceeds parent {p_val}"
            )
    return reasons


def validate_delegation(
    parent: DelegationAuthority, request: DelegationRequest
) -> DelegationAuthority:
    """Validate ``request`` against ``parent`` authority.

    Returns the child's narrowed ``DelegationAuthority`` on success.
    Raises ``DelegationDenied`` (with all violations) otherwise.
    """
    if not isinstance(parent, DelegationAuthority):
        raise TypeError("parent must be a DelegationAuthority")
    if not isinstance(request, DelegationRequest):
        raise TypeError("request must be a DelegationRequest")

    reasons: list[str] = []

    if request.child_agent_id == parent.agent_id:
        reasons.append("self-delegation is not permitted")

    extra_caps = request.capabilities - parent.capabilities
    if extra_caps:
        reasons.append(
            "child capabilities exceed parent: "
            + ", ".join(sorted(extra_caps))
        )

    extra_tools = request.tool_ids - parent.tool_ids
    if extra_tools:
        reasons.append(
            "child tools exceed parent: " + ", ".join(sorted(extra_tools))
        )

    extra_domains = request.domains - parent.domains
    if extra_domains:
        reasons.append(
            "child domains exceed parent: "
            + ", ".join(sorted(extra_domains))
        )

    # Depth must strictly decrease so delegation chains are finite.
    if parent.max_delegation_depth < 1:
        reasons.append("parent has no delegation depth remaining")
    elif request.max_delegation_depth > parent.max_delegation_depth - 1:
        reasons.append(
            f"child delegation depth {request.max_delegation_depth} exceeds "
            f"parent remaining {parent.max_delegation_depth - 1}"
        )

    if parent.max_child_agents < 1:
        reasons.append("parent child-agent quota exhausted")
    elif request.max_child_agents > parent.max_child_agents:
        reasons.append(
            f"child max_child_agents {request.max_child_agents} exceeds "
            f"parent {parent.max_child_agents}"
        )

    reasons.extend(_budget_violations(parent.budget, request.budget))

    if reasons:
        raise DelegationDenied(reasons)

    return DelegationAuthority(
        agent_id=request.child_agent_id,
        agent_type=request.child_agent_type,
        capabilities=request.capabilities,
        tool_ids=request.tool_ids,
        domains=request.domains,
        max_delegation_depth=request.max_delegation_depth,
        max_child_agents=request.max_child_agents,
        budget=request.budget,
    )
