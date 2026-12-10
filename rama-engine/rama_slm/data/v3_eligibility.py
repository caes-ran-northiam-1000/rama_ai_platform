"""Conservative, task-specific eligibility policy for Rama Data V3."""
from __future__ import annotations

import re
from typing import Any


ELIGIBILITY_POLICY_VERSION = "rama.data.v3.eligibility.v3"
REVIEW_AUTHORITY = "Ramai01"
TASK_RECORD_TYPES = {
    "retrieval": {"knowledge.qa", "knowledge.source_passage"},
    "sft": {"knowledge.qa", "conversation.sft"},
    "dpo": {"preference.dpo"},
    "classification": {"classification.example"},
}


def _approved_review(
    value: object,
    *,
    reviewer: str | None = None,
    accepted_statuses: tuple[str, ...] = ("approved",),
) -> bool:
    if not isinstance(value, dict) or value.get("status") not in accepted_statuses:
        return False
    if not isinstance(value.get("reviewer"), str) or not value["reviewer"].strip():
        return False
    if reviewer is not None and value["reviewer"] != reviewer:
        return False
    reviewed_at = value.get("reviewed_at")
    return isinstance(reviewed_at, str) and bool(reviewed_at.strip())


def _valid_rights_attestation(value: object, task: str, reviewer: str | None) -> bool:
    if not isinstance(value, dict):
        return False
    if not all(isinstance(value.get(field), str) and value[field].strip() for field in (
        "license", "evidence_path", "evidence_sha256", "reviewer", "reviewed_at",
    )):
        return False
    if reviewer is not None and value["reviewer"] != reviewer:
        return False
    if not re.fullmatch(r"[0-9a-f]{64}", value["evidence_sha256"]):
        return False
    permitted_uses = value.get("permitted_uses")
    return isinstance(permitted_uses, list) and task in permitted_uses


