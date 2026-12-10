"""Query normalization for multilingual search.

Pipeline (all stdlib):

- ``unicodedata.normalize("NFKC", ...)`` — compatibility decomposition
  (full-width forms, ligatures, superscripts) so provider tokenizers and
  local indexes see canonical text.
- RTL handling — Arabic presentation forms are compatibility-folded by NFKC
  already; we additionally strip tatweel (U+0640) and optional Arabic
  diacritics (tashkeel, U+064B–U+0652), and expose the text direction so
  callers can decide whether to wrap the query in bidi isolates.
- CJK segmentation hints — for zh/ja/ko we emit ``segments`` (naive bigram
  segmentation for Han runs, kana-aware splits for Japanese, whitespace
  splits for Korean) so providers/rankers can match on sub-word units.
- Diacritic folding — optional ``fold_diacritics`` for search-time matching:
  NFKD + strip combining marks, so "café" matches "cafe".
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

from .detect import _direction  # internal reuse; direction logic is shared

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
_TATWEEL = "ـ"          # U+0640 Arabic tatweel (kashida)
_TASHKEEL_RE = re.compile("[\\u064B-\\u0652\\u0670\\u0640]")

# CJK ranges (same census used by detect.py)
_HAN_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
_KANA_RE = re.compile(r"[\u3040-\u30FF]")          # Hiragana + Katakana
_HANGUL_RE = re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF]")
_CJK_RUN_RE = re.compile(
    r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF"
    r"\u3040-\u30FF\uAC00-\uD7AF\u1100-\u11FF]+")
_LATIN_WORD_RE = re.compile(r"[\w'-]+", re.UNICODE)

BIDI_LRM = "‎"   # U+200E left-to-right mark
BIDI_RLM = "‏"   # U+200F right-to-left mark
BIDI_LRI = "⁦"   # U+2066 left-to-right isolate
BIDI_RLI = "⁧"   # U+2067 right-to-left isolate
BIDI_PDI = "⁩"   # U+2069 pop directional isolate
ZERO_WIDTH_RE = re.compile("[\\u200B\\u200C\\u200D\\u2060\\uFEFF]")


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------
@dataclass
class NormalizedQuery:
    """Result of :func:`normalize_query`."""

    original: str
    text: str                     # NFKC-normalized, cleaned
    folded_text: str              # + diacritic folding (always computed)
    segments: list[str] = field(default_factory=list)  # CJK segmentation hints
    direction: str = "ltr"        # ltr | rtl | mixed
    is_rtl: bool = False
    is_cjk: bool = False
    language: Optional[str] = None
    flags: dict[str, bool] = field(default_factory=dict)

    def search_text(self, fold: bool = False, cjk: bool = False) -> str:
        """Best-effort query string for a provider.

        ``fold=True`` returns the diacritic-folded form; ``cjk=True`` joins
        segments with spaces for providers that benefit from sub-word units.
        """
        base = self.folded_text if fold else self.text
        if cjk and self.segments:
            return " ".join(self.segments)
        return base


# ---------------------------------------------------------------------------
# Normalization steps
# ---------------------------------------------------------------------------
def nfkc(text: str) -> str:
    """NFKC compatibility normalization."""
    return unicodedata.normalize("NFKC", text or "")


def strip_rtl_marks(text: str, *, strip_tashkeel: bool = True) -> str:
    """Remove tatweel and (optionally) Arabic harakat/tashkeel.

    Presentation forms (U+FB50–U+FEFF) are folded to base letters by NFKC
    upstream; this handles the combining marks NFKC leaves alone.
    """
    if strip_tashkeel:
        text = _TASHKEEL_RE.sub("", text)
    else:
        text = text.replace(_TATWEEL, "")
    return text


def fold_diacritics(text: str) -> str:
    """Fold accents/diacritics to base letters (NFKD + strip Mn marks).

    Keeps the text searchable across orthographic variants; never use for
    display — this is a matching aid only.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(
        ch for ch in decomposed
        if unicodedata.category(ch) != "Mn"
    )


def bidi_isolate(text: str, direction: str) -> str:
    """Wrap ``text`` in Unicode bidi isolates when direction is rtl/mixed.

    Prevents RTL queries from being visually reordered inside LTR provider
    UIs/logs. LTR text is returned unchanged.
    """
    if direction == "rtl":
        return f"{BIDI_RLI}{text}{BIDI_PDI}"
    if direction == "mixed":
        return f"{BIDI_LRI}{text}{BIDI_PDI}"
    return text


