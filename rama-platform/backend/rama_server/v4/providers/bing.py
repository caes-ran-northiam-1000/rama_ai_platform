"""Bing Web Search v7 adapter — keyed ``web_search`` provider.

Wraps the Bing Web Search REST endpoint::

    GET https://api.bing.microsoft.com/v7.0/search
        ?q=…&count=…&mkt=…&setLang=…&safesearch=…
    Ocp-Apim-Subscription-Key: <key>

> **Availability note:** Microsoft retired the Bing Search APIs for new
> customers in 2025; the ``endpoint`` is configurable so a deployment can
> point at a licensed successor or a compatible gateway without code
> changes. Verify current product availability before enabling.

Credentials resolve lazily via ``secret_ref`` + :class:`SecretVault` —
plaintext never touches config or logs. Response headers are captured for
``ProviderHealthTracker`` quota telemetry when a tracker is attached.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, UTC
from typing import Any
from collections.abc import Mapping
from urllib.parse import urlencode, urlparse

from .base import (ProviderAuthError, ProviderError, SearchHit, SearchRequest,
                   run_blocking, sanitize_error_text, utcnow)
from .health import fetch_url_with_headers

log = logging.getLogger(__name__)

_DEFAULT_ENDPOINT = "https://api.bing.microsoft.com/v7.0/search"
_DEFAULT_UA = "rama-v4-bing/0.1"
_MAX_COUNT = 50  # Bing v7 count range 1..50


def _parse_iso(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _resolve_secret(secret_ref: str | None, vault: Any) -> str | None:
    if not secret_ref:
        return None
    if vault is None:
        try:
            from ..secrets import default_vault
            vault = default_vault()
        except Exception:  # noqa: BLE001
            return None
    return vault.try_resolve(secret_ref)


class BingSearchProvider:
    """SearchProvider over Bing Web Search v7.

    Parameters mirror :class:`~.brave.BraveSearchProvider`; request
    ``options`` may override ``count``, ``mkt``, ``setLang``,
    ``safesearch``, ``offset``.
    """

    def __init__(self, *, secret_ref: str | None = None, vault: Any = None,
                 name: str = "bing", category: str = "web_search",
                 endpoint: str = _DEFAULT_ENDPOINT,
                 params: Mapping[str, Any] | None = None,
                 health_tracker: Any = None,
                 timeout: float = 15.0,
                 max_bytes: int = 2 * 1024 * 1024,
                 user_agent: str = _DEFAULT_UA) -> None:
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ProviderError(
                f"bing endpoint must be an absolute http(s) URL, got {endpoint!r}")
        self.name = name
        self.category = category
        self.endpoint = endpoint
        self.secret_ref = secret_ref
        self._vault = vault
        self.params = dict(params or {})
        self.health = health_tracker
        self.timeout = float(timeout)
        self.max_bytes = int(max_bytes)
        self.user_agent = user_agent

    # --------------------------------------------------------- protocol --
    async def search(self, request: SearchRequest) -> list[SearchHit]:
        key = _resolve_secret(self.secret_ref, self._vault)
        if not key:
            raise ProviderAuthError(
                f"{self.name}: no API credential resolved from secret_ref "
                f"{self.secret_ref!r} — configure a Bing subscription key")

        url = self._build_url(request)
        headers = {"Ocp-Apim-Subscription-Key": key,
                   "Accept": "application/json",
                   "User-Agent": self.user_agent}

        def _work():
            return fetch_url_with_headers(url, timeout=self.timeout,
                                          max_bytes=self.max_bytes,
                                          headers=headers)

        started = time.monotonic()
        try:
            resp = await run_blocking(_work)
        except ProviderError as exc:
            self._note_failure(exc, started)
            raise
        except Exception as exc:  # noqa: BLE001
            self._note_failure(exc, started)
            raise ProviderError(sanitize_error_text(
                f"{self.name}: unexpected fetch failure: {exc}",
                secrets=[key])) from None
        latency = time.monotonic() - started
        self._note_success(resp.headers, latency)

        try:
            payload = json.loads(resp.body.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError(
                f"{self.name}: response is not valid JSON: {exc}") from None
        if not isinstance(payload, dict):
            raise ProviderError(f"{self.name}: JSON payload is not an object")

        # Bing signals errors via {"error": {"code": ..., "message": ...}} or
        # an _type "ErrorResponse" payload with HTTP 200 in some gateways.
        err = payload.get("error")
        if isinstance(err, dict) and err:
            code = str(err.get("code") or "")
            detail = sanitize_error_text(
                str(err.get("message") or "")[:200],
                secrets=[key] if key else ())
            if code in {"429", "QuotaExceeded", "Throttled", "RateLimitReached"} \
                    or "quota" in detail.lower() or "rate" in detail.lower():
                from .base import ProviderRateLimited
                raise ProviderRateLimited(f"bing api error {code}: {detail}")
            if code in {"401", "403", "InvalidSubscriptionKey",
                        "AccessDenied"} or "auth" in detail.lower():
                raise ProviderAuthError(f"bing api error {code}: {detail}")
            raise ProviderError(f"bing api error {code}: {detail}")

        retrieved_at = utcnow()
        hits: list[SearchHit] = []
        web_pages = payload.get("webPages") or {}
        for row in web_pages.get("value") or []:
            if not isinstance(row, dict):
                continue
            url_hit = str(row.get("url") or "").strip()
            if not url_hit or urlparse(url_hit).scheme not in {"http", "https"}:
                continue
            # publishedDate is publisher-declared; dateLastCrawled is NOT a
            # publication time and is deliberately not mapped to published_at.
            hits.append(SearchHit(
                provider=self.name,
                title=str(row.get("name") or row.get("title") or "(untitled)")[:300],
                url=url_hit,
                snippet=(str(row["snippet"])[:500] if row.get("snippet") else None),
                retrieved_at=retrieved_at,
                published_at=_parse_iso(row.get("publishedDate")),
                source_id=None,
            ))
            if len(hits) >= max(1, request.limit):
                break
        return hits

    # ----------------------------------------------------------- helpers --
    def _build_url(self, request: SearchRequest) -> str:
        params: dict[str, Any] = dict(self.params)
        opts = request.options or {}
        for key in ("count", "offset", "mkt", "setLang", "safesearch",
                    "freshness", "textDecorations", "textFormat"):
            if key in opts and isinstance(opts[key], (str, int, float, bool)):
                params[key] = opts[key]
        params.setdefault("q", request.query)
        params["count"] = min(max(1, int(request.limit)), _MAX_COUNT)
        sep = "&" if "?" in self.endpoint else "?"
        return f"{self.endpoint}{sep}{urlencode(params)}"

    def _note_success(self, headers: Mapping[str, str], latency_s: float) -> None:
        if self.health is not None:
            try:
                self.health.note_success(self.name, latency_s=latency_s,
                                         headers=headers)
            except Exception:  # noqa: BLE001
                log.debug("health note_success failed", exc_info=True)

    def _note_failure(self, exc: BaseException, started: float) -> None:
        if self.health is not None:
            try:
                self.health.note_failure(self.name, exc,
                                         latency_s=time.monotonic() - started)
            except Exception:  # noqa: BLE001
                log.debug("health note_failure failed", exc_info=True)

    def __repr__(self) -> str:
        return f"BingSearchProvider(name={self.name!r}, secret_ref={self.secret_ref!r})"
