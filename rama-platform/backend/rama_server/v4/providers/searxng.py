"""Self-hosted SearXNG adapter — keyless ``web_search`` provider.

Wraps a SearXNG instance's JSON API::

    GET {base_url}/search?q=…&format=json&language=…&safesearch=…

No API key is required — but ``base_url`` **must** be configured explicitly
pointing at the deployment's own SearXNG instance (SearXNG's JSON format is
disabled by default upstream; operators enable it in ``settings.yml`` under
``search.formats``). There is intentionally no hardcoded public default —
a provider that silently queried someone else's instance would be a
privacy/correctness bug.

``base_url`` may be ``http`` or ``https`` (self-hosted instances are often
plain HTTP on a LAN); the shared fetch helper still enforces the scheme
allowlist and byte caps.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, UTC
from typing import Any
from collections.abc import Mapping
from urllib.parse import urlencode, urlparse, urljoin

from .base import (ProviderError, SearchHit, SearchRequest,
                   run_blocking, sanitize_error_text, utcnow)
from .health import fetch_url_with_headers

log = logging.getLogger(__name__)

_DEFAULT_UA = "rama-v4-searxng/0.1"


def _parse_iso(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class SearXNGProvider:
    """SearchProvider over a self-hosted SearXNG JSON endpoint.

    Parameters
    ----------
    base_url:
        Root URL of the SearXNG instance, e.g. ``http://searxng.local:8080``.
        ``/search`` is appended; a trailing ``/`` is tolerated.
    params:
        Static query params merged per request — useful: ``language``,
        ``safesearch`` (0/1/2), ``engines`` (comma list or ``!bang``),
        ``categories``, ``time_range``.
    request.options overrides:
        ``language``, ``safesearch``, ``engines``, ``categories``,
        ``time_range``, ``pageno`` (SearXNG pagination).
    health_tracker:
        Optional :class:`~.health.ProviderHealthTracker`.
    """

    def __init__(self, *, base_url: str,
                 name: str = "searxng", category: str = "web_search",
                 params: Mapping[str, Any] | None = None,
                 health_tracker: Any = None,
                 timeout: float = 15.0,
                 max_bytes: int = 2 * 1024 * 1024,
                 user_agent: str = _DEFAULT_UA) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ProviderError(
                f"searxng base_url must be an absolute http(s) URL, got {base_url!r}")
        self.name = name
        self.category = category
        self.base_url = base_url.rstrip("/")
        self.endpoint = urljoin(self.base_url + "/", "search")
        self.params = dict(params or {})
        self.health = health_tracker
        self.timeout = float(timeout)
        self.max_bytes = int(max_bytes)
        self.user_agent = user_agent

    # --------------------------------------------------------- protocol --
    async def search(self, request: SearchRequest) -> list[SearchHit]:
        url = self._build_url(request)
        headers = {"Accept": "application/json",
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
                f"{self.name}: unexpected fetch failure: {exc}")) from None
        latency = time.monotonic() - started
        self._note_success(resp.headers, latency)

        try:
            payload = json.loads(resp.body.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError(
                f"{self.name}: response is not valid JSON: {exc} "
                f"(is 'format=json' enabled on this SearXNG instance?)") from None
        if not isinstance(payload, dict):
            raise ProviderError(f"{self.name}: JSON payload is not an object")

        retrieved_at = utcnow()
        hits: list[SearchHit] = []
        seen: set[str] = set()
        for row in payload.get("results") or []:
            if not isinstance(row, dict):
                continue
            url_hit = str(row.get("url") or "").strip()
            if not url_hit or urlparse(url_hit).scheme not in {"http", "https"}:
                continue
            if url_hit in seen:  # SearXNG can return the same URL from 2 engines
                continue
            seen.add(url_hit)
            hits.append(SearchHit(
                provider=self.name,
                title=str(row.get("title") or "(untitled)")[:300],
                url=url_hit,
                snippet=(str(row["content"])[:500]
                         if row.get("content") else None),
                retrieved_at=retrieved_at,
                published_at=_parse_iso(row.get("publishedDate")),
                source_id=(f"{row.get('engine')}:{row.get('score')}"
                           if row.get("engine") else None),
            ))
            if len(hits) >= max(1, request.limit):
                break
        return hits

    # ----------------------------------------------------------- helpers --
    def _build_url(self, request: SearchRequest) -> str:
        params: dict[str, Any] = dict(self.params)
        opts = request.options or {}
        for key in ("language", "safesearch", "engines", "categories",
                    "time_range", "pageno", "order"):
            if key in opts and isinstance(opts[key], (str, int, float)):
                params[key] = opts[key]
        params["q"] = request.query
        params["format"] = "json"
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
        return f"SearXNGProvider(name={self.name!r}, base_url={self.base_url!r})"