def calculate_eligibility(record: object) -> dict[str, dict[str, Any]]:
    """Recompute all task decisions; stored eligibility flags are never inputs."""
    if not isinstance(record, dict):
        raise TypeError("A V3 record must be an object.")

    record_type = record.get("record_type")
    classification = record.get("classification")
    provenance = record.get("provenance")
    quality = record.get("quality")
    lifecycle = record.get("lifecycle")
    evaluations = quality.get("evaluations") if isinstance(quality, dict) else None
    evaluations = evaluations if isinstance(evaluations, dict) else {}
    reviewer = quality.get("reviewer") if isinstance(quality, dict) else None
    reviewer = reviewer if isinstance(reviewer, str) and reviewer.strip() else None

    common_reasons: list[str] = []
    if reviewer != REVIEW_AUTHORITY:
        common_reasons.append("review_authority_mismatch")
    if not isinstance(lifecycle, dict) or lifecycle.get("status") != "active":
        common_reasons.append("record_not_active")

    if not isinstance(quality, dict) or quality.get("status") != "approved":
        common_reasons.append("awaiting_human_review")
    elif not quality.get("reviewer") or not quality.get("reviewed_at"):
        common_reasons.append("approval_audit_missing")
    if not _approved_review(evaluations.get("answer_quality"), reviewer=reviewer):
        common_reasons.append("answer_quality_not_approved")

    if not isinstance(provenance, dict) or provenance.get("rights_status") != "known_permitted":
        common_reasons.append("rights_not_confirmed")

    sources = provenance.get("sources") if isinstance(provenance, dict) else None
    source_verification_required = (
        record_type == "knowledge.source_passage"
        or (isinstance(sources, list) and bool(sources))
    )
    if source_verification_required:
        source_review = evaluations.get("source_verification")
        evidence_path = source_review.get("evidence_path") if isinstance(source_review, dict) else None
        evidence_sha256 = source_review.get("evidence_sha256") if isinstance(source_review, dict) else None
        if (
            not isinstance(provenance, dict)
            or provenance.get("verification_status") != "verified"
            or not _approved_review(
                source_review,
                reviewer=reviewer,
                accepted_statuses=("verified",),
            )
            or not isinstance(evidence_path, str)
            or not evidence_path.strip()
            or not isinstance(evidence_sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", evidence_sha256)
        ):
            common_reasons.append("source_not_verified")

    language = classification.get("language") if isinstance(classification, dict) else None
    if not isinstance(language, str) or not language.strip():
        common_reasons.append("language_unknown")
    elif language.strip().replace("_", "-").split("-", 1)[0].casefold() != "en":
        common_reasons.append("language_not_english")

    dimensions = quality.get("dimensions") if isinstance(quality, dict) else None
    privacy_flags = dimensions.get("privacy_flags") if isinstance(dimensions, dict) else None
    if privacy_flags:
        common_reasons.append("privacy_flags_unresolved")

    decisions: dict[str, dict[str, Any]] = {}
    for task, allowed_types in TASK_RECORD_TYPES.items():
        reasons = list(common_reasons)
        if not isinstance(record_type, str) or record_type not in allowed_types:
            reasons.insert(0, "record_type_not_allowed")

        if (
            isinstance(provenance, dict)
            and provenance.get("rights_status") == "known_permitted"
            and not _valid_rights_attestation(
                provenance.get("rights_attestation"), task, reviewer,
            )
        ):
            reasons.append("rights_evidence_missing_or_scope_mismatch")
        approvals = evaluations.get("task_approvals")
        task_review = approvals.get(task) if isinstance(approvals, dict) else None
        if not _approved_review(task_review, reviewer=reviewer):
            reasons.append("task_not_approved")

        if task == "sft" and record_type == "conversation.sft":
            content = record.get("content")
            messages = content.get("messages") if isinstance(content, dict) else None
            messages = messages if isinstance(messages, list) else []
            assistants = [
                index for index, message in enumerate(messages or [])
                if isinstance(message, dict) and message.get("role") == "assistant"
            ]
            selected = (
                content.get("target_turn_indices", assistants)
                if isinstance(content, dict) else []
            )
            if not assistants or not isinstance(selected, list) or not selected:
                reasons.append("missing_assistant_target")
            elif any(index not in assistants for index in selected):
                reasons.append("invalid_assistant_target")

        reasons = list(dict.fromkeys(reasons))
        decisions[task] = {
            "eligible": not reasons,
            "reason_codes": reasons,
            "policy_version": ELIGIBILITY_POLICY_VERSION,
            "decision_source": "policy",
            "reviewer": reviewer if isinstance(reviewer, str) and reviewer.strip() else None,
        }
    return decisions


def calculate_local_training_eligibility(
    record: object,
    task: str,
) -> dict[str, Any]:
    """Check local training compatibility, explicit restrictions, and privacy flags."""
    if not isinstance(record, dict):
        raise TypeError("A V3 record must be an object.")
    if task not in TASK_RECORD_TYPES:
        raise ValueError(f"Unsupported V3 task: {task!r}")

    reasons = []
    if record.get("record_type") not in TASK_RECORD_TYPES[task]:
        reasons.append("record_type_not_allowed")

    provenance = record.get("provenance")
    if isinstance(provenance, dict):
        if provenance.get("rights_status") == "restricted":
            reasons.append("rights_explicitly_restricted")
        attestation = provenance.get("rights_attestation")
        permitted_uses = attestation.get("permitted_uses") if isinstance(attestation, dict) else None
        if isinstance(permitted_uses, list) and task not in permitted_uses:
            reasons.append(f"{task}_not_permitted_by_attestation")

    quality = record.get("quality")
    dimensions = quality.get("dimensions") if isinstance(quality, dict) else None
    privacy_flags = dimensions.get("privacy_flags") if isinstance(dimensions, dict) else None
    if privacy_flags:
        reasons.append("privacy_flags_unresolved")

    if task == "sft" and record.get("record_type") == "conversation.sft":
        content = record.get("content")
        messages = content.get("messages") if isinstance(content, dict) else None
        messages = messages if isinstance(messages, list) else []
        assistants = [
            index for index, message in enumerate(messages)
            if isinstance(message, dict) and message.get("role") == "assistant"
        ]
        selected = content.get("target_turn_indices", assistants) if isinstance(content, dict) else []
        if not assistants or not isinstance(selected, list) or not selected:
            reasons.append("missing_assistant_target")
        elif any(index not in assistants for index in selected):
            reasons.append("invalid_assistant_target")

    if task == "retrieval":
        content = record.get("content")
        if not isinstance(content, dict):
            reasons.append("retrieval_content_missing")
        elif record.get("record_type") == "knowledge.qa":
            if not any(
                isinstance(content.get(field), str) and content[field].strip()
                for field in ("answer", "context")
            ):
                reasons.append("retrieval_text_missing")
        elif not any(
            isinstance(content.get(field), str) and content[field].strip()
            for field in ("text", "abstract", "locator")
        ):
            reasons.append("retrieval_text_missing")

    reasons = list(dict.fromkeys(reasons))
    return {
        "eligible": not reasons,
        "reason_codes": reasons,
        "decision_source": "local_training_compatibility",
    }


def apply_eligibility(record: dict) -> dict:
    """Replace the stored eligibility object with freshly calculated decisions."""
    record["eligibility"] = calculate_eligibility(record)
    return record
