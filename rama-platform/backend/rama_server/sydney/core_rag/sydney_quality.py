"""Sydney retrieval-quality v1 — pure-python rerank + multi-hop helpers.

Flag-gated by ``sydney_rerank_v1`` in ``integration.RamaSydneyRuntime``.
No model or network dependencies.

Rerank scoring (per record)::

    final = base_norm * phrase * heading * recency * authority

where ``base_norm`` is the fused retrieval score normalized to [0, 1]
within the candidate set, and each factor is a multiplicative boost >= ~0.75:

- ``phrase``    — exact normalized query phrase in text (1 + phrase_boost),
                  else coverage of query term bigrams.
- ``heading``   — fraction of significant query terms found in
                  heading/document_name/title/topic metadata.
- ``recency``   — rank-based boost for the newest dated records
                  (ISO dates in text/metadata or epoch date keys).
- ``authority`` — numeric ``*authority*``/``tier``/``priority`` metadata,
                  or well-known authority strings (official/primary/...).

Multi-hop v1 extracts capitalized entity phrases plus frequent content
nouns from the top initial chunks, builds ONE expansion query, and merges
the extra hits (deduped by chunk_id, tagged ``metadata["hop"] = 2``) under
a hard cap before the final rerank/truncate.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime

from sydney_retrieval import RetrievedRecord

_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)
_CAP_RE = re.compile(
    r"\b[A-Z][A-Za-z0-9]+(?:[.'’\-][A-Za-z0-9]+)*"
    r"(?:\s+[A-Z][A-Za-z0-9]+(?:[.'’\-][A-Za-z0-9]+)*)*\b"
)
_DATE_RE = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")
_EPOCH_KEYS = ("created_at", "updated_at", "published_at", "effective_date", "date")
_META_TEXT_KEYS = ("heading", "document_name", "title", "topic", "question")

# Sentence-initial capitalized words that are not entities.
_SENTENCE_STARTERS = frozenset({
    "the", "a", "an", "this", "that", "these", "those", "it", "its", "he", "she",
    "they", "them", "we", "you", "i", "in", "on", "at", "for", "and", "but",
    "or", "if", "when", "while", "after", "before", "however", "therefore",
    "thus", "also", "as", "by", "with", "from", "to", "of", "is", "are", "was",
    "were", "be", "been", "has", "have", "had", "not", "no", "yes", "according",
})
_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "but", "if", "then", "else", "when", "while",
    "for", "so", "yet", "at", "by", "in", "of", "on", "to", "up", "as",
    "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "will", "would", "could", "should", "may", "might",
    "must", "shall", "can", "this", "that", "these", "those", "it", "its",
    "with", "from", "about", "into", "over", "after", "before", "between",
    "through", "during", "without", "within", "what", "which", "who", "whom",
    "whose", "where", "why", "how", "all", "any", "both", "each", "few",
    "more", "most", "other", "some", "such", "only", "own", "same", "than",
    "too", "very", "just", "also", "not", "no", "nor", "don", "now",
})

_AUTHORITY_TERMS = {
    "official": 0.15, "primary": 0.15, "authoritative": 0.15,
    "canonical": 0.10, "core": 0.10, "secondary": 0.05,
    "supplementary": 0.05, "archived": -0.10, "deprecated": -0.10,
    "low": -0.10,
}


def tokenize(value: str) -> list[str]:
    return [token.lower() for token in _TOKEN_RE.findall(value or "")]


def _norm_text(value: str) -> str:
    return " ".join(tokenize(value))


def dedupe_key(record: RetrievedRecord) -> str:
    """Dedupe identity: chunk_id when present, else record id."""
    meta = record.metadata or {}
    chunk = meta.get("chunk_id")
    return str(chunk or record.id)


def _meta_text(record: RetrievedRecord, keys: Iterable[str] = _META_TEXT_KEYS) -> str:
    meta = record.metadata or {}
    parts = [str(record.text or "")]
    for key in keys:
        value = meta.get(key)
        if value not in (None, ""):
            parts.append(str(value))
    return " ".join(parts)


def record_from_row(row: Mapping) -> RetrievedRecord | None:
    """Build a RetrievedRecord from a Sydney-shaped retrieval row.

    Folds document-level fields (heading, document_name, page, ...) into
    metadata so the reranker can see them after ``SydneyRetriever`` drops
    the top-level keys during normalization.
    """
    rid = str(row.get("id") or "").strip()
    text = str(row.get("text") or row.get("content") or "").strip()
    if not rid or not text:
        return None
    meta = dict(row.get("metadata") or {})
    for key in ("document_id", "document_name", "page", "heading",
                "question", "topic"):
        value = row.get(key)
        if value not in (None, ""):
            meta.setdefault(key, value)
    try:
        score = float(row.get("score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    return RetrievedRecord(
        id=rid,
        text=text,
        score=score,
        collection=str(row.get("collection") or "default"),
        metadata=meta,
    )


def enrich_record(record: RetrievedRecord,
                  row: Mapping | None) -> RetrievedRecord:
    """Return a copy of ``record`` with document fields merged into metadata."""
    if not row:
        return record
    meta = dict(record.metadata or {})
    for key in ("document_id", "document_name", "page", "heading",
                "question", "topic", "chunk_id", "source_type"):
        value = row.get(key)
        if value not in (None, ""):
            meta.setdefault(key, value)
    return replace(record, metadata=meta)


def _clean_entity(phrase: str) -> str:
    """Strip leading/trailing stopwords from a capitalized phrase."""
    tokens = phrase.split()
    while len(tokens) > 1 and tokens[0].lower() in _SENTENCE_STARTERS | _STOPWORDS:
        tokens = tokens[1:]
    while len(tokens) > 1 and tokens[-1].lower() in _STOPWORDS:
        tokens = tokens[:-1]
    return " ".join(tokens)


def extract_entity_terms(records: Sequence[RetrievedRecord],
                         query: str = "",
                         max_terms: int = 6) -> list[str]:
    """Extract top entity terms from the leading retrieval chunks.

    Sources: capitalized phrases (regex) plus the most frequent content
    nouns across the supplied records. Entities whose tokens all appear in
    the query are skipped (already covered by hop 1).
    """
    query_terms = {t for t in tokenize(query) if len(t) > 2}
    phrase_counts: dict[str, int] = {}
    surface_forms: dict[str, str] = {}
    noun_counts: dict[str, int] = {}

    for record in records[:8]:
        text = _meta_text(record)
        for match in _CAP_RE.finditer(text):
            phrase = _clean_entity(" ".join(match.group(0).split()))
            if not phrase:
                continue
            tokens = [t.lower() for t in tokenize(phrase)]
            if not tokens:
                continue
            if all(t in _STOPWORDS or t in _SENTENCE_STARTERS for t in tokens):
                continue
            if tokens[0] in _SENTENCE_STARTERS and len(tokens) == 1:
                continue
            if all(t in query_terms for t in tokens):
                continue
            key = " ".join(tokens)
            phrase_counts[key] = phrase_counts.get(key, 0) + 1
            surface_forms.setdefault(key, phrase)
        for token in tokenize(record.text):
            if len(token) < 4 or token in _STOPWORDS or token in query_terms:
                continue
            noun_counts[token] = noun_counts.get(token, 0) + 1

    # Prefer multi-token entities, then frequency, then first-seen order.
    def phrase_score(item: tuple[str, int]) -> tuple[int, int, int]:
        key, count = item
        ntok = len(key.split())
        first = list(surface_forms).index(key)
        return (ntok, count, -first)

    ranked_phrases = sorted(phrase_counts.items(), key=phrase_score,
                            reverse=True)

    out: list[str] = []
    seen: set[str] = set()
    for key, _count in ranked_phrases:
        term = surface_forms[key]
        if term.lower() in seen:
            continue
        seen.add(term.lower())
        out.append(term)
        if len(out) >= max_terms:
            break

    # Fill remaining slots with frequent content nouns.
    if len(out) < max_terms:
        nouns = sorted(noun_counts, key=lambda t: (-noun_counts[t], t))
        for noun in nouns:
            if noun in seen or noun in query_terms:
                continue
            seen.add(noun)
            out.append(noun)
            if len(out) >= max_terms:
                break
    return out


def _record_date(record: RetrievedRecord) -> date | None:
    """Best-effort date for a record: epoch keys, ISO strings, text dates."""
    meta = record.metadata or {}
    for key in _EPOCH_KEYS:
        value = meta.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) \
                and value > 1_000_000_000:
            try:
                return datetime.fromtimestamp(float(value), tz=UTC).date()
            except (OverflowError, OSError, ValueError):
                continue
    for value in list(meta.values()) + [record.text]:
        if isinstance(value, (int, float)) and not isinstance(value, bool) \
                and value > 1_000_000_000:
            try:
                return datetime.fromtimestamp(float(value), tz=UTC).date()
            except (OverflowError, OSError, ValueError):
                continue
        match = _DATE_RE.search(str(value or ""))
        if match:
            try:
                return date.fromisoformat(match.group(0))
            except ValueError:
                continue
    return None


class QualityReranker:
    """Deterministic lexical+metadata reranker (no model dependencies)."""

    def __init__(self,
                 phrase_boost: float = 0.5,
                 heading_boost: float = 0.3,
                 recency_boost: float = 0.2,
                 authority_boost: float = 0.25,
                 max_boost: float = 3.0) -> None:
        if min(phrase_boost, heading_boost, recency_boost,
               authority_boost, max_boost) < 0:
            raise ValueError("rerank boosts cannot be negative")
        self.phrase_boost = phrase_boost
        self.heading_boost = heading_boost
        self.recency_boost = recency_boost
        self.authority_boost = authority_boost
        self.max_boost = max_boost

    # -- scoring ---------------------------------------------------------

    def rerank(self, query: str, records: Sequence[RetrievedRecord],
               top_k: int = 8) -> list[RetrievedRecord]:
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        records = list(records)
        if not records:
            return []
        query_norm = _norm_text(query)
        query_tokens = tokenize(query)
        query_terms = [t for t in query_tokens if len(t) > 2
                       and t not in _STOPWORDS] or query_tokens
        query_bigrams = {" ".join(query_tokens[i:i + 2])
                         for i in range(len(query_tokens) - 1)}
        recency = self._recency_boosts(records)

        max_score = max((r.score for r in records), default=0.0)
        norm_denom = max_score if max_score > 0 else 1.0

        scored: list[tuple[float, int, RetrievedRecord]] = []
        for index, record in enumerate(records):
            base_norm = max(0.0, min(1.0, record.score / norm_denom))
            phrase = self._phrase_boost(query_norm, record, query_bigrams)
            heading = self._heading_boost(query_terms, record)
            authority = self._authority_boost(record)
            final = (base_norm * phrase * heading * recency[index] * authority)
            final = min(final, self.max_boost)
            meta = dict(record.metadata or {})
            meta["quality_score"] = round(final, 6)
            meta["base_score"] = record.score
            scored.append((final, index, replace(
                record, score=round(final, 6), metadata=meta)))

        scored.sort(key=lambda item: (-item[0], item[1]))
        return [item[2] for item in scored[:top_k]]

    def _phrase_boost(self, query_norm: str, record: RetrievedRecord,
                      query_bigrams: set[str]) -> float:
        text_norm = _norm_text(_meta_text(record))
        if query_norm and len(query_norm) >= 4 and query_norm in text_norm:
            return 1.0 + self.phrase_boost
        if query_bigrams:
            hits = sum(1 for bg in query_bigrams if bg in text_norm)
            coverage = hits / len(query_bigrams)
            return 1.0 + self.phrase_boost * coverage
        return 1.0

    def _heading_boost(self, query_terms: list[str],
                       record: RetrievedRecord) -> float:
        if not query_terms:
            return 1.0
        meta = record.metadata or {}
        heading_norm = _norm_text(" ".join(
            str(meta.get(k) or "") for k in
            ("heading", "document_name", "title", "topic")))
        if not heading_norm:
            return 1.0
        heading_tokens = set(heading_norm.split())
        hits = sum(1 for term in query_terms if term in heading_tokens)
        coverage = hits / len(query_terms)
        return 1.0 + self.heading_boost * coverage

    def _recency_boosts(self, records: Sequence[RetrievedRecord]) -> list[float]:
        """Rank-based recency: newest dated record gets the largest boost."""
        dated: list[tuple[int, date]] = []
        for index, record in enumerate(records):
            found = _record_date(record)
            if found is not None:
                dated.append((index, found))
        boosts = [1.0] * len(records)
        if len(dated) >= 2:
            dated.sort(key=lambda item: item[1], reverse=True)
            n = len(dated)
            for rank, (index, _d) in enumerate(dated):
                boosts[index] = 1.0 + self.recency_boost * (1.0 - rank / (n - 1))
        elif len(dated) == 1:
            boosts[dated[0][0]] = 1.0 + self.recency_boost * 0.5
        return boosts

    def _authority_boost(self, record: RetrievedRecord) -> float:
        meta = record.metadata or {}
        best = 1.0
        for key, value in meta.items():
            kl = str(key).lower()
            relevant = ("authority" in kl or "tier" in kl
                        or "priority" in kl)
            if not relevant:
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                boost = 1.0 + self.authority_boost * max(
                    -1.0, min(1.0, float(value)))
            else:
                boost = 1.0 + _AUTHORITY_TERMS.get(str(value).strip().lower(), 0.0)
            best = max(best, boost)
        return best
