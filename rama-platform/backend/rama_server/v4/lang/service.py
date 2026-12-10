"""LangService — orchestrates detect -> normalize -> provider-params.

Adapter surface for the OWIS orchestrator: given a raw query (or an existing
``SearchRequest``), produce a :class:`LangContext` the orchestrator/provider
adapters can consume without this package owning any pipeline state.

The service never mutates the caller's request object; ``prepare_request``
returns a *new* ``SearchRequest`` with ``language``/``region`` filled in only
when the caller left them unset (explicit user locale always wins).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from .detect import LanguageDetection, detect_language
from .normalize import NormalizedQuery, normalize_query
from .providers import (
    LocaleInfo,
    all_provider_params,
    locale_for,
    provider_params,
    search_request_locale,
)
from .ranking import language_match, language_reasons

try:  # OWIS contracts are optional at import time (package must stay usable
      # standalone for unit tests of detection/normalization).
    from ..owis.contracts import SearchRequest  # type: ignore
except Exception:  # pragma: no cover
    SearchRequest = None  # type: ignore


@dataclass
class LangContext:
    """Everything downstream consumers need for one query."""

    detection: LanguageDetection
    normalized: NormalizedQuery
    language: Optional[str]          # resolved ISO-639-1 code (or None)
    region: Optional[str]            # ISO-3166 alpha-2 or None
    locale: Optional[LocaleInfo]
    provider_params: dict[str, dict[str, str]] = field(default_factory=dict)
    explicit: bool = False           # True when caller supplied language

    def params_for(self, provider: str) -> dict[str, str]:
        """Provider-specific params, e.g. ``params_for("brave")``."""
        return self.provider_params.get(provider, {})

    def request_fields(self) -> dict[str, Optional[str]]:
        """``{language, region}`` suitable for SearchRequest/QueryPlan."""
        return {"language": self.language, "region": self.region}

    def ranking_reasons(
        self, result_language: Optional[str], intent: Optional[str] = None
    ) -> list[str]:
        return language_reasons(self.language, result_language,
                                intent=intent)


class LangService:
    """Facade: detect -> normalize -> provider params.

    Parameters
    ----------
    default_language:
        Fallback ISO-639-1 code when detection is inconclusive
        (``None`` -> leave language unset).
    fold_diacritics:
        Default for :func:`normalize.normalize_query` folded output.
    segment_cjk:
        Default for CJK segmentation hints.
    bidi_wrap:
        Wrap RTL/mixed queries in Unicode bidi isolates.
    strip_diacritics:
        Strip Arabic tashkeel/tatweel during normalization.
    providers:
        Provider names to pre-compute params for (``None`` -> all known).
    """

    def __init__(
        self,
        *,
        default_language: Optional[str] = None,
        fold_diacritics: bool = True,
        segment_cjk: bool = True,
        bidi_wrap: bool = False,
        strip_diacritics: bool = True,
        providers: Optional[list[str]] = None,
    ) -> None:
        self.default_language = default_language
        self.fold_diacritics = fold_diacritics
        self.segment_cjk = segment_cjk
        self.bidi_wrap = bidi_wrap
        self.strip_diacritics = strip_diacritics
        self.providers = providers

    # -- core pipeline ------------------------------------------------------
    def analyze(self, query: str) -> LangContext:
        """Detect + normalize + derive provider params for ``query``."""
        detection = detect_language(query)
        code = detection.code if detection.known else self.default_language
        normalized = normalize_query(
            query,
            language=code,
            fold_diacritics_flag=self.fold_diacritics,
            segment_cjk_flag=self.segment_cjk,
            strip_diacritics=self.strip_diacritics,
            bidi_wrap=self.bidi_wrap,
        )
        locale = locale_for(code)
        fields = search_request_locale(code, None)
        params = all_provider_params(
            code, self.providers,
            region=fields.get("region"))
        return LangContext(
            detection=detection,
            normalized=normalized,
            language=fields.get("language"),
            region=fields.get("region"),
            locale=locale,
            provider_params=params,
            explicit=False,
        )

    # -- convenience ---------------------------------------------------------
    def detect(self, text: str) -> LanguageDetection:
        return detect_language(text)

    def normalize(self, text: str, **kwargs: Any) -> NormalizedQuery:
        return normalize_query(text, **kwargs)

    def params_for(self, language: Optional[str],
                   provider: str) -> dict[str, str]:
        return provider_params(language, provider)

    # -- orchestrator adapter -------------------------------------------------
    def prepare_request(
        self,
        request: "SearchRequest",
        *,
        override: bool = False,
        use_detected_query: bool = False,
    ) -> tuple["SearchRequest", LangContext]:
        """Return ``(new_request, context)`` for the OWIS orchestrator.

        - ``request.language``/``region`` are filled from detection only when
          unset (or ``override=True``).
        - ``use_detected_query=True`` replaces ``request.query`` with the
          normalized text — off by default because providers may prefer the
          raw user phrasing; enable per-provider if needed.
        """
        if request.language and not override:
            # Caller pinned a locale — honor it exactly.
            return request, self.context_for_request(request)
        ctx = self.analyze(request.query)
        fields = ctx.request_fields()
        updates: dict[str, Any] = {}
        if override or not request.language:
            updates["language"] = fields["language"]
        if override or not request.region:
            updates["region"] = fields["region"]
        if use_detected_query and ctx.normalized.text != request.query:
            updates["query"] = ctx.normalized.text
        if updates:
            request = request.model_copy(update=updates)
        return request, ctx

    def context_for_request(
        self, request: "SearchRequest"
    ) -> LangContext:
        """Build a LangContext honoring an explicit ``request.language``."""
        if request.language:
            detection = LanguageDetection(
                code=request.language.split("-")[0].split("_")[0].lower(),
                confidence=1.0, method="explicit")
            normalized = normalize_query(
                request.query, language=detection.code,
                fold_diacritics_flag=self.fold_diacritics,
                segment_cjk_flag=self.segment_cjk,
                strip_diacritics=self.strip_diacritics,
                bidi_wrap=self.bidi_wrap)
            fields = search_request_locale(request.language, request.region)
            return LangContext(
                detection=detection, normalized=normalized,
                language=fields.get("language"),
                region=fields.get("region") or request.region,
                locale=locale_for(request.language),
                provider_params=all_provider_params(
                    request.language, self.providers,
                    region=request.region),
                explicit=True)
        return self.analyze(request.query)

    # -- ranking helpers (delegates) ------------------------------------------
    @staticmethod
    def match(query_lang: Optional[str],
              result_lang: Optional[str]) -> str:
        return language_match(query_lang, result_lang)

    def reasons(self, query_lang: Optional[str],
                result_lang: Optional[str],
                intent: Optional[str] = None) -> list[str]:
        return language_reasons(query_lang, result_lang, intent=intent)


__all__ = [
    "LangContext",
    "LangService",
    "LocaleInfo",
    "LanguageDetection",
    "NormalizedQuery",
    "all_provider_params",
    "locale_for",
    "provider_params",
    "search_request_locale",
]
