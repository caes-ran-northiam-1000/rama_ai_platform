from __future__ import annotations

class EvaluationEngine:
    def review(self, answer: str, retrieved: list[dict]) -> dict:
        flags = []
        if not answer.strip():
            flags.append("empty_answer")
        if not retrieved:
            flags.append("no_retrieved_support")
        if any(phrase in answer.casefold() for phrase in ("the quote is", "exact words", '"')) and not retrieved:
            flags.append("possible_unsourced_quote")
        return {"flags": flags, "source_count": len(retrieved), "answer_characters": len(answer),
                "scope_note": "This rule-based review is a checklist, not a measure of truth or philosophical correctness."}
