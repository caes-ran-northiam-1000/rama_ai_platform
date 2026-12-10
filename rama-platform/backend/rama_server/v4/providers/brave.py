"""Brave Search API adapter — keyed ``web_search`` provider.

Wraps the Brave Search API web endpoint::

    GET https://api.search.brave.com/res/v1/web/search
        ?q=…&count=…&offset=…&country=…&search_lang=…&safesearch=…
    X-Subscription-Token: <key>

The credential is **never** stored in config — pass ``secret_ref`` in one of
the :mod:`rama_server.v4.secrets` formats (``env:NAME``, ``settings:path``,
``file:/abs/path``) and the value is resolved lazily per request through a
:class:`~rama_server.v4.secrets.SecretVault`. Resolved plaintext lives only
in the vault's TTL cache; it is sent as the ``X-Subscription-Token`` header
and never logged.

Quota/telemetry: when ``health_tracker`` (a
:class:`~.health.ProviderHealthTracker`) is supplied, each call reports
latency, success/failure and captured ``x-ratelimit-*`` / quota headers.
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

_DEFAULT_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
_DEFAULT_UA = "rama-v4-brave/0.1"
_MAX_COUNT = 20  # Brave web search caps count at 20 per request


def _parse_iso(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _resolve_secret(secret_ref: str | None, vault: Any) -> str | None:
    """Resolve a secret_ref via the vault; None when unset/unresolvable."""
    if not secret_ref:
        return None
    if vault is None:
        try:
            from ..secrets import default_vault
            vault = default_vault()
        except Exception:  # noqa: BLE001 - vault must never break imports
            return None
    return vault.try_resolve(secret_ref)


class BraveSearchProvider:
    """SearchProvider over the Brave Search API (web results).

    Parameters
    ----------
    secret_ref / vault:
        Credential indirection + optional :class:`SecretVault`. Required in
        practice — :meth:`search` raises :class:`ProviderAuthError` when no
        key resolves.
    endpoint:
        API base URL (default ``https://api.search.brave.com/res/v1/web/search``).
    params:
        Static query params merged under per-request params (e.g.
        ``{"search_lang": "en", "country": "US"}``). Request
        ``options`` may override ``count``, ``offset``, ``country``,
        ``search_lang``, ``safesearch``, ``freshness``.
    health_tracker:
        Optional :class:`~.health.ProviderHealthTracker` for telemetry.
    """

    def __init__(self, *, secret_ref: str | None = None, vault: Any = None,
                 name: str = "brave", category: str = "web_search",
                 endpoint: str = _DEFAULT_ENDPOINT,
                 params: Mapping[str, Any] | None = None,
                 health_tracker: Any = None,
                 timeout: float = 15.0,
                 max_bytes: int = 2 * 1024 * 1024,
                 user_agent: str = _DEFAULT_UA) -> None:
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ProviderError(
                f"brave endpoint must be an absolute http(s) URL, got {endpoint!r}")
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
        token = _resolve_secret(self.secret_ref, self._vault)
        if not token:
            raise ProviderAuthError(
                f"{self.name}: no API credential resolved from secret_ref "
                f"{self.secret_ref!r} — configure a Brave subscription token")

        url = self._build_url(request)
        headers = {"X-Subscription-Token": token,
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
        except Exception as exc:  # noqa: BLE001 - classify unexpected as unavailable
            self._note_failure(exc, started)
            raise ProviderError(sanitize_error_text(
                f"{self.name}: unexpected fetch failure: {exc}",
                secrets=[token])) from None
        latency = time.monotonic() - started
        self._note_success(resp.headers, latency)

        try:
            payload = json.loads(resp.body.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError(
                f"{self.name}: response is not valid JSON: {exc}") from None
        if not isinstance(payload, dict):
            raise ProviderError(f"{self.name}: JSON payload is not an object")
        self._raise_for_api_error(payload, secret=token)

        retrieved_at = utcnow()
        hits: list[SearchHit] = []
        web = payload.get("web") or {}
        for row in web.get("results") or []:
            if not isinstance(row, dict):
                continue
            url_hit = str(row.get("url") or "").strip()
            if not url_hit or urlparse(url_hit).scheme not in {"http", "https"}:
                continue
            hits.append(SearchHit(
                provider=self.name,
                title=str(row.get("title") or "(untitled)")[:300],
                url=url_hit,
                snippet=(str(row["description"])[:500]
                         if row.get("description") else None),
                retrieved_at=retrieved_at,
                published_at=_parse_iso(row.get("page_age")),
                source_id=str(row["id"]) if row.get("id") else None,
            ))
            if len(hits) >= max(1, request.limit):
                break
        return hits

    # ----------------------------------------------------------- helpers --
    def _build_url(self, request: SearchRequest) -> str:
        params: dict[str, Any] = dict(self.params)
        opts = request.options or {}
        # Per-request overrides; only scalar values are URL-safe.
        for key in ("count", "offset", "country", "search_lang", "safesearch",
                    "freshness", "spellcheck", "units", "extra_snippets"):
            if key in opts and isinstance(opts[key], (str, int, float)):
                params[key] = opts[key]
        params.setdefault("q", request.query)
        params["count"] = min(max(1, int(request.limit)), _MAX_COUNT)
        if "offset" not in params:
            params["offset"] = 0
        sep = "&" if "?" in self.endpoint else "?"
        return f"{self.endpoint}{sep}{urlencode(params)}"

    @staticmethod
    def _raise_for_api_error(payload: dict, *,
                             secret: str | None = None) -> None:
        """Brave returns ``{"error": {...}}`` / ``{"type":"ErrorResponse"}``."""
        err = payload.get("error")
        scrub = lambda s: sanitize_error_text(s, secrets=[secret] if secret else ())  # noqa: E731
        if isinstance(err, dict) and err:
            code = str(err.get("code") or "")
            detail = scrub(str(err.get("detail") or err.get("message") or "")[:200])
            if "429" in code or "rate" in code.lower() or "quota" in code.lower():
                from .base import ProviderRateLimited
                raise ProviderRateLimited(f"brave api error {code}: {detail}")
            if "401" in code or "403" in code or "auth" in code.lower():
                raise ProviderAuthError(f"brave api error {code}: {detail}")
            raise ProviderError(f"brave api error {code}: {detail}")
        if payload.get("type") == "ErrorResponse":
            raise ProviderError(
                f"brave api error: {scrub(str(payload)[:200])}")

    def _note_success(self, headers: Mapping[str, str], latency_s: float) -> None:
        if self.health is not None:
            try:
                self.health.note_success(self.name, latency_s=latency_s,
                                         headers=headers)
            except Exception:  # noqa: BLE001 - telemetry never breaks search
                log.debug("health note_success failed", exc_info=True)

    def _note_failure(self, exc: BaseException, started: float) -> None:
        if self.health is not None:
            try:
                self.health.note_failure(self.name, exc,
                                         latency_s=time.monotonic() - started)
            except Exception:  # noqa: BLE001
                log.debug("health note_failure failed", exc_info=True)

    def __repr__(self) -> str:
        return (f"BraveSearchProvider(name={self.name!r}, "
                f"secret_ref={self.secret_ref!r})")
