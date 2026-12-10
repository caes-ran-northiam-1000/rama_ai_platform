"""Agent handoff contracts — bounded result transfer between agents.

A handoff is how a child (or delegating) agent returns work to its parent:
it carries produced ``ArtifactRef``s, supporting ``EvidenceRef``s, the
acceptance criteria it was given, and which of those remain *unresolved*.

``AgentHandoff.validate`` enforces the two integrity rules from the spec:

- a ``succeeded`` handoff may not carry unresolved acceptance criteria —
  partial completion must be reported as ``partial``/``failed``/``blocked``
  instead of silently claiming success;
- an ``approval_required`` handoff must reference the approval request it
  is blocked on (``approval_ref``) — otherwise the parent cannot resolve
  the block.

This module is pure: dataclasses + validation only. Persisting handoffs,
delivering them, and enforcing child-output-untrusted-until-validated are
runtime concerns for a later WP.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Iterable

SCHEMA_VERSION = "v5.agents.handoff/1"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class HandoffStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    SUCCEEDED = "succeeded"
    PARTIALLY_SUCCEEDED = "partially_succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    APPROVAL_REQUIRED = "approval_required"


_TERMINAL_STATUSES = frozenset(
    {
        HandoffStatus.SUCCEEDED,
        HandoffStatus.PARTIALLY_SUCCEEDED,
        HandoffStatus.FAILED,
        HandoffStatus.BLOCKED,
        HandoffStatus.APPROVAL_REQUIRED,
    }
)


class HandoffValidationError(ValueError):
    """Raised by ``AgentHandoff.validate`` with every violation found."""

    def __init__(self, reasons: Iterable[str]):
        self.reasons: tuple[str, ...] = tuple(reasons)
        super().__init__("; ".join(self.reasons) or "invalid handoff")


@dataclass(frozen=True)
class ArtifactRef:
    """Reference to an output artifact produced by the handing-off agent.

    Carries identity only — artifact bytes/versions are resolved through
    the artifact service, never inlined here.
    """

    artifact_id: str
    kind: str = "artifact"
    version: int | None = None
    uri: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.artifact_id, str) or not self.artifact_id.strip():
            raise ValueError("artifact_id must be a non-empty string")
        object.__setattr__(self, "artifact_id", self.artifact_id.strip())
        if self.version is not None and (
            not isinstance(self.version, int)
            or isinstance(self.version, bool)
            or self.version < 1
        ):
            raise ValueError("version must be a positive int or None")


@dataclass(frozen=True)
class EvidenceRef:
    """Reference to evidence records supporting the handoff's claims."""

    evidence_id: str
    claim_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.evidence_id, str) or not self.evidence_id.strip():
            raise ValueError("evidence_id must be a non-empty string")
        object.__setattr__(self, "evidence_id", self.evidence_id.strip())
        if self.claim_id is not None and (
            not isinstance(self.claim_id, str) or not self.claim_id.strip()
        ):
            raise ValueError("claim_id must be a non-empty string or None")


@dataclass(frozen=True)
class AgentHandoff:
    """One bounded unit of agent output returned to the parent/orchestrator.

    Attributes
    ----------
    handoff_id:
        Unique handoff identity (contract-level).
    from_agent_id / to_agent_id:
        Runtime identities of producer and consumer (parent or sibling).
    task_id:
        The child task this handoff closes (or reports on).
    status:
        ``HandoffStatus`` — see ``validate`` for the integrity rules.
    summary:
        Human/machine-readable result summary. Required for terminal
        statuses so the parent can synthesize without re-running.
    artifacts / evidence:
        Produced outputs and their supporting evidence references.
    acceptance_criteria / unresolved_criteria:
        The criteria the child was given and the subset still open.
        ``unresolved_criteria`` must be a subset of ``acceptance_criteria``.
    approval_ref:
        Reference to the approval request when ``status`` is
        ``approval_required``.
    parent_task_id / trace_id:
        Correlation back to the delegating task and trace.
    """

    handoff_id: str
    from_agent_id: str
    to_agent_id: str
    task_id: str
    status: HandoffStatus
    summary: str = ""
    artifacts: tuple[ArtifactRef, ...] = ()
    evidence: tuple[EvidenceRef, ...] = ()
    acceptance_criteria: tuple[str, ...] = ()
    unresolved_criteria: tuple[str, ...] = ()
    approval_ref: str | None = None
    parent_task_id: str | None = None
    trace_id: str | None = None
    created_at: datetime = field(default_factory=_utcnow)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in (
            "handoff_id",
            "from_agent_id",
            "to_agent_id",
            "task_id",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        if not isinstance(self.status, HandoffStatus):
            try:
                object.__setattr__(self, "status", HandoffStatus(self.status))
            except ValueError as exc:
                raise ValueError(f"unknown handoff status: {self.status!r}") from exc
        for name in ("artifacts", "evidence"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        object.__setattr__(
            self,
            "acceptance_criteria",
            tuple(c.strip() for c in self.acceptance_criteria if c.strip()),
        )
        object.__setattr__(
            self,
            "unresolved_criteria",
            tuple(c.strip() for c in self.unresolved_criteria if c.strip()),
        )
        unknown = set(self.unresolved_criteria) - set(self.acceptance_criteria)
        if unknown:
            raise ValueError(
                "unresolved_criteria must be a subset of acceptance_criteria: "
                + ", ".join(sorted(unknown))
            )
        if self.approval_ref is not None and (
            not isinstance(self.approval_ref, str) or not self.approval_ref.strip()
        ):
            raise ValueError("approval_ref must be a non-empty string or None")
        for name in ("parent_task_id", "trace_id"):
            value = getattr(self, name)
            if value is not None and (
                not isinstance(value, str) or not value.strip()
            ):
                raise ValueError(f"{name} must be a non-empty string or None")

    @property
    def is_terminal(self) -> bool:
        return self.status in _TERMINAL_STATUSES

    def validate(self) -> None:
        """Check handoff integrity; raise ``HandoffValidationError`` listing
        every violation (empty result = valid)."""
        reasons: list[str] = []

        if self.status is HandoffStatus.SUCCEEDED and self.unresolved_criteria:
            reasons.append(
                "status 'succeeded' cannot have unresolved acceptance "
                f"criteria: {', '.join(self.unresolved_criteria)}"
            )

        if self.status is HandoffStatus.APPROVAL_REQUIRED and not (
            self.approval_ref and self.approval_ref.strip()
        ):
            reasons.append(
                "status 'approval_required' must reference an approval "
                "(approval_ref)"
            )

        if reasons:
            raise HandoffValidationError(reasons)
