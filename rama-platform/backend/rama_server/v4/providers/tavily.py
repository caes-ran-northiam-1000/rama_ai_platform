"""Tavily search provider (``category="web_search"``).

Tavily (https://tavily.com) is a search-API optimized for LLM/RAG use:
``POST /search`` with ``api_key`` in the JSON body, returns
``{results: [{title, url, content, published_date, score}]}``.

Auth: ``secret_ref`` resolved through ``v4.secrets`` (``env:``/``settings:``/
``file:``) — never persisted or logged.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Mapping

import httpx

from .base import (ProviderAuthError, ProviderError, ProviderRateLimited,
                   ProviderUnavailable, SearchHit, SearchRequest,
                   sanitize_error_text)

_DEFAULT_ENDPOINT = "https://api.tavily.com/search"
_DEFAULT_UA = "rama-owis-tavily/1.0"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _resolve_secret(secret_ref: str | None, vault: Any) -> str | None:
    if not secret_ref:
        return None
    if vault is not None and hasattr(vault, "try_resolve"):
        try:
            return vault.try_resolve(secret_ref)
        except Exception:  # noqa: BLE001
            return None
    return None


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc)
        s = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:  # noqa: BLE001
        return None


class TavilyProvider:
    """SearchProvider over the Tavily Search API.

    Parameters
    ----------
    secret_ref / vault:
        Resolves the Tavily API key.
    endpoint:
        Defaults to ``https://api.tavily.com/search``.
    params:
        Static JSON-body extras — ``search_depth`` (``basic``|``advanced``),
        ``include_answer``, ``include_raw_content``, ``topic``
        (``general``|``news``|``finance``), ``days``, ``country``.
    request.options overrides:
        ``search_depth``, ``topic``, ``days``, ``include_answer``.
    """

    def __init__(self, *, secret_ref: str | None = None, vault: Any = None,
                 name: str = "tavily", category: str = "web_search",
                 endpoint: str = _DEFAULT_ENDPOINT,
                 params: Mapping[str, Any] | None = None,
                 health_tracker: Any = None,
                 timeout: float = 20.0,
                 max_bytes: int = 2 * 1024 * 1024,
                 user_agent: str = _DEFAULT_UA) -> None:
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
        api_key = _resolve_secret(self.secret_ref, self._vault)
        if not api_key:
            raise ProviderAuthError(
                "tavily: no API key resolved from secret_ref")

        opts = dict(request.options or {})
        body: dict[str, Any] = {
            "api_key": api_key,
            "query": request.query,
            "max_results": max(1, min(int(request.limit or 10), 20)),
            "include_answer": bool(opts.get(
                "include_answer", self.params.get("include_answer", False))),
            "search_depth": str(opts.get(
                "search_depth", self.params.get("search_depth", "basic"))),
        }
        for key in ("topic", "days", "country", "include_raw_content",
                    "include_images", "include_domains", "exclude_domains"):
            val = opts.get(key, self.params.get(key))
            if val is not None:
                body[key] = val
        if request.domains:
            body["include_domains"] = list(request.domains)

        headers = {"Content-Type": "application/json",
                   "User-Agent": self.user_agent}
        retrieved_at = _utcnow()
        try:
            async with httpx.AsyncClient(
                    timeout=self.timeout, follow_redirects=True,
                    trust_env=False) as client:
                resp = await client.post(self.endpoint, json=body,
                                         headers=headers)
        except httpx.TimeoutException as exc:
            raise ProviderError(sanitize_error_text(
                f"tavily timeout: {exc}", secrets=[api_key])) from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(sanitize_error_text(
                f"tavily network error: {exc}",
                secrets=[api_key])) from exc

        if resp.status_code == 401 or resp.status_code == 403:
            raise ProviderAuthError(
                f"tavily auth failed HTTP {resp.status_code}")
        if resp.status_code == 429:
            raise ProviderRateLimited("tavily rate limited (429)")
        if resp.status_code >= 500:
            raise ProviderUnavailable(
                f"tavily HTTP {resp.status_code}")
        if resp.status_code != 200:
            raise ProviderError(sanitize_error_text(
                f"tavily HTTP {resp.status_code}: {resp.text[:200]}",
                secrets=[api_key]))

        try:
            data = json.loads(resp.content[: self.max_bytes])
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"tavily invalid JSON: {exc}") from exc

        hits: list[SearchHit] = []
        for row in (data.get("results") or [])[: body["max_results"]]:
            url = str(row.get("url") or "").strip()
            if not url:
                continue
            hits.append(SearchHit(
                provider=self.name,
                title=str(row.get("title") or "(untitled)")[:300],
                url=url,
                snippet=(str(row.get("content") or "")[:500] or None),
                retrieved_at=retrieved_at,
                published_at=_parse_dt(row.get("published_date")),
            ))
        return hits
