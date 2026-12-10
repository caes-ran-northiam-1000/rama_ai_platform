"""Keyless public-JSON API adapter — proof of the structured-data pattern.

Wraps APIs that need no credential, e.g. the Hacker News Algolia search API
(``https://hn.algolia.com/api/v1/search?query=…``). The same class shape
works for any JSON search endpoint: subclass or configure ``endpoint`` /
``response_mapper``.

Optional credential hook: if ``api_key_ref`` / ``api_key`` are supplied the
adapter resolves them through :class:`~rama_server.v4.secrets.SecretVault`
(``secret_ref`` formats ``env:``/``settings:``/``file:``) and sends the value
as ``X-Api-Key`` — never storing plaintext beyond the vault's TTL cache.
Keyless endpoints simply omit it.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, UTC
from typing import Any
from collections.abc import Callable
from urllib.parse import urlencode, urlparse

from .base import (ProviderError, SearchHit, SearchRequest,
                   fetch_url_bytes, run_blocking, sanitize_error_text,
                   utcnow)

log = logging.getLogger(__name__)

#: Built-in endpoint presets. ``mapper`` names a method on the provider.
_PRESETS: dict[str, dict[str, Any]] = {
    "hn_algolia": {
        "endpoint": "https://hn.algolia.com/api/v1/search",
        "mapper": "_map_hn_algolia",
        "description": "Hacker News full-text search (Algolia, keyless).",
    },
    "hn_algolia_stories": {
        "endpoint": "https://hn.algolia.com/api/v1/search_by_date",
        "mapper": "_map_hn_algolia",
        "description": "Hacker News search sorted by date (Algolia, keyless).",
    },
}


def _parse_iso(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt
    except ValueError:
        return None


def _default_json_loads(data: bytes) -> Any:
    return json.loads(data.decode("utf-8", errors="replace"))


class PublicJsonProvider:
    """SearchProvider over a public JSON search API.

    Parameters
    ----------
    api:
        Preset name (``"hn_algolia"``, ``"hn_algolia_stories"``) or ``"custom"``.
    endpoint:
        Required for ``api="custom"`` — full URL template; ``{query}`` and
        ``{limit}`` placeholders are substituted, everything else must be
        literal (query params can also be passed via ``params``).
    params:
        Extra static query parameters merged into the request.
    secret_ref / vault:
        Optional credential indirection resolved lazily per request via a
        :class:`~rama_server.v4.secrets.SecretVault`. The resolved value is
        sent as the ``X-Api-Key`` header — plaintext never touches config.
    response_mapper:
        Optional callable ``(payload: dict) -> list[dict]`` returning raw hit
        dicts with keys ``title``, ``url``, ``snippet``, ``published_at``,
        ``source_id``. Defaults to the preset's mapper.
    """

    def __init__(self, api: str = "hn_algolia", *, name: str | None = None,
                 category: str = "web_search", endpoint: str | None = None,
                 params: dict[str, Any] | None = None,
                 secret_ref: str | None = None, vault: Any = None,
                 response_mapper: Callable[[dict], list[dict]] | None = None,
                 timeout: float = 15.0, max_bytes: int = 1024 * 1024,
                 headers: dict[str, str] | None = None) -> None:
        if api not in _PRESETS and api != "custom":
            raise ProviderError(f"unknown public-json api preset '{api}' "
                                f"(known: {sorted(_PRESETS) + ['custom']})")
        preset = _PRESETS.get(api, {})
        self.api = api
        self.name = name or f"public_json_{api}"
        self.category = category
        self.endpoint = endpoint or preset.get("endpoint")
        if not self.endpoint:
            raise ProviderError(f"api '{api}' requires an endpoint URL")
        parsed = urlparse(self.endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ProviderError(f"endpoint must be an absolute http(s) URL, got {self.endpoint!r}")
        self.params = dict(params or {})
        self.secret_ref = secret_ref
        self._vault = vault
        self._mapper = response_mapper or self._preset_mapper(api)
        self.timeout = float(timeout)
        self.max_bytes = int(max_bytes)
        self.headers = dict(headers or {})

    # --------------------------------------------------------- protocol --
    async def search(self, request: SearchRequest) -> list[SearchHit]:
        url = self._build_url(request)
        headers = dict(self.headers)
        api_key = self._resolve_key()
        if api_key:
            headers["X-Api-Key"] = api_key

        def _work() -> bytes:
            return fetch_url_bytes(url, timeout=self.timeout,
                                   max_bytes=self.max_bytes, headers=headers)

        try:
            data = await run_blocking(_work)
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(sanitize_error_text(
                f"{self.name}: unexpected fetch failure: {exc}",
                secrets=[api_key] if api_key else ())) from None
        try:
            payload = _default_json_loads(data)
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError(f"{self.name}: response is not valid JSON: {exc}") from None
        if not isinstance(payload, dict):
            raise ProviderError(f"{self.name}: JSON payload is not an object")
        raw_hits = self._mapper(payload)

        retrieved_at = utcnow()
        hits: list[SearchHit] = []
        for raw in raw_hits:
            hit_url = str(raw.get("url") or "").strip()
            if not hit_url or urlparse(hit_url).scheme not in {"http", "https"}:
                continue  # Algolia 'story'/'comment' hits without links
            title = str(raw.get("title") or "(untitled)")[:300]
            hits.append(SearchHit(
                provider=self.name,
                title=title,
                url=hit_url,
                snippet=(str(raw["snippet"])[:500] if raw.get("snippet") else None),
                retrieved_at=retrieved_at,
                published_at=raw.get("published_at")
                if isinstance(raw.get("published_at"), datetime) else None,
                source_id=str(raw["source_id"]) if raw.get("source_id") else None,
            ))
            if len(hits) >= max(1, request.limit):
                break
        return hits

    # ----------------------------------------------------------- helpers --
    def _preset_mapper(self, api: str) -> Callable[[dict], list[dict]]:
        if api in _PRESETS:
            return getattr(self, _PRESETS[api]["mapper"])
        return self._map_generic_hits

    def _resolve_key(self) -> str | None:
        if not self.secret_ref:
            return None
        if self._vault is None:
            try:
                from ..secrets import default_vault
                self._vault = default_vault()
            except Exception:  # noqa: BLE001
                return None
        return self._vault.try_resolve(self.secret_ref)

    def _build_url(self, request: SearchRequest) -> str:
        params: dict[str, Any] = dict(self.params)
        params.update({k: v for k, v in (request.options or {}).items()
                       if isinstance(v, (str, int, float))})
        # Endpoint may carry {query}/{limit} placeholders; remaining params
        # are appended as a query string.
        url = (self.endpoint
               .replace("{query}", request.query)
               .replace("{limit}", str(request.limit)))
        # Preset defaults: HN Algolia wants query + hitsPerPage (+ tags).
        if self.api.startswith("hn_algolia"):
            params.setdefault("query", request.query)
            params.setdefault("hitsPerPage", request.limit)
        tags = (request.options or {}).get("tags")
        if tags and "tags" not in params:
            params["tags"] = tags
        if params:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{urlencode(params)}"
        return url

    # --------------------------------------------------- response mappers --
    def _map_hn_algolia(self, payload: dict) -> list[dict]:
        """Algolia ``search``/``search_by_date`` → raw hit dicts."""
        out: list[dict] = []
        for hit in payload.get("hits") or []:
            if not isinstance(hit, dict):
                continue
            object_id = hit.get("objectID")
            url = hit.get("url") or ""
            if not url and object_id:
                # Ask HN items link back to the story page.
                url = f"https://news.ycombinator.com/item?id={object_id}"
            points = hit.get("points")
            num_comments = hit.get("num_comments")
            meta = []
            if isinstance(points, int):
                meta.append(f"{points} points")
            if isinstance(num_comments, int):
                meta.append(f"{num_comments} comments")
            snippet = " · ".join(meta)
            story_text = hit.get("story_text")
            if story_text:
                snippet = f"{snippet + ' — ' if snippet else ''}{str(story_text)[:300]}"
            out.append({
                "title": hit.get("title") or hit.get("story_title") or "(untitled)",
                "url": url,
                "snippet": snippet or None,
                "published_at": _parse_iso(hit.get("created_at")),
                "source_id": str(object_id) if object_id is not None else None,
            })
        return out

    def _map_generic_hits(self, payload: dict) -> list[dict]:
        """Best-effort mapper for ``{"results": [...]}``-style APIs."""
        rows = payload.get("results") or payload.get("items") or payload.get("data") or []
        out: list[dict] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            out.append({
                "title": row.get("title") or row.get("name") or "(untitled)",
                "url": row.get("url") or row.get("link") or "",
                "snippet": row.get("snippet") or row.get("description")
                or row.get("summary"),
                "published_at": _parse_iso(
                    row.get("published_at") or row.get("created_at")
                    or row.get("date")),
                "source_id": str(row.get("id")) if row.get("id") is not None else None,
            })
        return out

    def __repr__(self) -> str:
        return f"PublicJsonProvider(name={self.name!r}, api={self.api!r}, endpoint={self.endpoint!r})"
