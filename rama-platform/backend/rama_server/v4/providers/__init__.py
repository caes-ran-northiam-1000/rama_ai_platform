"""Provider adapters for the v4 search/fetch surface.

Shared contracts (:class:`SearchRequest`, :class:`SearchHit`,
:class:`SearchProvider`) live in :mod:`.base`; :class:`ProviderRegistry`
lives in :mod:`.registry`. Adapters are dependency-free and may be used
without the registry.
"""
from .base import (ProviderAuthError, ProviderError, ProviderErrorKind,
                   ProviderHTTPError, ProviderRateLimited,
                   ProviderUnavailable, SearchHit, SearchProvider,
                   SearchRequest, classify_http, fetch_url_bytes)
from .public_json_provider import PublicJsonProvider
from .registry import HEALTH_STATES, ProviderRegistry
from .rss_provider import RSSProvider, parse_feed

__all__ = [
    "HEALTH_STATES",
    "ProviderAuthError",
    "ProviderError",
    "ProviderErrorKind",
    "ProviderHTTPError",
    "ProviderRateLimited",
    "ProviderRegistry",
    "ProviderUnavailable",
    "PublicJsonProvider",
    "RSSProvider",
    "SearchHit",
    "SearchProvider",
    "SearchRequest",
    "classify_http",
    "fetch_url_bytes",
    "parse_feed",
]
