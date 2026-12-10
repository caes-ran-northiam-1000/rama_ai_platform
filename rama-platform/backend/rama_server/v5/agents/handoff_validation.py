"""Parent-side handoff validation — accepting or rejecting child output.

Per blueprint §4.2: "child task outputs are untrusted until validated by
the parent orchestrator." ``handoff.AgentHandoff.validate`` covers only
*self-consistency* (succeeded ⇒ no unresolved criteria, approval_required
⇒ approval_ref present). ``validate_handoff`` is the *parent-side* gate a
delegating task runs before accepting a child's ``AgentHandoff``:

- **Correlation** — the handoff must name this parent (``parent_task_id``
  == ``parent_ctx.task_id`` when set), must not close the parent's own
  task, and must not be a self-handoff (``from_agent_id`` !=
  ``to_agent_id``).
- **Terminal status** — a handoff offered for acceptance must be
  terminal; ``pending``/``in_progress`` are progress signals, not
  results.
- **Artifact/evidence resolvability** — every ``ArtifactRef`` /
  ``EvidenceRef`` must resolve through the injected
  ``HandoffRefResolver``. If refs are present but no resolver is
  configured the handoff is rejected (fail closed — the parent cannot
  verify what it cannot resolve).
- **Approval enforcement** — ``approval_required`` handoffs additionally
  require a configured ``ApprovalVerifier`` that affirms the referenced
  approval; without one they are rejected (fail closed).
- **Unresolved criteria** — covered structurally by
  ``AgentHandoff.validate`` (succeeded ⇒ none unresolved) plus an
  optional cross-check: when ``parent_ctx.parameters`` carries an
  ``acceptance_criteria`` grant list, the handoff may not claim criteria
  outside it.

All violations are collected into one ``HandoffValidationError`` (same
shape as ``AgentHandoff.validate``) — callers get the full list, never a
partial first failure.
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable
from collections.abc import Iterable

from .context import AgentTaskContext
from .handoff import (
    AgentHandoff,
    ArtifactRef,
    EvidenceRef,
    HandoffStatus,
    HandoffValidationError,
)

SCHEMA_VERSION = "v5.handoff_validation/1"


@runtime_checkable
class HandoffRefResolver(Protocol):
    """Resolves handoff references against the owning services.

    Return a truthy object when the reference resolves, ``None`` when it
    does not. Implementations may raise on backend errors — those
    propagate (a resolver failure is not an unresolvable ref).
    """

    def resolve_artifact(self, ref: ArtifactRef) -> Any: ...

    def resolve_evidence(self, ref: EvidenceRef) -> Any: ...


@runtime_checkable
class ApprovalVerifier(Protocol):
    """Verifies an ``approval_ref`` cited by an ``approval_required``
    handoff. Return ``True`` only when the approval exists, is unconsumed,
    covers this handoff's action intent, and has not expired."""

    def verify(self, approval_ref: str, handoff: AgentHandoff) -> bool: ...


def _granted_criteria(parent_ctx: AgentTaskContext) -> frozenset[str] | None:
    """Acceptance criteria the parent granted, if it declared any.

    ``AgentTaskContext.parameters`` is guarded against secrets/history but
    may carry an explicit ``acceptance_criteria`` list set by the
    delegating task. ``None`` = parent declared no criterion grant, so no
    subset check is possible.
    """
    raw = parent_ctx.parameters.get("acceptance_criteria")
    if raw is None:
        return None
    if isinstance(raw, str) or not isinstance(raw, Iterable):
        return None
    return frozenset(str(c).strip() for c in raw if str(c).strip())


def validate_handoff(
    parent_ctx: AgentTaskContext,
    handoff: AgentHandoff,
    *,
    resolver: HandoffRefResolver | None = None,
    approval_verifier: ApprovalVerifier | None = None,
) -> AgentHandoff:
    """Validate ``handoff`` as acceptable output *for* ``parent_ctx``.

    Returns ``handoff`` unchanged on success; raises
    ``HandoffValidationError`` listing every violation otherwise.
    """
    if not isinstance(parent_ctx, AgentTaskContext):
        raise TypeError("parent_ctx must be an AgentTaskContext")
    if not isinstance(handoff, AgentHandoff):
        raise TypeError("handoff must be an AgentHandoff")

    reasons: list[str] = []

    # ------------------------------------------------- structural integrity
    try:
        handoff.validate()
    except HandoffValidationError as exc:
        reasons.extend(exc.reasons)

    # ---------------------------------------------------------- correlation
    if handoff.parent_task_id is not None and (
        handoff.parent_task_id != parent_ctx.task_id
    ):
        reasons.append(
            f"handoff.parent_task_id {handoff.parent_task_id!r} does not "
            f"match parent task {parent_ctx.task_id!r}"
        )
    if handoff.task_id == parent_ctx.task_id:
        reasons.append(
            "handoff.task_id equals the parent task id — a task cannot "
            "handoff to itself"
        )
    if handoff.from_agent_id == handoff.to_agent_id:
        reasons.append(
            f"self-handoff: from_agent_id == to_agent_id "
            f"({handoff.from_agent_id!r})"
        )

    # --------------------------------------------------------- terminality
    if not handoff.is_terminal:
        reasons.append(
            f"handoff status {handoff.status.value!r} is not terminal; "
            "only finished work may be accepted"
        )

    # ------------------------------------------------- acceptance criteria
    granted = _granted_criteria(parent_ctx)
    if granted is not None:
        extra = set(handoff.acceptance_criteria) - granted
        if extra:
            reasons.append(
                "handoff claims acceptance criteria outside the parent's "
                f"grant: {', '.join(sorted(extra))}"
            )

    # ------------------------------------------------------- ref resolution
    if handoff.artifacts or handoff.evidence:
        if resolver is None:
            reasons.append(
                f"handoff carries {len(handoff.artifacts)} artifact(s) and "
                f"{len(handoff.evidence)} evidence ref(s) but no "
                "HandoffRefResolver is configured — cannot verify"
            )
        else:
            for ref in handoff.artifacts:
                if resolver.resolve_artifact(ref) is None:
                    reasons.append(
                        f"artifact ref does not resolve: "
                        f"{ref.artifact_id!r} (v{ref.version})"
                    )
            for ref in handoff.evidence:
                if resolver.resolve_evidence(ref) is None:
                    reasons.append(
                        f"evidence ref does not resolve: "
                        f"{ref.evidence_id!r}"
                    )

    # ------------------------------------------------- approval enforcement
    if handoff.status is HandoffStatus.APPROVAL_REQUIRED:
        # approval_ref presence is already enforced by handoff.validate();
        # here we additionally require *verification* — a bare string is
        # not evidence an approval exists.
        if approval_verifier is None:
            reasons.append(
                "approval_required handoff cannot be verified: no "
                "ApprovalVerifier configured (fail closed)"
            )
        elif not approval_verifier.verify(
            handoff.approval_ref or "", handoff
        ):
            reasons.append(
                f"approval_ref {handoff.approval_ref!r} was not verified "
                "by the configured ApprovalVerifier"
            )

    if reasons:
        raise HandoffValidationError(reasons)
    return handoff


__all__ = [
    "SCHEMA_VERSION",
    "ApprovalVerifier",
    "HandoffRefResolver",
    "validate_handoff",
]
