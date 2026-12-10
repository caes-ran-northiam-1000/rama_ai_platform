"""Cross-lingual ranking hints for OWIS results.

The orchestrator's 8-dimension ranker stays untouched; this module provides
pure functions the ranker (or a future integration) can call to fold language
agreement into relevance scoring and expose it via ``relevance_reasons``.

Policy: same-language sources get a modest boost; related languages
(same script family, e.g. en<->es via latin) get a smaller boost; foreign or
unknown-language results are neutral — never penalized outright, because
cross-lingual evidence is still valuable (the spec asks to *prefer*, not
*exclude*). Query intent can suppress the boost entirely (e.g. a
``historical`` query about a foreign entity).
"""
from __future__ import annotations

from typing import Optional

# ISO-639-1 families used for "related language" detection.
_FAMILY: dict[str, str] = {
    "en": "germanic", "de": "germanic", "nl": "germanic",
    "da": "germanic", "sv": "germanic", "no": "germanic", "nb": "germanic",
    "is": "germanic",
    "es": "romance", "fr": "romance", "pt": "romance", "it": "romance",
    "ca": "romance", "ro": "romance", "gl": "romance", "eu": "romance",
    "la": "romance",
    "ru": "slavic", "uk": "slavic", "pl": "slavic", "cs": "slavic",
    "sk": "slavic", "bg": "slavic", "hr": "slavic", "sr": "slavic",
    "sl": "slavic",
}
# Boost magnitudes (added to the 0..1 relevance component, clamped later).
BOOST_SAME = 0.10
BOOST_RELATED = 0.04

_MATCH_SAME = "same"
_MATCH_RELATED = "related"
_MATCH_FOREIGN = "foreign"
_MATCH_UNKNOWN = "unknown"


def _primary(code: Optional[str]) -> Optional[str]:
    if not code:
        return None
    return code.strip().lower().replace("_", "-").split("-")[0]


def language_match(
    query_lang: Optional[str],
    result_lang: Optional[str],
) -> str:
    """Classify the language relationship between query and result.

    Returns ``same`` | ``related`` | ``foreign`` | ``unknown``.
    ``unknown`` covers missing/undetermined codes on either side.
    """
    q = _primary(query_lang)
    r = _primary(result_lang)
    if not q or not r or q in {"und", "mul", "zxx"} or r in {"und", "mul", "zxx"}:
        return _MATCH_UNKNOWN
    if q == r:
        return _MATCH_SAME
    if _FAMILY.get(q) and _FAMILY.get(q) == _FAMILY.get(r):
        return _MATCH_RELATED
    # CJK: zh/ja/ko share script heritage; treat as weakly related.
    cjk = {"zh", "ja", "ko"}
    if q in cjk and r in cjk:
        return _MATCH_RELATED
    return _MATCH_FOREIGN


def language_boost(match: str, intent: Optional[str] = None) -> float:
    """Relevance boost for a given match class.

    ``intent`` may be a :class:`SearchIntent` value or raw string; some
    intents (historical/navigational about foreign entities) suppress the
    same-language preference.
    """
    if intent in {"historical", "navigational"}:
        # Entity lookups and archives shouldn't be language-gated.
        return 0.0
    return {
        _MATCH_SAME: BOOST_SAME,
        _MATCH_RELATED: BOOST_RELATED,
        _MATCH_FOREIGN: 0.0,
        _MATCH_UNKNOWN: 0.0,
    }.get(match, 0.0)


def adjusted_relevance(
    base: float,
    query_lang: Optional[str],
    result_lang: Optional[str],
    *,
    intent: Optional[str] = None,
) -> tuple[float, str]:
    """Fold the language boost into a relevance component.

    Returns ``(adjusted_score, match_class)``; ``adjusted_score`` is clamped
    to ``[0, 1]`` and never reduced below ``base`` (boost-only policy).
    """
    match = language_match(query_lang, result_lang)
    boost = language_boost(match, intent)
    return min(1.0, max(0.0, base + boost)), match


def language_reasons(
    query_lang: Optional[str],
    result_lang: Optional[str],
    *,
    intent: Optional[str] = None,
) -> list[str]:
    """Human-readable ``relevance_reasons`` entries for language agreement.

    Example: ``["language=match:en", "language_boost=+0.10"]``.
    """
    match = language_match(query_lang, result_lang)
    boost = language_boost(match, intent)
    reasons: list[str] = []
    if match == _MATCH_SAME:
        reasons.append(f"language=match:{_primary(result_lang)}")
    elif match == _MATCH_RELATED:
        reasons.append(
            f"language=related:{_primary(query_lang)}~{_primary(result_lang)}")
    elif match == _MATCH_FOREIGN:
        reasons.append(
            f"language=foreign:{_primary(query_lang)}-vs-{_primary(result_lang)}")
    else:
        reasons.append("language=unknown")
    if boost > 0:
        reasons.append(f"language_boost=+{boost:.2f}")
    return reasons
