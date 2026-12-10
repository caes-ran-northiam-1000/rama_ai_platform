"""English-only language policy for Rama i01.

This module has no mandatory third-party dependency. If `langid` or
`langdetect` is installed, it uses that detector for Latin-script language
identification. Otherwise it uses conservative Unicode-script and lexical
checks. Missing document language metadata is treated as unknown, not as a
reason to discard a record.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

_LANGUAGE_KEYS = ("language", "lang", "content_language")
_CONTEXT_LANGUAGE_RE = re.compile(
    r"(?im)^\s*(?:language|lang|content[_ ]language)\s*:\s*([a-z]{2,3}(?:[-_][a-z0-9]+)?)\s*$"
)

_NON_LATIN_LETTER_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_ENGLISH_FUNCTION_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
    "can", "could", "did", "do", "does", "for", "from", "had", "has", "have",
    "he", "her", "hers", "him", "his", "how", "i", "if", "in", "into", "is",
    "it", "its", "may", "might", "more", "most", "must", "no", "not", "of", "on",
    "or", "our", "ours", "she", "should", "so", "some", "such", "than", "that",
    "the", "their", "theirs", "them", "then", "there", "these", "they", "this",
    "those", "through", "to", "too", "under", "up", "was", "we", "were", "what",
    "when", "where", "which", "who", "whom", "why", "will", "with", "would", "you",
    "your", "yours",
}


def _normalise_language(value: Any) -> str:
    normalized = re.sub(r"[_\s]+", "-", str(value or "").strip().casefold())
    if normalized in {"nil", "none", "null", "unknown", "und", "n-a", "na", "not-specified"}:
        return ""
    return normalized


def extract_document_language(document: dict) -> str:
    """Read language from a top-level field or legacy `context` metadata."""
    for key in _LANGUAGE_KEYS:
        value = _normalise_language(document.get(key))
        if value:
            return value
    for field in ("context", "metadata", "text"):
        value = document.get(field)
        if isinstance(value, str):
            match = _CONTEXT_LANGUAGE_RE.search(value)
            if match:
                return _normalise_language(match.group(1))
    return ""


def is_english_document(document: dict) -> bool:
    """Exclude only records explicitly labelled as a non-English language."""
    language = extract_document_language(document)
    if not language:
        return True  # Unknown metadata is retained for backwards compatibility.
    return language in {"en", "eng", "english", "en-us", "en-gb", "en-ca", "en-au"} or language.startswith("en-")


def _non_latin_letter_count(text: str) -> tuple[int, int]:
    letters = 0
    non_latin = 0
    for char in text:
        if not unicodedata.category(char).startswith("L"):
            continue
        letters += 1
        name = unicodedata.name(char, "")
        if "LATIN" not in name:
            non_latin += 1
    return non_latin, letters


def _optional_language_detector(text: str) -> str | None:
    """Use an installed language ID package when available; never require one."""
    try:
        import langid  # type: ignore
        language, _score = langid.classify(text)
        return str(language).casefold()
    except Exception:
        pass
    try:
        from langdetect import detect  # type: ignore
        return str(detect(text)).casefold()
    except Exception:
        return None


def check_english_output(text: str) -> tuple[bool, str]:
    """Return (is_english, reason) for a generated answer.

    Non-Latin scripts are rejected when they make up a meaningful portion of
    the answer. For Latin-script text, an optional language detector is used;
    without one, an English-function-word heuristic is applied to sufficiently
    long answers. This is a practical safeguard, not a perfect linguistic
    classifier.
    """
    value = str(text or "").strip()
    if not value:
        return False, "empty_output"

    # Remove URLs and citation IDs before language checks.
    sample = re.sub(r"https?://\S+", " ", value)
    sample = re.sub(r"\[(?:RAMA|IFC)[A-Za-z0-9_:-]*\]", " ", sample)
    sample = re.sub(r"`[^`]*`", " ", sample)
    non_latin, letters = _non_latin_letter_count(sample)
    if non_latin >= 3:
        return False, "non_latin_script"

    words = re.findall(r"[A-Za-z]+(?:['’-][A-Za-z]+)?", sample.casefold())
    detected = _optional_language_detector(sample)
    if detected and detected not in {"en", "eng"}:
        return False, f"detected_language:{detected}"
    if detected in {"en", "eng"}:
        return True, "detected_english"
    if len(words) < 18:
        # Do not over-classify short Latin-script names or titles when no
        # optional language detector is installed.
        return True, "short_latin_text"

    function_count = sum(word in _ENGLISH_FUNCTION_WORDS for word in words)
    ratio = function_count / max(1, len(words))
    if len(words) >= 35 and ratio < 0.035:
        return False, "weak_english_function_word_signal"
    return True, "english_heuristic"
