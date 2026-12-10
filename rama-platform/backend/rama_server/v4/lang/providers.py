"""Locale-aware provider parameter mapping.

Maps a detected (or user-supplied) language to the per-provider parameters
each search backend understands:

- **brave**   — ``country`` (ISO-3166 alpha-2)
- **google**  — ``lr`` (language restrict, ``lang_xx[-YY]``) + ``hl``
                 (host/interface language)
- **searxng** — ``language`` (BCP-47-ish, e.g. ``en``, ``zh-CN``)
- **duckduckgo** — ``kl`` (region, e.g. ``us-en``)

The table is data-driven; unknown providers fall back to the generic
``language``/``region`` fields already present on
``owis.contracts.SearchRequest``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from .detect import LanguageDetection


@dataclass(frozen=True)
class LocaleInfo:
    """Per-language locale bundle used to derive provider params."""

    code: str            # ISO-639-1 primary subtag
    bcp47: str           # full BCP-47 tag, e.g. "pt-BR"
    primary: str         # primary language subtag, e.g. "pt"
    country: Optional[str]   # ISO-3166 alpha-2, None when ambiguous
    region: Optional[str]    # human region name fallback (rarely used)


# ISO-639-1 -> locale defaults. ``country=None`` means "don't constrain
# region" — appropriate for widely-spoken languages without a clear default
# (Arabic, Persian) or for language-only providers.
LOCALES: dict[str, LocaleInfo] = {
    "en": LocaleInfo("en", "en-US", "en", "US", "United States"),
    "es": LocaleInfo("es", "es-ES", "es", "ES", "Spain"),
    "fr": LocaleInfo("fr", "fr-FR", "fr", "FR", "France"),
    "de": LocaleInfo("de", "de-DE", "de", "DE", "Germany"),
    "pt": LocaleInfo("pt", "pt-BR", "pt", "BR", "Brazil"),
    "it": LocaleInfo("it", "it-IT", "it", "IT", "Italy"),
    "nl": LocaleInfo("nl", "nl-NL", "nl", "NL", "Netherlands"),
    "pl": LocaleInfo("pl", "pl-PL", "pl", "PL", "Poland"),
    "sv": LocaleInfo("sv", "sv-SE", "sv", "SE", "Sweden"),
    "tr": LocaleInfo("tr", "tr-TR", "tr", "TR", "Turkey"),
    "vi": LocaleInfo("vi", "vi-VN", "vi", "VN", "Vietnam"),
    "id": LocaleInfo("id", "id-ID", "id", "ID", "Indonesia"),
    "cs": LocaleInfo("cs", "cs-CZ", "cs", "CZ", "Czechia"),
    "ro": LocaleInfo("ro", "ro-RO", "ro", "RO", "Romania"),
    "hu": LocaleInfo("hu", "hu-HU", "hu", "HU", "Hungary"),
    "ru": LocaleInfo("ru", "ru-RU", "ru", "RU", "Russia"),
    "uk": LocaleInfo("uk", "uk-UA", "uk", "UA", "Ukraine"),
    "el": LocaleInfo("el", "el-GR", "el", "GR", "Greece"),
    "he": LocaleInfo("he", "he-IL", "he", "IL", "Israel"),
    "ar": LocaleInfo("ar", "ar", "ar", None, None),       # MSA; no single region
    "hi": LocaleInfo("hi", "hi-IN", "hi", "IN", "India"),
    "th": LocaleInfo("th", "th-TH", "th", "TH", "Thailand"),
    "ja": LocaleInfo("ja", "ja-JP", "ja", "JP", "Japan"),
    "ko": LocaleInfo("ko", "ko-KR", "ko", "KR", "South Korea"),
    "zh": LocaleInfo("zh", "zh-CN", "zh", "CN", "China"),   # Simplified default
    "zh-TW": LocaleInfo("zh-TW", "zh-TW", "zh", "TW", "Taiwan"),
    "fa": LocaleInfo("fa", "fa-IR", "fa", "IR", "Iran"),
    "ur": LocaleInfo("ur", "ur-PK", "ur", "PK", "Pakistan"),
    "ms": LocaleInfo("ms", "ms-MY", "ms", "MY", "Malaysia"),
    "tl": LocaleInfo("tl", "tl-PH", "tl", "PH", "Philippines"),
    "bn": LocaleInfo("bn", "bn-BD", "bn", "BD", "Bangladesh"),
    "ta": LocaleInfo("ta", "ta-IN", "ta", "IN", "India"),
    "te": LocaleInfo("te", "te-IN", "te", "IN", "India"),
    "mr": LocaleInfo("mr", "mr-IN", "mr", "IN", "India"),
    "ca": LocaleInfo("ca", "ca-ES", "ca", "ES", "Spain"),
    "eu": LocaleInfo("eu", "eu-ES", "eu", "ES", "Spain"),
    "gl": LocaleInfo("gl", "gl-ES", "gl", "ES", "Spain"),
    "is": LocaleInfo("is", "is-IS", "is", "IS", "Iceland"),
    "no": LocaleInfo("no", "no-NO", "no", "NO", "Norway"),
    "nb": LocaleInfo("nb", "nb-NO", "nb", "NO", "Norway"),
    "da": LocaleInfo("da", "da-DK", "da", "DK", "Denmark"),
    "fi": LocaleInfo("fi", "fi-FI", "fi", "FI", "Finland"),
}

# Provider-name aliases -> canonical keys used by the param builders.
_PROVIDER_ALIASES: dict[str, str] = {
    "brave": "brave",
    "brave_search": "brave",
    "google": "google",
    "google_custom_search": "google",
    "cse": "google",
    "searxng": "searxng",
    "searx": "searxng",
    "duckduckgo": "duckduckgo",
    "ddg": "duckduckgo",
    "bing": "bing",
    "brave_news": "brave",
}


def locale_for(code: Optional[str]) -> Optional[LocaleInfo]:
    """Look up :class:`LocaleInfo` for an ISO-639-1 (or ``zh-TW``) code."""
    if not code:
        return None
    code = code.strip()
    if code in LOCALES:
        return LOCALES[code]
    primary = code.split("-")[0].split("_")[0].lower()
    return LOCALES.get(primary)


def _canon_provider(name: str) -> str:
    key = (name or "").strip().lower().replace("-", "_")
    return _PROVIDER_ALIASES.get(key, key)


# ---------------------------------------------------------------------------
# Per-provider builders
# ---------------------------------------------------------------------------
def _brave(loc: LocaleInfo) -> dict:
    params: dict[str, str] = {}
    if loc.country:
        params["country"] = loc.country.lower()  # Brave expects lowercase ccTLD-ish
    return params


def _google(loc: LocaleInfo) -> dict:
    # ``lr`` accepts lang_XX or lang_XX-YY; ``hl`` is the UI language.
    lr = f"lang_{loc.bcp47}" if "-" in loc.bcp47 else f"lang_{loc.primary}"
    return {"lr": lr, "hl": loc.bcp47}


def _searxng(loc: LocaleInfo) -> dict:
    # SearXNG ``language`` accepts BCP-47; "all" disables filtering.
    return {"language": loc.bcp47 if loc.bcp47 != loc.primary
            else loc.primary}


def _duckduckgo(loc: LocaleInfo) -> dict:
    # DDG ``kl`` region param: "<country>-<lang>" e.g. "us-en"; "wt-wt" = no region.
    if loc.country:
        return {"kl": f"{loc.country.lower()}-{loc.primary}"}
    return {}


def _bing(loc: LocaleInfo) -> dict:
    # Bing markets via ``mkt`` (e.g. "en-US"); ``setlang`` for UI.
    if loc.bcp47 and loc.country:
        return {"mkt": f"{loc.primary}-{loc.country}", "setlang": loc.primary}
    return {"setlang": loc.primary}


_BUILDERS = {
    "brave": _brave,
    "google": _google,
    "searxng": _searxng,
    "duckduckgo": _duckduckgo,
    "bing": _bing,
}


def provider_params(
    language: Optional[str],
    provider: str,
    *,
    region: Optional[str] = None,
) -> dict[str, str]:
    """Return provider-specific locale params for ``language``.

    ``language`` may be an ISO-639-1 code, a BCP-47 tag, or a
    :class:`LanguageDetection`. ``region`` (ISO-3166 alpha-2) overrides the
    locale table's default country. Returns ``{}`` for unknown providers or
    languages — callers should treat that as "use provider defaults".
    """
    if isinstance(language, LanguageDetection):
        code = language.code if language.known else None
    else:
        code = language
    loc = locale_for(code)
    if loc is None:
        return {}
    if region:
        loc = LocaleInfo(loc.code, loc.bcp47, loc.primary,
                         region.upper(), loc.region)
    builder = _BUILDERS.get(_canon_provider(provider))
    return builder(loc) if builder else {}


def all_provider_params(
    language: Optional[str],
    providers: Optional[Mapping[str, Any] | list[str]] = None,
    *,
    region: Optional[str] = None,
) -> dict[str, dict[str, str]]:
    """Params for every known provider (or the given subset)."""
    names = list(providers) if providers else list(_BUILDERS)
    return {name: provider_params(language, name, region=region)
            for name in names}


def search_request_locale(
    language: Optional[str],
    region: Optional[str] = None,
) -> dict[str, Optional[str]]:
    """The generic ``language``/``region`` fields for SearchRequest/QueryPlan.

    ``language`` is normalized to the primary subtag unless the caller passed
    a full BCP-47 tag worth preserving (e.g. ``zh-TW``); ``region`` falls back
    to the locale table's default country.
    """
    loc = locale_for(language)
    if loc is None:
        return {"language": language, "region": region}
    lang_out = loc.bcp47 if "-" in (language or "") else loc.primary
    return {"language": lang_out, "region": region or loc.country}

