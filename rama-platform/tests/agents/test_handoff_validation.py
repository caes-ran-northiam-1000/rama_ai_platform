"""Parent-side handoff validation tests — validate_handoff gate."""
from __future__ import annotations

import pytest

from rama_server.v5.agents.context import build_task_context
from rama_server.v5.agents.handoff import (
    AgentHandoff,
    ArtifactRef,
    EvidenceRef,
    HandoffStatus,
    HandoffValidationError,
)
from rama_server.v5.agents.handoff_validation import validate_handoff


# ------------------------------------------------------------------ fakes


class FakeResolver:
    """Resolves only refs it was told about."""

    def __init__(self, artifacts=(), evidence=()):
        self._artifacts = set(artifacts)
        self._evidence = set(evidence)

    def resolve_artifact(self, ref: ArtifactRef):
        return object() if ref.artifact_id in self._artifacts else None

    def resolve_evidence(self, ref: EvidenceRef):
        return object() if ref.evidence_id in self._evidence else None


class FakeApprovals:
    def __init__(self, valid=()):
        self._valid = set(valid)

    def verify(self, approval_ref: str, handoff: AgentHandoff) -> bool:
        return approval_ref in self._valid


# ------------------------------------------------------------------ helpers


def parent_ctx(**kw):
    base = dict(task_id="parent-task", objective="orchestrate")
    base.update(kw)
    return build_task_context(**base)


def child_handoff(**kw) -> AgentHandoff:
    base = dict(
        handoff_id="h-1",
        from_agent_id="child-1",
        to_agent_id="parent-agent",
        task_id="child-task",
        status=HandoffStatus.SUCCEEDED,
        summary="child finished",
        parent_task_id="parent-task",
        acceptance_criteria=("criterion-a", "criterion-b"),
        unresolved_criteria=(),
    )
    base.update(kw)
    return AgentHandoff(**base)


def test_valid_handoff_accepted():
    h = child_handoff()
    assert validate_handoff(parent_ctx(), h) is h


def test_handoff_with_resolvable_refs_accepted():
    h = child_handoff(
        artifacts=(ArtifactRef(artifact_id="art-1"),),
        evidence=(EvidenceRef(evidence_id="ev-1"),),
    )
    resolver = FakeResolver(artifacts={"art-1"}, evidence={"ev-1"})
    assert validate_handoff(parent_ctx(), h, resolver=resolver) is h


def test_unresolvable_artifact_rejected():
    h = child_handoff(artifacts=(ArtifactRef(artifact_id="art-x"),))
    resolver = FakeResolver(artifacts=set())
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h, resolver=resolver)
    assert any("art-x" in r for r in ei.value.reasons)


def test_unresolvable_evidence_rejected():
    h = child_handoff(evidence=(EvidenceRef(evidence_id="ev-x"),))
    resolver = FakeResolver(evidence=set())
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h, resolver=resolver)
    assert any("ev-x" in r for r in ei.value.reasons)


def test_refs_without_resolver_fail_closed():
    h = child_handoff(artifacts=(ArtifactRef(artifact_id="art-1"),))
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h)  # no resolver
    assert any("resolver" in r.lower() for r in ei.value.reasons)


def test_parent_task_mismatch_rejected():
    h = child_handoff(parent_task_id="some-other-task")
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h)
    assert any("parent_task_id" in r for r in ei.value.reasons)


def test_handoff_closing_parent_task_rejected():
    h = child_handoff(task_id="parent-task")
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h)
    assert any("itself" in r for r in ei.value.reasons)


def test_self_handoff_rejected():
    h = child_handoff(from_agent_id="same", to_agent_id="same")
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h)
    assert any("self-handoff" in r for r in ei.value.reasons)


def test_non_terminal_handoff_rejected():
    h = child_handoff(status=HandoffStatus.IN_PROGRESS)
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h)
    assert any("terminal" in r for r in ei.value.reasons)


def test_succeeded_with_unresolved_criteria_rejected():
    h = child_handoff(unresolved_criteria=("criterion-b",))
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h)
    assert any("unresolved" in r for r in ei.value.reasons)


def test_partial_success_with_unresolved_accepted():
    h = child_handoff(
        status=HandoffStatus.PARTIALLY_SUCCEEDED,
        unresolved_criteria=("criterion-b",),
    )
    assert validate_handoff(parent_ctx(), h) is h


def test_criteria_outside_parent_grant_rejected():
    pctx = parent_ctx(parameters={"acceptance_criteria": ["criterion-a"]})
    h = child_handoff(acceptance_criteria=("criterion-a", "criterion-z"))
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(pctx, h)
    assert any("criterion-z" in r for r in ei.value.reasons)


def test_criteria_within_parent_grant_accepted():
    pctx = parent_ctx(
        parameters={"acceptance_criteria": ["criterion-a", "criterion-b"]}
    )
    h = child_handoff()
    assert validate_handoff(pctx, h) is h


def test_approval_required_without_verifier_fails_closed():
    h = child_handoff(
        status=HandoffStatus.APPROVAL_REQUIRED,
        approval_ref="appr-1",
        unresolved_criteria=("criterion-a",),
    )
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h)
    assert any("ApprovalVerifier" in r for r in ei.value.reasons)


def test_approval_required_with_verified_approval_accepted():
    h = child_handoff(
        status=HandoffStatus.APPROVAL_REQUIRED,
        approval_ref="appr-1",
        unresolved_criteria=("criterion-a",),
    )
    verifier = FakeApprovals(valid={"appr-1"})
    assert (
        validate_handoff(parent_ctx(), h, approval_verifier=verifier) is h
    )


def test_approval_required_with_rejected_approval_fails():
    h = child_handoff(
        status=HandoffStatus.APPROVAL_REQUIRED,
        approval_ref="appr-bogus",
        unresolved_criteria=("criterion-a",),
    )
    verifier = FakeApprovals(valid={"appr-1"})
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h, approval_verifier=verifier)
    assert any("appr-bogus" in r for r in ei.value.reasons)


def test_multiple_violations_collected():
    """One raise carries every reason — no fail-fast."""
    h = child_handoff(
        parent_task_id="wrong-parent",
        status=HandoffStatus.IN_PROGRESS,
        artifacts=(ArtifactRef(artifact_id="art-x"),),
    )
    with pytest.raises(HandoffValidationError) as ei:
        validate_handoff(parent_ctx(), h, resolver=FakeResolver())
    text = " ".join(ei.value.reasons)
    assert "parent_task_id" in text
    assert "terminal" in text
    assert "art-x" in text


def test_type_errors():
    with pytest.raises(TypeError):
        validate_handoff(object(), child_handoff())
    with pytest.raises(TypeError):
        validate_handoff(parent_ctx(), object())
