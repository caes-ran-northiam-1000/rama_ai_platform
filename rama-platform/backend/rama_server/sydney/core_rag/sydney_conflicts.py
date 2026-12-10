"""Cross-source conflict review for Sydney retrieval results.

This is a review aid. Overlapping but differing claims do not prove that either
source is wrong; a human reviewer must resolve substantive conflicts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from collections.abc import Sequence

from sydney_retrieval import RetrievedRecord

_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)
_NEGATIONS = {"not", "no", "never", "cannot", "can't", "without", "false"}


@dataclass(frozen=True)
class ConflictPair:
    source_a: str
    source_b: str
    shared_terms: list[str]
    disagreement_signal: bool
    severity: str

    def as_dict(self) -> dict:
        return {
            "source_a": self.source_a,
            "source_b": self.source_b,
            "shared_terms": self.shared_terms,
            "disagreement_signal": self.disagreement_signal,
            "severity": self.severity,
        }


class ConflictDetector:
    def __init__(self, min_overlap_tokens: int = 8, max_pairs: int = 20) -> None:
        if min_overlap_tokens < 1:
            raise ValueError("min_overlap_tokens must be at least 1")
        if max_pairs < 1:
            raise ValueError("max_pairs must be at least 1")
        self.min_overlap_tokens = min_overlap_tokens
        self.max_pairs = max_pairs

    def detect(self, records: Sequence[RetrievedRecord]) -> list[ConflictPair]:
        token_sets = []
        for record in records:
            tokens = [token.lower() for token in _TOKEN_RE.findall(record.text or "")]
            token_sets.append((record.id, set(tokens)))

        conflicts: list[ConflictPair] = []
        for i in range(len(token_sets)):
            for j in range(i + 1, len(token_sets)):
                id_a, tokens_a = token_sets[i]
                id_b, tokens_b = token_sets[j]
                shared = sorted(tokens_a & tokens_b)
                if len(shared) < self.min_overlap_tokens:
                    continue
                disagreement = bool(
                    (tokens_a & _NEGATIONS) ^ (tokens_b & _NEGATIONS)
                )
                severity = "review" if disagreement else "info"
                conflicts.append(
                    ConflictPair(
                        source_a=id_a,
                        source_b=id_b,
                        shared_terms=shared[:20],
                        disagreement_signal=disagreement,
                        severity=severity,
                    )
                )
                if len(conflicts) >= self.max_pairs:
                    return conflicts
        return conflicts
