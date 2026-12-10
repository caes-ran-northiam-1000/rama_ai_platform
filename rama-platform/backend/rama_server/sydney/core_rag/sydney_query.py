"""Query normalization and bounded expansion for Sydney retrieval."""
from __future__ import annotations

import re
from dataclasses import dataclass

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "how", "i", "in", "is", "it", "of", "on", "or", "that", "the", "this",
    "to", "was", "what", "when", "where", "which", "who", "why", "with",
}

_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class QueryPlan:
    original: str
    normalized: str
    keywords: list[str]
    expansions: list[str]

    def as_dict(self) -> dict:
        return {
            "original": self.original,
            "normalized": self.normalized,
            "keywords": self.keywords,
            "expansions": self.expansions,
        }


class SydneyQueryPlanner:
    def __init__(self, max_expansions: int = 2) -> None:
        if max_expansions < 0:
            raise ValueError("max_expansions cannot be negative")
        self.max_expansions = max_expansions

    def plan(self, query: str, conversation_context: str = "") -> QueryPlan:
        original = (query or "").strip()
        normalized = _WHITESPACE_RE.sub(" ", original).strip()
        keywords = [
            token
            for token in re.findall(r"[\w]+", normalized.lower())
            if token not in _STOPWORDS and len(token) > 1
        ]

        expansions: list[str] = []
        if normalized and self.max_expansions:
            expansions.append(normalized)
            if keywords:
                expansions.append(" ".join(keywords))
            if conversation_context:
                context_terms = [
                    token
                    for token in re.findall(r"[\w]+", conversation_context.lower())
                    if token not in _STOPWORDS and len(token) > 3
                ]
                if context_terms:
                    expansions.append(
                        normalized + " " + " ".join(dict.fromkeys(context_terms[:8]))
                    )
        expansions = list(dict.fromkeys(expansions))[: self.max_expansions]
        return QueryPlan(
            original=original,
            normalized=normalized,
            keywords=keywords,
            expansions=expansions,
        )
