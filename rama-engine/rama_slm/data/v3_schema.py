"""Strict structural and semantic validation for Rama Data V3 records."""
from __future__ import annotations

import re
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Iterable


SCHEMA_VERSION = "rama.data.v3"
RECORD_TYPES = {
    "knowledge.qa",
    "knowledge.source_passage",
    "conversation.sft",
    "preference.dpo",
    "classification.example",
    "feedback.correction",
}
ELIGIBILITY_TASKS = {"retrieval", "sft", "dpo", "classification"}
REVIEW_STATES = {"unreviewed", "in_review", "approved", "rejected", "needs_revision"}
VERIFICATION_STATES = {"verified", "partially_verified", "unverified", "not_applicable"}
RIGHTS_STATES = {"known_permitted", "restricted", "unknown", "not_applicable"}
LIFECYCLE_STATES = {"active", "superseded", "withdrawn", "duplicate", "quarantined"}
SPLITS = {"train", "validation", "test"}

_REQUIRED_ENVELOPE_FIELDS = {
    "schema_version",
    "record_id",
    "record_type",
    "content",
    "classification",
    "provenance",
    "quality",
    "dataset",
    "eligibility",
    "lifecycle",
}
_OPTIONAL_ENVELOPE_FIELDS = {"extensions"}
_CLASSIFICATION_LIST_FIELDS = {
    "domains", "domain", "topics", "subtopics", "concepts", "traditions", "tags",
}


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _has_value(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    if type(value) in {int, float}:
        return _finite_number(value)
    return True


def _finite_number(value: object) -> bool:
    if type(value) not in {int, float}:
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _is_datetime(value: object) -> bool:
    if not _is_text(value):
        return False
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _message_list(value: object, path: str, errors: list[str], *, roles: set[str]) -> list[dict]:
    if not isinstance(value, list) or not value:
        errors.append(f"{path}: must be a non-empty array")
        return []
    messages: list[dict] = []
    for index, message in enumerate(value):
        item_path = f"{path}[{index}]"
        if not isinstance(message, dict):
            errors.append(f"{item_path}: must be an object")
            continue
        role = message.get("role")
        if not isinstance(role, str) or role not in roles:
            errors.append(f"{item_path}.role: unsupported role")
        if not _is_text(message.get("content")):
            errors.append(f"{item_path}.content: must be non-empty text")
        extra = set(message) - {"role", "content"}
        if extra:
            errors.append(f"{item_path}: unknown fields: {', '.join(sorted(extra))}")
        messages.append(message)
    return messages


def _validate_conversation(content: dict, errors: list[str]) -> None:
    messages = _message_list(
        content.get("messages"),
        "content.messages",
        errors,
        roles={"system", "user", "assistant"},
    )
    roles = [message.get("role") for message in messages]
    conversation_roles = [role for role in roles if role != "system"]
    if not conversation_roles:
        errors.append("content.messages: must contain a user and assistant turn")
    else:
        if conversation_roles[0] != "user":
            errors.append("content.messages: first non-system turn must be user")
        if conversation_roles[-1] != "assistant":
            errors.append("content.messages: final turn must be assistant")
        if any(left == right for left, right in zip(conversation_roles, conversation_roles[1:])):
            errors.append("content.messages: user and assistant turns must alternate")
    targets = content.get("target_turn_indices")
    if targets is not None:
        if not isinstance(targets, list) or not targets:
            errors.append("content.target_turn_indices: must be a non-empty array when supplied")
        elif any(type(index) is not int or index < 0 or index >= len(messages) for index in targets):
            errors.append("content.target_turn_indices: indices must refer to existing messages")
        elif len(targets) != len(set(targets)):
            errors.append("content.target_turn_indices: indices must be unique")
        else:
            for index in targets:
                if messages[index].get("role") != "assistant":
                    errors.append("content.target_turn_indices: targets must select assistant messages")
                    break


def _validate_content(record_type: str, content: object, errors: list[str]) -> None:
    if not isinstance(content, dict):
        errors.append("content: must be an object")
        return

    if record_type == "knowledge.qa":
        allowed = {"question", "answer", "context", "answer_type", "answer_variants", "source_record_ids", "concept_ids"}
        for field in ("question", "answer"):
            if not _is_text(content.get(field)):
                errors.append(f"content.{field}: must be non-empty text")
        for field in ("context", "answer_type"):
            value = content.get(field)
            if value is not None and not _is_text(value):
                errors.append(f"content.{field}: must be non-empty text or null")
        variants = content.get("answer_variants", [])
        if not isinstance(variants, list):
            errors.append("content.answer_variants: must be an array")
        else:
            for index, variant in enumerate(variants):
                if not isinstance(variant, dict) or not _is_text(variant.get("answer")):
                    errors.append(f"content.answer_variants[{index}]: must contain non-empty answer text")
                elif set(variant) - {"label", "answer", "source_record_ids"}:
                    errors.append(f"content.answer_variants[{index}]: contains unknown fields")
        for field in ("source_record_ids", "concept_ids"):
            if field in content and not _string_list(content[field]):
                errors.append(f"content.{field}: must be an array of non-empty strings")
    elif record_type == "knowledge.source_passage":
        allowed = {"text", "abstract", "locator", "source_record_id", "passage_location", "extraction_context"}
        if not any(_is_text(content.get(field)) for field in ("text", "abstract", "locator")):
            errors.append("content: at least one of text, abstract, or locator must be non-empty")
        for field in ("text", "abstract", "locator", "source_record_id", "passage_location", "extraction_context"):
            value = content.get(field)
            if value is not None and not _is_text(value):
                errors.append(f"content.{field}: must be non-empty text or null")
    elif record_type == "conversation.sft":
        allowed = {"messages", "conversation_id", "target_turn_indices"}
        _validate_conversation(content, errors)
        if "conversation_id" in content and not _is_text(content["conversation_id"]):
            errors.append("content.conversation_id: must be non-empty text")
    elif record_type == "preference.dpo":
        allowed = {"prompt", "chosen", "rejected", "rationale", "issue_labels"}
        prompt = _message_list(
            content.get("prompt"),
            "content.prompt",
            errors,
            roles={"system", "user", "assistant"},
        )
        prompt_roles = [message.get("role") for message in prompt if message.get("role") != "system"]
        if prompt_roles and (
            prompt_roles[0] != "user"
            or prompt_roles[-1] != "user"
            or any(left == right for left, right in zip(prompt_roles, prompt_roles[1:]))
        ):
            errors.append("content.prompt: non-system turns must alternate and end with user")
        chosen = _message_list(content.get("chosen"), "content.chosen", errors, roles={"assistant"})
        rejected = _message_list(content.get("rejected"), "content.rejected", errors, roles={"assistant"})
        if chosen and rejected:
            chosen_text = [message.get("content") for message in chosen]
            rejected_text = [message.get("content") for message in rejected]
            if chosen_text == rejected_text:
                errors.append("content.chosen: must differ from content.rejected")
        if "rationale" in content and content["rationale"] is not None and not _is_text(content["rationale"]):
            errors.append("content.rationale: must be non-empty text or null")
        if "issue_labels" in content and not _string_list(content["issue_labels"]):
            errors.append("content.issue_labels: must be an array of non-empty strings")
    elif record_type == "classification.example":
        allowed = {"task", "task_version", "input", "target", "label_set_version", "split_group"}
        for field in ("task", "task_version", "label_set_version"):
            if not _is_text(content.get(field)):
                errors.append(f"content.{field}: must be non-empty text")
        if not _has_value(content.get("input")):
            errors.append("content.input: must be supplied")
        if not _has_value(content.get("target")):
            errors.append("content.target: must be supplied")
        if "split_group" in content and not _is_text(content["split_group"]):
            errors.append("content.split_group: must be non-empty text")
    elif record_type == "feedback.correction":
        allowed = {"question", "context", "generated_answer", "run_id", "correction", "rating", "author", "consent", "submitted_at"}
        if not _is_text(content.get("question")):
            errors.append("content.question: must be non-empty text")
        for field in ("context", "generated_answer", "run_id", "correction", "author", "submitted_at"):
            value = content.get(field)
            if value is not None and not _is_text(value):
                errors.append(f"content.{field}: must be non-empty text or null")
        if content.get("submitted_at") is not None and not _is_datetime(content["submitted_at"]):
            errors.append("content.submitted_at: must be an ISO 8601 timestamp with timezone or null")
        if content.get("rating") is not None and not _finite_number(content["rating"]):
            errors.append("content.rating: must be a finite number or null")
        if content.get("consent") is not None and type(content["consent"]) is not bool:
            errors.append("content.consent: must be boolean or null")
        if not _is_text(content.get("correction")) and content.get("rating") is None:
            errors.append("content: correction or rating is required")
    else:
        return

    extra = set(content) - allowed
    if extra:
        errors.append(f"content: unknown fields: {', '.join(sorted(extra))}")


def _string_list(value: object) -> bool:
    return isinstance(value, list) and all(_is_text(item) for item in value)


def _validate_envelope(record: dict, errors: list[str]) -> None:
    if record.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version: must equal 'rama.data.v3'")
    if not _is_text(record.get("record_id")):
        errors.append("record_id: must be non-empty text")
    record_type = record.get("record_type")
    if not isinstance(record_type, str) or record_type not in RECORD_TYPES:
        errors.append("record_type: unsupported record type")
    if isinstance(record_type, str) and record_type in RECORD_TYPES:
        _validate_content(record_type, record.get("content"), errors)

    classification = record.get("classification")
    if not isinstance(classification, dict):
        errors.append("classification: must be an object")
    else:
        extra = set(classification) - (_CLASSIFICATION_LIST_FIELDS | {"language"})
        if extra:
            errors.append(f"classification: unknown fields: {', '.join(sorted(extra))}")
        language = classification.get("language")
        if language is not None and not _is_text(language):
            errors.append("classification.language: must be non-empty text or null")
        if "domain" in classification and "domains" in classification:
            errors.append("classification: use either domain or domains, not both")
        for field in _CLASSIFICATION_LIST_FIELDS:
            if field in classification and not _string_list(classification[field]):
                errors.append(f"classification.{field}: must be an array of non-empty strings")

    provenance = record.get("provenance")
    if not isinstance(provenance, dict):
        errors.append("provenance: must be an object")
    else:
        extra = set(provenance) - {
            "sources", "verification_status", "rights_status", "transformations",
            "authors", "created_at", "rights_license", "rights_attestation",
        }
        if extra:
            errors.append(f"provenance: unknown fields: {', '.join(sorted(extra))}")
        sources = provenance.get("sources")
        if not isinstance(sources, list) or any(not isinstance(source, dict) for source in sources):
            errors.append("provenance.sources: must be an array of source-reference objects")
        authors = provenance.get("authors", [])
        if not isinstance(authors, list) or any(not isinstance(author, dict) for author in authors):
            errors.append("provenance.authors: must be an array of author objects")
        attestation = provenance.get("rights_attestation")
        if attestation is not None:
            if not isinstance(attestation, dict):
                errors.append("provenance.rights_attestation: must be an object or null")
            else:
                required = {
                    "license", "evidence_path", "evidence_sha256",
                    "permitted_uses", "reviewer", "reviewed_at",
                }
                missing = required - set(attestation)
                extra = set(attestation) - required
                if missing:
                    errors.append(
                        "provenance.rights_attestation: missing fields: "
                        + ", ".join(sorted(missing))
                    )
                if extra:
                    errors.append(
                        "provenance.rights_attestation: unknown fields: "
                        + ", ".join(sorted(extra))
                    )
                for field in ("license", "evidence_path", "reviewer"):
                    if not _is_text(attestation.get(field)):
                        errors.append(
                            f"provenance.rights_attestation.{field}: must be non-empty text"
                        )
                digest = attestation.get("evidence_sha256")
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    errors.append(
                        "provenance.rights_attestation.evidence_sha256: "
                        "must be a lowercase SHA-256 digest"
                    )
                if not _string_list(attestation.get("permitted_uses")):
                    errors.append(
                        "provenance.rights_attestation.permitted_uses: "
                        "must be an array of non-empty strings"
                    )
                elif not set(attestation["permitted_uses"]) <= ELIGIBILITY_TASKS:
                    errors.append(
                        "provenance.rights_attestation.permitted_uses: "
                        "contains an unsupported task"
                    )
                if not _is_datetime(attestation.get("reviewed_at")):
                    errors.append(
                        "provenance.rights_attestation.reviewed_at: "
                        "must be an ISO 8601 timestamp with timezone"
                    )
        if provenance.get("rights_status") == "known_permitted" and not isinstance(attestation, dict):
            errors.append(
                "provenance.rights_attestation: required when rights_status is known_permitted"
            )
        license_value = provenance.get("rights_license")
        if license_value is not None and not _is_text(license_value):
            errors.append("provenance.rights_license: must be non-empty text or null")
        if provenance.get("created_at") is not None and not _is_datetime(provenance["created_at"]):
            errors.append("provenance.created_at: must be an ISO 8601 timestamp with timezone or null")
        for field, states in (
            ("verification_status", VERIFICATION_STATES),
            ("rights_status", RIGHTS_STATES),
        ):
            value = provenance.get(field)
            if value is not None and (not isinstance(value, str) or value not in states):
                errors.append(f"provenance.{field}: unsupported state or null")
        transformations = provenance.get("transformations", [])
        if not _string_list(transformations):
            errors.append("provenance.transformations: must be an array of non-empty strings")

    quality = record.get("quality")
    if not isinstance(quality, dict):
        errors.append("quality: must be an object")
    else:
        extra = set(quality) - {"status", "reviewer", "reviewed_at", "overall_score", "dimensions", "evaluations"}
        if extra:
            errors.append(f"quality: unknown fields: {', '.join(sorted(extra))}")
        status = quality.get("status")
        if status is not None and (not isinstance(status, str) or status not in REVIEW_STATES):
            errors.append("quality.status: unsupported state or null")
        for field in ("reviewer", "reviewed_at"):
            value = quality.get(field)
            if value is not None and not _is_text(value):
                errors.append(f"quality.{field}: must be non-empty text or null")
        if quality.get("reviewed_at") is not None and not _is_datetime(quality["reviewed_at"]):
            errors.append("quality.reviewed_at: must be an ISO 8601 timestamp with timezone or null")
        score = quality.get("overall_score")
        if score is not None and not _finite_number(score):
            errors.append("quality.overall_score: must be a finite number or null")
        for field in ("dimensions", "evaluations"):
            if field in quality and not isinstance(quality[field], dict):
                errors.append(f"quality.{field}: must be an object")
        evaluations = quality.get("evaluations")
        if isinstance(evaluations, dict):
            extra_evaluations = set(evaluations) - {
                "answer_quality", "source_verification", "task_approvals",
            }
            if extra_evaluations:
                errors.append(
                    "quality.evaluations: unknown fields: "
                    + ", ".join(sorted(extra_evaluations))
                )
            for name in ("answer_quality", "source_verification"):
                review = evaluations.get(name)
                if review is None:
                    continue
                if not isinstance(review, dict):
                    errors.append(f"quality.evaluations.{name}: must be an object")
                    continue
                allowed = {
                    "status", "reviewer", "reviewed_at", "notes", "criteria",
                    "evidence_path", "evidence_sha256",
                }
                extra = set(review) - allowed
                if extra:
                    errors.append(
                        f"quality.evaluations.{name}: unknown fields: "
                        + ", ".join(sorted(extra))
                    )
                for field in ("status", "reviewer", "reviewed_at", "notes"):
                    value = review.get(field)
                    if value is not None and not _is_text(value):
                        errors.append(
                            f"quality.evaluations.{name}.{field}: must be non-empty text or null"
                        )
                if review.get("reviewed_at") is not None and not _is_datetime(review["reviewed_at"]):
                    errors.append(
                        f"quality.evaluations.{name}.reviewed_at: "
                        "must be an ISO 8601 timestamp with timezone"
                    )
                criteria = review.get("criteria")
                if criteria is not None and not isinstance(criteria, dict):
                    errors.append(f"quality.evaluations.{name}.criteria: must be an object")
                evidence_path = review.get("evidence_path")
                evidence_digest = review.get("evidence_sha256")
                if evidence_path is not None and not _is_text(evidence_path):
                    errors.append(
                        f"quality.evaluations.{name}.evidence_path: must be non-empty text"
                    )
                if evidence_digest is not None and (
                    not isinstance(evidence_digest, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", evidence_digest)
                ):
                    errors.append(
                        f"quality.evaluations.{name}.evidence_sha256: "
                        "must be a lowercase SHA-256 digest"
                    )
            task_approvals = evaluations.get("task_approvals")
            if task_approvals is not None:
                if not isinstance(task_approvals, dict):
                    errors.append("quality.evaluations.task_approvals: must be an object")
                else:
                    extra_tasks = set(task_approvals) - ELIGIBILITY_TASKS
                    if extra_tasks:
                        errors.append(
                            "quality.evaluations.task_approvals: unsupported tasks: "
                            + ", ".join(sorted(extra_tasks))
                        )
                    for task, approval in task_approvals.items():
                        if not isinstance(approval, dict):
                            errors.append(
                                f"quality.evaluations.task_approvals.{task}: must be an object"
                            )
                            continue
                        if set(approval) - {"status", "reviewer", "reviewed_at", "rationale"}:
                            errors.append(
                                f"quality.evaluations.task_approvals.{task}: unknown fields"
                            )
                        for field in ("status", "reviewer", "reviewed_at", "rationale"):
                            value = approval.get(field)
                            if value is not None and not _is_text(value):
                                errors.append(
                                    f"quality.evaluations.task_approvals.{task}.{field}: "
                                    "must be non-empty text or null"
                                )
                        if approval.get("reviewed_at") is not None and not _is_datetime(
                            approval["reviewed_at"]
                        ):
                            errors.append(
                                f"quality.evaluations.task_approvals.{task}.reviewed_at: "
                                "must be an ISO 8601 timestamp with timezone"
                            )

    dataset = record.get("dataset")
    if not isinstance(dataset, dict):
        errors.append("dataset: must be an object")
    else:
        extra = set(dataset) - {
            "dataset_id", "collection", "lineage", "release_id", "source_group",
            "duplicate_group", "split",
        }
        if extra:
            errors.append(f"dataset: unknown fields: {', '.join(sorted(extra))}")
        for field in ("dataset_id", "collection", "release_id", "source_group", "duplicate_group"):
            value = dataset.get(field)
            if value is not None and not _is_text(value):
                errors.append(f"dataset.{field}: must be non-empty text or null")
        if "lineage" in dataset and not _string_list(dataset["lineage"]):
            errors.append("dataset.lineage: must be an array of non-empty strings")
        split = dataset.get("split")
        if split is not None and (not isinstance(split, str) or split not in SPLITS):
            errors.append("dataset.split: must be train, validation, test, or null")

    eligibility = record.get("eligibility")
    if not isinstance(eligibility, dict):
        errors.append("eligibility: must be an object")
    else:
        extra = set(eligibility) - ELIGIBILITY_TASKS
        missing = ELIGIBILITY_TASKS - set(eligibility)
        if extra:
            errors.append(f"eligibility: unknown tasks: {', '.join(sorted(extra))}")
        if missing:
            errors.append(f"eligibility: missing tasks: {', '.join(sorted(missing))}")
        for task in ELIGIBILITY_TASKS & set(eligibility):
            decision = eligibility[task]
            path = f"eligibility.{task}"
            if not isinstance(decision, dict):
                errors.append(f"{path}: must be an object")
                continue
            decision_extra = set(decision) - {
                "eligible", "reason_codes", "policy_version", "decision_source", "reviewer",
            }
            if decision_extra:
                errors.append(f"{path}: unknown fields: {', '.join(sorted(decision_extra))}")
            if type(decision.get("eligible")) is not bool:
                errors.append(f"{path}.eligible: must be boolean")
            if not _string_list(decision.get("reason_codes")):
                errors.append(f"{path}.reason_codes: must be an array of non-empty strings")
            elif decision.get("eligible") is True and decision["reason_codes"]:
                errors.append(f"{path}: eligible decisions must not contain blocking reason codes")
            elif decision.get("eligible") is False and not decision["reason_codes"]:
                errors.append(f"{path}: ineligible decisions require a reason code")
            if not _is_text(decision.get("policy_version")):
                errors.append(f"{path}.policy_version: must be non-empty text")
            for field in ("decision_source", "reviewer"):
                value = decision.get(field)
                if value is not None and not _is_text(value):
                    errors.append(f"{path}.{field}: must be non-empty text or null")

    lifecycle = record.get("lifecycle")
    if not isinstance(lifecycle, dict):
        errors.append("lifecycle: must be an object")
    else:
        extra = set(lifecycle) - {"status", "replacement_record_id", "duplicate_of", "changed_at", "changed_by", "reason"}
        if extra:
            errors.append(f"lifecycle: unknown fields: {', '.join(sorted(extra))}")
        status = lifecycle.get("status")
        if not isinstance(status, str) or status not in LIFECYCLE_STATES:
            errors.append("lifecycle.status: unsupported or missing state")
        for field in ("replacement_record_id", "duplicate_of", "changed_at", "changed_by", "reason"):
            value = lifecycle.get(field)
            if value is not None and not _is_text(value):
                errors.append(f"lifecycle.{field}: must be non-empty text or null")
        if lifecycle.get("changed_at") is not None and not _is_datetime(lifecycle["changed_at"]):
            errors.append("lifecycle.changed_at: must be an ISO 8601 timestamp with timezone or null")

    if "extensions" in record and not isinstance(record["extensions"], dict):
        errors.append("extensions: must be an object")


def validate_record(record: object) -> list[str]:
    """Return stable, field-qualified diagnostics for one canonical record."""
    if not isinstance(record, dict):
        return ["record: must be an object"]
    errors: list[str] = []
    extra = set(record) - _REQUIRED_ENVELOPE_FIELDS - _OPTIONAL_ENVELOPE_FIELDS
    missing = _REQUIRED_ENVELOPE_FIELDS - set(record)
    if missing:
        errors.append(f"record: missing fields: {', '.join(sorted(missing))}")
    if extra:
        errors.append(f"record: unknown fields: {', '.join(sorted(extra))}")
    _validate_envelope(record, errors)
    return errors


def validate_records(records: Iterable[object]) -> dict:
    """Validate a release in memory, including globally unique record IDs."""
    errors = []
    seen: set[str] = set()
    count = 0
    for line_number, record in enumerate(records, 1):
        count += 1
        record_id = record.get("record_id") if isinstance(record, dict) else None
        record_errors = validate_record(record)
        if isinstance(record_id, str):
            if record_id in seen:
                record_errors.append("record_id: duplicate within release")
            seen.add(record_id)
        if record_errors:
            errors.append({"line": line_number, "record_id": record_id, "errors": record_errors})
    return {"valid": not errors, "records": count, "errors": errors}


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_nonstandard_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant {value!r}")


def validate_jsonl(path: str | Path) -> dict:
    """Stream-validate a canonical JSONL file with line-numbered errors."""
    source = Path(path)
    errors = []
    seen: set[str] = set()
    records = 0
    try:
        handle = source.open("rb")
    except OSError as exc:
        return {
            "valid": False,
            "records": 0,
            "errors": [{
                "line": None,
                "record_id": None,
                "errors": [f"file: cannot read {source}: {exc}"],
            }],
        }

    with handle:
        for line_number, raw_line in enumerate(handle, 1):
            if not raw_line.strip():
                continue
            records += 1
            try:
                line = raw_line.decode("utf-8")
            except UnicodeDecodeError as exc:
                errors.append({
                    "line": line_number,
                    "record_id": None,
                    "errors": [f"jsonl: invalid UTF-8: {exc}"],
                })
                continue
            try:
                record = json.loads(
                    line,
                    object_pairs_hook=_reject_duplicate_keys,
                    parse_constant=_reject_nonstandard_constant,
                )
            except (json.JSONDecodeError, ValueError) as exc:
                errors.append({"line": line_number, "record_id": None, "errors": [f"json: {exc}"]})
                continue
            record_id = record.get("record_id") if isinstance(record, dict) else None
            record_errors = validate_record(record)
            if isinstance(record_id, str):
                if record_id in seen:
                    record_errors.append("record_id: duplicate within release")
                seen.add(record_id)
            if record_errors:
                errors.append({"line": line_number, "record_id": record_id, "errors": record_errors})
    return {"valid": not errors, "records": records, "errors": errors}
