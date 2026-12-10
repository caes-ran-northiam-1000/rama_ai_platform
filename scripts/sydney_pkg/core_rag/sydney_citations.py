"""Citation validation for generated Rama answers.

Sydney treats citations as review constraints, not proof of entailment. A
citation is valid only when its source ID was actually supplied to the model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_CITATION_RE = re.compile(r"\[([A-Za-z0-9_:.\-/]+)\]")


@dataclass
class CitationReport:
    citations: list[str] = field(default_factory=list)
    unknown_ids: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    malformed: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.unknown_ids and not self.malformed

    def as_dict(self) -> dict:
        return {
            "citations": self.citations,
            "unknown_ids": self.unknown_ids,
            "duplicates": self.duplicates,
            "malformed": self.malformed,
            "valid": self.valid,
        }


class CitationValidator:
    def __init__(
        self,
        allowed_ids: list[str] | set[str] | None = None,
        max_citations: int = 16,
        require_at_least_one: bool = False,
    ) -> None:
        self.allowed_ids = {str(value) for value in (allowed_ids or [])}
        self.max_citations = max_citations
        self.require_at_least_one = require_at_least_one

    def validate(self, answer: str) -> CitationReport:
        answer = answer or ""
        found = _CITATION_RE.findall(answer)
        report = CitationReport()

        seen: set[str] = set()
        for raw in found:
            citation = raw.strip()
            if not citation:
                report.malformed.append(raw)
                continue
            report.citations.append(citation)
            if citation in seen:
                report.duplicates.append(citation)
            seen.add(citation)
            if self.allowed_ids and citation not in self.allowed_ids:
                report.unknown_ids.append(citation)

        if len(report.citations) > self.max_citations:
            report.malformed.append(f"too_many_citations:{len(report.citations)}")
        if self.require_at_least_one and not report.citations:
            report.malformed.append("missing_required_citation")
        return report
