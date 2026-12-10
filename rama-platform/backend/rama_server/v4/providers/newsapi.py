"""NewsAPI.org adapter — keyed ``news`` provider.

Wraps the NewsAPI REST API::

    GET https://newsapi.org/v2/everything
        ?q=…&from=…&to=…&pageSize=…&sortBy=…&language=…&apiKey=<key>
    GET https://newsapi.org/v2/top-headlines   (via options["endpoint"])

The API key resolves lazily via ``secret_ref`` + :class:`SecretVault` and is
sent as the ``apiKey`` query parameter (NewsAPI's documented auth scheme).
Note the key therefore appears in the request URL — it is never logged and
never included in error messages we raise.

Date semantics: NewsAPI ``publishedAt`` is the publisher-declared
publication timestamp — mapped to ``SearchHit.published_at`` only; there is
no updated_at in the payload and none is inferred.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, UTC
from typing import Any
from collections.abc import Mapping
from urllib.parse import urlencode, urlparse

from .base import (ProviderAuthError, ProviderError, ProviderRateLimited,
                   SearchHit, SearchRequest, run_blocking, sanitize_error_text,
                   utcnow)
from .health import fetch_url_with_headers

log = logging.getLogger(__name__)

_DEFAULT_ENDPOINT = "https://newsapi.org/v2/everything"
_TOP_HEADLINES = "https://newsapi.org/v2/top-headlines"
_DEFAULT_UA = "rama-v4-newsapi/0.1"
_MAX_PAGE_SIZE = 100
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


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


def _strip_html(text: str, limit: int = 400) -> str:
    text = _TAG_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()[:limit]


class NewsAPIProvider:
    """SearchProvider over NewsAPI.org (``category="news"``).

    Parameters
    ----------
    secret_ref / vault:
        Resolves the NewsAPI key (``env:NEWSAPI_KEY`` etc.).
    endpoint:
        ``"everything"`` (default) or ``"top-headlines"``; an absolute URL
        may also be passed for compatible gateways.
    params:
        Static query params — ``language``, ``sortBy``, ``sources``,
        ``domains``, ``excludeDomains``, ``country`` (top-headlines).
    request.options overrides:
        ``from``/``to`` (ISO dates or ``YYYY-MM-DD``), ``page``,
        ``pageSize``, ``sortBy``, ``language``, ``endpoint`` (per-request
        switch between everything/top-headlines).
    """

    def __init__(self, *, secret_ref: str | None = None, vault: Any = None,
                 name: str = "newsapi", category: str = "news",
                 endpoint: str = _DEFAULT_ENDPOINT,
                 params: Mapping[str, Any] | None = None,
                 health_tracker: Any = None,
                 timeout: float = 15.0,
                 max_bytes: int = 2 * 1024 * 1024,
                 user_agent: str = _DEFAULT_UA) -> None:
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ProviderError(
                f"newsapi endpoint must be an absolute http(s) URL, got {endpoint!r}")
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
                f"{self.name}: no API key resolved from secret_ref "
                f"{self.secret_ref!r} — configure a NewsAPI key")

        url = self._build_url(request, api_key)
        headers = {"Accept": "application/json", "User-Agent": self.user_agent}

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
                secrets=[api_key])) from None
        latency = time.monotonic() - started
        self._note_success(resp.headers, latency)

        try:
            payload = json.loads(resp.body.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError(
                f"{self.name}: response is not valid JSON: {exc}") from None
        if not isinstance(payload, dict):
            raise ProviderError(f"{self.name}: JSON payload is not an object")
        self._raise_for_api_error(payload, secret=api_key)

        retrieved_at = utcnow()
        hits: list[SearchHit] = []
        for row in payload.get("articles") or []:
            if not isinstance(row, dict):
                continue
            url_hit = str(row.get("url") or "").strip()
            if not url_hit or urlparse(url_hit).scheme not in {"http", "https"}:
                continue
            source = row.get("source") or {}
            source_name = source.get("name") if isinstance(source, dict) else None
            hits.append(SearchHit(
                provider=self.name,
                title=str(row.get("title") or "(untitled)")[:300],
                url=url_hit,
                snippet=(_strip_html(str(row["description"]))
                         if row.get("description") else None),
                retrieved_at=retrieved_at,
                published_at=_parse_iso(row.get("publishedAt")),
                source_id=(str(row["url"]) if row.get("url") else None),
            ))
            # source name rides in snippet prefix when present
            if source_name and hits[-1].snippet is not None:
                hits[-1] = SearchHit(
                    provider=self.name, title=hits[-1].title, url=hits[-1].url,
                    snippet=f"{source_name} — {hits[-1].snippet}"[:500],
                    retrieved_at=retrieved_at,
                    published_at=hits[-1].published_at,
                    source_id=hits[-1].source_id)
            if len(hits) >= max(1, request.limit):
                break
        return hits

    # ----------------------------------------------------------- helpers --
    def _endpoint_for(self, request: SearchRequest) -> str:
        opts = request.options or {}
        choice = str(opts.get("endpoint") or "").strip().lower()
        if choice in {"top-headlines", "top_headlines", "headlines"}:
            return _TOP_HEADLINES
        if choice in {"everything", ""}:
            return self.endpoint
        # Allow an absolute URL override for compatible gateways.
        if urlparse(choice).scheme in {"http", "https"}:
            return choice
        return self.endpoint

    def _build_url(self, request: SearchRequest, api_key: str) -> str:
        endpoint = self._endpoint_for(request)
        params: dict[str, Any] = dict(self.params)
        opts = request.options or {}
        for key in ("from", "to", "page", "pageSize", "sortBy", "language",
                    "sources", "domains", "excludeDomains", "country",
                    "category", "q"):
            if key in opts and isinstance(opts[key], (str, int, float)):
                params[key] = opts[key]
        params.setdefault("q", request.query)
        # NewsAPI date params accept YYYY-MM-DD or full ISO.
        for dk in ("from", "to"):
            if dk in params:
                params[dk] = str(params[dk])
        params["pageSize"] = min(max(1, int(params.get("pageSize", 20))),
                                 _MAX_PAGE_SIZE)
        params.setdefault("page", 1)
        params["apiKey"] = api_key
        sep = "&" if "?" in endpoint else "?"
        return f"{endpoint}{sep}{urlencode(params)}"

    @staticmethod
    def _raise_for_api_error(payload: dict, *, secret: str | None = None) -> None:
        """NewsAPI reports errors as {"status": "error", "code": ..., "message": ...}."""
        if payload.get("status") != "error":
            return
        code = str(payload.get("code") or "")
        # Provider-supplied messages may echo the credential — scrub before
        # the text can reach logs, history or API responses.
        message = sanitize_error_text(
            str(payload.get("message") or "")[:200],
            secrets=[secret] if secret else ())
        blob = f"{code} {message}".lower()
        if any(k in blob for k in ("rate", "quota", "limit")) and "invalid" not in blob:
            raise ProviderRateLimited(f"newsapi error {code}: {message}")
        if any(k in blob for k in ("apikeyinvalid", "apikeydisabled",
                                   "unauthorized", "forbidden", "auth")):
            raise ProviderAuthError(f"newsapi error {code}: {message}")
        raise ProviderError(f"newsapi error {code}: {message}")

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
        return f"NewsAPIProvider(name={self.name!r}, secret_ref={self.secret_ref!r})"
