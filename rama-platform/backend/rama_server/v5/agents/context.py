"""Least-privilege task context packaging for agent runs.

Per the Phase-5 blueprint §4.1: "task input should be the minimum context
needed. Do not pass an entire conversation or all user knowledge by
default." ``AgentTaskContext`` is the *only* context envelope an agent run
may receive: the task objective, explicitly authorized resource
references, the permitted tool ids, the remaining budget and correlation
ids.

Two guarantees are enforced at construction:

- **No secrets**: ``parameters`` keys matching credential/secret patterns
  are rejected, and the context carries no fields capable of holding raw
  secrets (tokens, passwords, key material).
- **No conversation history**: ``parameters`` keys that would smuggle a
  transcript (``messages``, ``history``, ``conversation``, …) are
  rejected; prior-turn context must be re-authorized as explicit
  ``ResourceRef``s, not copied wholesale.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from collections.abc import Iterable, Mapping

from ..contracts import ResourceRef, TaskBudget
from .profiles import _freeze_strs

SCHEMA_VERSION = "v5.agents.context/1"

# Keys that must never appear in task-context parameters: anything that
# looks like a credential/secret, or that would carry conversation
# history / unbounded prior context into the agent.
_FORBIDDEN_KEY_RE = re.compile(
    r"(secret|token|password|passwd|credential|api[_-]?key|private[_-]?key"
    r"|conversation|chat[_-]?history|message[_-]?history|transcript"
    r"|^messages?$|^history$)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AgentTaskContext:
    """Minimum-necessary context envelope for one agent task.

    Attributes
    ----------
    task_id:
        Owning task identifier (contract-level, not a storage PK).
    objective:
        The bounded objective string for this task.
    agent_profile_key:
        ``agent_type@version`` binding the dispatcher selected, if known.
    parent_task_id:
        Set for delegated children; ``None`` for root tasks.
    delegation_depth:
        Current depth below the root (0 = root task).
    authorized_resources:
        Explicit ``ResourceRef`` allowlist — the *only* resources the agent
        may read. Empty means the task needs no corpus access.
    permitted_tool_ids:
        Tool ids this task may invoke (already intersected with the
        profile's declared tools and the parent's delegation grant).
    budget:
        Remaining ``TaskBudget``; ``None`` fields = unbounded for that
        dimension.
    trace_id / correlation_id:
        Observability correlation — propagated, never authority.
    parameters:
        Small, explicit task parameters. Guarded: secret-looking and
        conversation-history keys are rejected at construction.
    """

    task_id: str
    objective: str
    agent_profile_key: str | None = None
    parent_task_id: str | None = None
    delegation_depth: int = 0
    authorized_resources: tuple[ResourceRef, ...] = ()
    permitted_tool_ids: frozenset[str] = field(default_factory=frozenset)
    budget: TaskBudget | None = None
    trace_id: str | None = None
    correlation_id: str | None = None
    parameters: Mapping[str, object] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("task_id", "objective"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        object.__setattr__(self, "task_id", self.task_id.strip())
        object.__setattr__(self, "objective", self.objective.strip())

        if self.agent_profile_key is not None:
            if not isinstance(self.agent_profile_key, str) or not (
                self.agent_profile_key.strip()
            ):
                raise ValueError("agent_profile_key must be non-empty or None")
            object.__setattr__(
                self, "agent_profile_key", self.agent_profile_key.strip()
            )
        for name in ("parent_task_id", "trace_id", "correlation_id"):
            value = getattr(self, name)
            if value is not None and (
                not isinstance(value, str) or not value.strip()
            ):
                raise ValueError(f"{name} must be a non-empty string or None")

        if (
            not isinstance(self.delegation_depth, int)
            or isinstance(self.delegation_depth, bool)
            or self.delegation_depth < 0
        ):
            raise ValueError("delegation_depth must be a non-negative int")

        resources = tuple(self.authorized_resources)
        for ref in resources:
            if not isinstance(ref, ResourceRef):
                raise ValueError(
                    "authorized_resources must contain ResourceRef items"
                )
        object.__setattr__(self, "authorized_resources", resources)

        object.__setattr__(
            self,
            "permitted_tool_ids",
            _freeze_strs(self.permitted_tool_ids, "permitted_tool_ids"),
        )

        if self.budget is not None and not isinstance(self.budget, TaskBudget):
            raise ValueError("budget must be a contracts.TaskBudget or None")

        params = dict(self.parameters or {})
        for key in params:
            if not isinstance(key, str):
                raise ValueError("parameters keys must be strings")
            if _FORBIDDEN_KEY_RE.search(key):
                raise ValueError(
                    f"parameter '{key}' is forbidden in agent task context "
                    "(secrets and conversation history are never packaged)"
                )
        object.__setattr__(self, "parameters", params)


def build_task_context(
    *,
    task_id: str,
    objective: str,
    authorized_resources: Iterable[ResourceRef] = (),
    permitted_tool_ids: Iterable[str] = (),
    **kwargs: object,
) -> AgentTaskContext:
    """Convenience constructor normalizing iterables to the frozen shape."""
    return AgentTaskContext(
        task_id=task_id,
        objective=objective,
        authorized_resources=tuple(authorized_resources),
        permitted_tool_ids=frozenset(permitted_tool_ids),
        **kwargs,
    )
