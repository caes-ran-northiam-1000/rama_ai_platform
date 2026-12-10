"""Multilingual language support for v4 (OWIS-adjacent).

Submodules:

- :mod:`.detect` — heuristic language detection (unicode scripts + stopwords)
- :mod:`.normalize` — query normalization (NFKC, RTL, CJK hints, diacritic fold)
- :mod:`.providers` — detected-language -> per-provider locale params
- :mod:`.ranking` — cross-lingual ranking hints + ``relevance_reasons``
- :mod:`.service` — :class:`LangService` orchestrating the pipeline

Stdlib-only; no external dependencies.
"""
from .detect import LanguageDetection, detect_language
from .normalize import (
    NormalizedQuery,
    bidi_isolate,
    detect_script_features,
    fold_diacritics,
    nfkc,
    normalize_query,
    segment_cjk,
    strip_rtl_marks,
)
from .providers import (
    LOCALES,
    LocaleInfo,
    all_provider_params,
    locale_for,
    provider_params,
    search_request_locale,
)
from .ranking import (
    BOOST_RELATED,
    BOOST_SAME,
    adjusted_relevance,
    language_boost,
    language_match,
    language_reasons,
)
from .service import LangContext, LangService

__all__ = [
    "BOOST_RELATED",
    "BOOST_SAME",
    "LOCALES",
    "LangContext",
    "LangService",
    "LanguageDetection",
    "LocaleInfo",
    "NormalizedQuery",
    "adjusted_relevance",
    "all_provider_params",
    "bidi_isolate",
    "detect_language",
    "detect_script_features",
    "fold_diacritics",
    "language_boost",
    "language_match",
    "language_reasons",
    "locale_for",
    "nfkc",
    "normalize_query",
    "provider_params",
    "search_request_locale",
    "segment_cjk",
    "strip_rtl_marks",
]
