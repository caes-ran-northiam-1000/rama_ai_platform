"""OWIS-facing adapter for the v4 multilingual layer.

Thin shim over :mod:`rama_server.v4.lang` so OWIS code (orchestrator,
provider adapters) can pull language context without importing the package
layout directly. Owns no state — all behavior lives in
:class:`~rama_server.v4.lang.service.LangService`.

Typical use inside a provider adapter::

    from rama_server.v4.owis.lang import prepare_search_request

    request, ctx = prepare_search_request(request)
    brave_params = ctx.params_for("brave")   # {"country": "us"}
"""
from __future__ import annotations

from typing import Optional

from ..lang import LangContext, LangService
from ..lang.providers import provider_params, search_request_locale
from .contracts import SearchRequest

_DEFAULT_SERVICE = LangService()


def get_service(**kwargs: object) -> LangService:
    """Return a configured LangService (shared default when ``kwargs`` empty)."""
    if kwargs:
        return LangService(**kwargs)  # type: ignore[arg-type]
    return _DEFAULT_SERVICE


def analyze(query: str, service: Optional[LangService] = None) -> LangContext:
    """Detect + normalize + provider params for a raw query string."""
    return (service or _DEFAULT_SERVICE).analyze(query)


def prepare_search_request(
    request: SearchRequest,
    service: Optional[LangService] = None,
    *,
    override: bool = False,
    use_detected_query: bool = False,
) -> tuple[SearchRequest, LangContext]:
    """Fill ``language``/``region`` on a SearchRequest from detection.

    Never overwrites an explicit ``request.language`` unless
    ``override=True``. Returns the (possibly new) request plus the
    :class:`LangContext` carrying per-provider params and ranking hints.
    """
    return (service or _DEFAULT_SERVICE).prepare_request(
        request, override=override, use_detected_query=use_detected_query)


def locale_params(
    language: Optional[str],
    provider: str,
    *,
    region: Optional[str] = None,
) -> dict:
    """Convenience re-export: provider-specific locale params."""
    return provider_params(language, provider, region=region)


def request_locale(
    language: Optional[str],
    region: Optional[str] = None,
) -> dict:
    """``{language, region}`` fields for SearchRequest/QueryPlan."""
    return search_request_locale(language, region)


__all__ = [
    "LangContext",
    "LangService",
    "analyze",
    "get_service",
    "locale_params",
    "prepare_search_request",
    "request_locale",
]
