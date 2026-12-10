"""Agent handoff tests — status integrity validation."""
from __future__ import annotations

import pytest

from rama_server.v5.agents.handoff import (
    AgentHandoff,
    ArtifactRef,
    EvidenceRef,
    HandoffStatus,
    HandoffValidationError,
)


def artifact(aid: str = "art-1") -> ArtifactRef:
    return ArtifactRef(artifact_id=aid, kind="report", version=1)


def handoff(**kw) -> AgentHandoff:
    base = dict(
        handoff_id="h1",
        from_agent_id="child-1",
        to_agent_id="parent-1",
        task_id="task-1",
        status=HandoffStatus.SUCCEEDED,
        summary="done",
        artifacts=(artifact(),),
        evidence=(EvidenceRef(evidence_id="ev-1", claim_id="cl-1"),),
        acceptance_criteria=("criterion-a", "criterion-b"),
        unresolved_criteria=(),
    )
    base.update(kw)
    return AgentHandoff(**base)


def test_valid_succeeded_handoff():
    h = handoff()
    h.validate()  # no raise
    assert h.is_terminal


def test_succeeded_with_unresolved_criteria_rejected():
    h = handoff(unresolved_criteria=("criterion-b",))
    with pytest.raises(HandoffValidationError) as ei:
        h.validate()
    assert any("unresolved" in r for r in ei.value.reasons)


def test_partial_success_may_have_unresolved():
    h = handoff(
        status=HandoffStatus.PARTIALLY_SUCCEEDED,
        unresolved_criteria=("criterion-b",),
    )
    h.validate()


def test_failed_may_have_unresolved():
    h = handoff(
        status=HandoffStatus.FAILED,
        summary="could not finish",
        unresolved_criteria=("criterion-a", "criterion-b"),
    )
    h.validate()


def test_approval_required_needs_reference():
    h = handoff(status=HandoffStatus.APPROVAL_REQUIRED, approval_ref=None)
    with pytest.raises(HandoffValidationError) as ei:
        h.validate()
    assert any("approval_ref" in r for r in ei.value.reasons)


def test_approval_required_with_reference_valid():
    h = handoff(
        status=HandoffStatus.APPROVAL_REQUIRED,
        approval_ref="appr-123",
        unresolved_criteria=("criterion-a",),
    )
    h.validate()


def test_pending_is_not_terminal():
    h = handoff(status=HandoffStatus.PENDING, summary="")
    assert not h.is_terminal
    h.validate()


def test_unresolved_must_be_subset_of_criteria():
    with pytest.raises(ValueError, match="subset"):
        handoff(unresolved_criteria=("criterion-zzz",))


def test_status_coerced_from_string():
    h = handoff(status="succeeded")  # type: ignore[arg-type]
    assert h.status is HandoffStatus.SUCCEEDED


def test_bad_status_rejected():
    with pytest.raises(ValueError):
        handoff(status="bogus")  # type: ignore[arg-type]


def test_required_ids_non_empty():
    for field in ("handoff_id", "from_agent_id", "to_agent_id", "task_id"):
        with pytest.raises(ValueError):
            handoff(**{field: "  "})


def test_artifact_and_evidence_validation():
    with pytest.raises(ValueError):
        ArtifactRef(artifact_id="")
    with pytest.raises(ValueError):
        ArtifactRef(artifact_id="a", version=0)
    with pytest.raises(ValueError):
        EvidenceRef(evidence_id="")
