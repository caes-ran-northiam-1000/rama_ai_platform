"""Response-pipeline hooks for Sydney.

These functions should be called after generation and before the response is
returned to the client. They enforce source discipline without pretending that
a citation proves factual entailment.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from sydney_citations import CitationValidator
from sydney_conflicts import ConflictDetector
from sydney_retrieval import RetrievedRecord


def build_generation_context(
    question: str,
    records: Sequence[Mapping[str, Any]],
    conversation_context: str = "",
) -> str:
    context = []
    if conversation_context:
        context.append("Conversation context:\n" + conversation_context.strip())
    context.append(
        "Retrieved knowledge records:\n"
        + "\n".join(
            f"[{record.get('id')}] {record.get('text', '')}" for record in records
        )
    )
    context.append(
        "Instructions:\n"
        "- Prefer retrieved records when relevant.\n"
        "- Cite only supplied record IDs using [record_id].\n"
        "- Never invent citations, quotations, or sources.\n"
        "- Clearly distinguish record-supported claims from general knowledge.\n"
        "- If evidence is insufficient, say so briefly."
    )
    return "\n\n".join(context)


def validate_generated_answer(
    answer: str,
    records: Sequence[Mapping[str, Any]],
    require_citation: bool = False,
) -> dict[str, Any]:
    allowed_ids = [str(record.get("id")) for record in records if record.get("id")]
    validator = CitationValidator(
        allowed_ids=allowed_ids,
        require_at_least_one=require_citation,
    )
    report = validator.validate(answer)

    detector = ConflictDetector()
    conflicts = detector.detect(
        [
            RetrievedRecord(
                id=str(record["id"]),
                text=str(record.get("text") or ""),
                collection=str(record.get("collection") or "default"),
            )
            for record in records
            if record.get("id")
        ]
    )

    return {
        "answer": answer,
        "citation_report": report.as_dict(),
        "conflicts": [conflict.as_dict() for conflict in conflicts],
        "source_ids": allowed_ids,
        "delivery_allowed": report.valid,
        "review_required": bool(conflicts),
    }


def should_abstain(
    records: Sequence[Mapping[str, Any]],
    minimum_sources: int = 1,
    minimum_score: float = 0.0,
) -> bool:
    """Conservative abstention signal for low-evidence requests."""
    if len(records) < minimum_sources:
        return True
    if minimum_score <= 0:
        return False
    return all(float(record.get("score") or 0.0) < minimum_score for record in records)