def segment_cjk(text: str, lang: Optional[str] = None) -> list[str]:
    """Produce segmentation hints for CJK text.

    - zh: naive bigrams over Han runs (no dictionary; good enough as a
      *hint* for providers that do their own segmentation).
    - ja: Han runs are kept whole-ish but kana runs are split off as
      separate segments (Japanese tokenizes on script boundaries decently).
    - ko: whitespace-separated eojeol (Korean "word" units).
    Non-CJK text is returned as single whitespace tokens.
    """
    if not text:
        return []
    out: list[str] = []
    for run in _CJK_RUN_RE.finditer(text):
        chunk = run.group(0)
        has_han = bool(_HAN_RE.search(chunk))
        has_kana = bool(_KANA_RE.search(chunk))
        has_hangul = bool(_HANGUL_RE.search(chunk))
        if has_hangul and not has_han:
            out.extend(w for w in chunk.split() if w)
        elif has_kana and not has_hangul:
            # ja: split Han/kana sub-runs so mixed compounds expose units.
            for sub in re.findall(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]+|[\u3040-\u30FF]+", chunk):
                if _HAN_RE.fullmatch(sub) and len(sub) > 2:
                    out.extend(_han_bigrams(sub))
                else:
                    out.append(sub)
        elif has_han:
            if lang in {"ja", "zh"} or lang is None:
                out.extend(_han_bigrams(chunk))
            else:
                out.append(chunk)
        else:
            out.append(chunk)
    # Append non-CJK words so mixed queries keep their Latin terms.
    stripped = _CJK_RUN_RE.sub(" ", text)
    out.extend(w for w in _LATIN_WORD_RE.findall(stripped) if w)
    return out


def _han_bigrams(run: str) -> list[str]:
    """Naive bigram segmentation of a Han-only run."""
    if len(run) <= 2:
        return [run]
    return [run[i:i + 2] for i in range(0, len(run) - 1, 2)] + (
        [run[-1]] if len(run) % 2 else [])


def detect_script_features(text: str) -> dict[str, bool]:
    """Cheap feature flags used by normalization + provider params."""
    return {
        "has_cjk": bool(_CJK_RUN_RE.search(text)),
        "has_han": bool(_HAN_RE.search(text)),
        "has_kana": bool(_KANA_RE.search(text)),
        "has_hangul": bool(_HANGUL_RE.search(text)),
        "has_latin": bool(_LATIN_WORD_RE.search(text)),
    }


# ---------------------------------------------------------------------------
# Top-level API
# ---------------------------------------------------------------------------
def normalize_query(
    text: str,
    *,
    language: Optional[str] = None,
    fold_diacritics_flag: bool = True,
    segment_cjk_flag: bool = True,
    strip_diacritics: bool = True,
    bidi_wrap: bool = False,
) -> NormalizedQuery:
    """Normalize ``text`` for search.

    Parameters
    ----------
    text:
        Raw query string.
    language:
        Optional ISO-639-1 code (from :func:`detect.detect_language`); used
        to pick the right CJK segmentation strategy.
    fold_diacritics_flag:
        Compute ``folded_text`` (always computed regardless — the flag is
        kept for API symmetry/future use).
    segment_cjk_flag:
        Populate ``segments`` for CJK text.
    strip_diacritics:
        Remove Arabic tashkeel/tatweel (RTL queries only affected).
    bidi_wrap:
        Wrap RTL/mixed text in Unicode bidi isolates for safe display.
    """
    original = text or ""
    cleaned = nfkc(original)
    cleaned = ZERO_WIDTH_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split())  # collapse whitespace
    direction = _direction(cleaned)
    is_rtl = direction in {"rtl", "mixed"}
    if is_rtl and strip_diacritics:
        cleaned = strip_rtl_marks(cleaned)
    features = detect_script_features(cleaned)
    is_cjk = features["has_cjk"]
    folded = fold_diacritics(cleaned)
    segments = segment_cjk(cleaned, language) if (segment_cjk_flag and is_cjk) else []
    body = bidi_isolate(cleaned, direction) if bidi_wrap else cleaned
    return NormalizedQuery(
        original=original,
        text=body,
        folded_text=folded,
        segments=segments,
        direction=direction,
        is_rtl=is_rtl,
        is_cjk=is_cjk,
        language=language,
        flags=features,
    )
