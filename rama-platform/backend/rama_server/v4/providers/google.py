"""Google Programmable Search (Custom Search JSON API) adapter.

Wraps::

    GET https://www.googleapis.com/customsearch/v1
        ?key=<api_key>&cx=<search_engine_id>&q=…&num=…&start=…&lr=…&safe=…

Two credentials are required — ``secret_ref`` resolves the API key through
:class:`~rama_server.v4.secrets.SecretVault`; ``cx`` (the Programmable
Search Engine ID) is a non-secret identifier kept in plain config.

API constraints honored here: ``num`` is clamped to 1–10 per request;
deeper pagination uses ``start`` (1-based result offset) via
``request.options["start"]`` or ``params["start"]``.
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

_DEFAULT_ENDPOINT = "https://www.googleapis.com/customsearch/v1"
_DEFAULT_UA = "rama-v4-google-cse/0.1"
_MAX_NUM = 10  # CSE returns at most 10 results per request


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


def _item_published_at(item: dict) -> datetime | None:
    """Best-effort publisher-declared timestamp from CSE metadata.

    Checks ``pagemap.metatags`` article/og date fields, then ``date``.
    Never falls back to retrieval/crawl times.
    """
    pagemap = item.get("pagemap") or {}
    for meta in pagemap.get("metatags") or []:
        if not isinstance(meta, dict):
            continue
        for key in ("article:published_time", "article:modified_time",
                    "og:updated_time", "date", "publish_date"):
            parsed = _parse_iso(meta.get(key))
            if parsed is not None:
                return parsed
    return _parse_iso(item.get("date"))


class GoogleSearchProvider:
    """SearchProvider over the Programmable Search JSON API.

    Parameters
    ----------
    secret_ref / vault:
        Resolves the Google API key (``env:GOOGLE_API_KEY`` etc.).
    cx:
        Programmable Search Engine ID — required, non-secret config.
    endpoint / params:
        API base URL and static params (``lr`` language restrict,
        ``gl`` country, ``safe``, ``searchType``…).
    health_tracker:
        Optional :class:`~.health.ProviderHealthTracker`.
    """

    def __init__(self, *, secret_ref: str | None = None, vault: Any = None,
                 cx: str | None = None,
                 name: str = "google_cse", category: str = "web_search",
                 endpoint: str = _DEFAULT_ENDPOINT,
                 params: Mapping[str, Any] | None = None,
                 health_tracker: Any = None,
                 timeout: float = 15.0,
                 max_bytes: int = 2 * 1024 * 1024,
                 user_agent: str = _DEFAULT_UA) -> None:
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ProviderError(
                f"google cse endpoint must be an absolute http(s) URL, got {endpoint!r}")
        self.name = name
        self.category = category
        self.endpoint = endpoint
        self.secret_ref = secret_ref
        self._vault = vault
        self.cx = (cx or "").strip() or None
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
                f"{self.secret_ref!r} — configure a Google API key")
        if not self.cx:
            raise ProviderAuthError(
                f"{self.name}: missing 'cx' (Programmable Search Engine ID)")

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
        for row in payload.get("items") or []:
            if not isinstance(row, dict):
                continue
            url_hit = str(row.get("link") or "").strip()
            if not url_hit or urlparse(url_hit).scheme not in {"http", "https"}:
                continue
            hits.append(SearchHit(
                provider=self.name,
                title=str(row.get("title") or "(untitled)")[:300],
                url=url_hit,
                snippet=(str(row["snippet"])[:500] if row.get("snippet") else None),
                retrieved_at=retrieved_at,
                published_at=_item_published_at(row),
                source_id=None,
            ))
            if len(hits) >= max(1, request.limit):
                break
        return hits

    # ----------------------------------------------------------- helpers --
    def _build_url(self, request: SearchRequest, api_key: str) -> str:
        params: dict[str, Any] = dict(self.params)
        opts = request.options or {}
        for key in ("num", "start", "lr", "gl", "safe", "searchType",
                    "fileType", "imgSize", "rights"):
            if key in opts and isinstance(opts[key], (str, int, float)):
                params[key] = opts[key]
        params.setdefault("q", request.query)
        params["key"] = api_key
        params["cx"] = self.cx
        # CSE hard-caps num at 10; start is 1-based.
        params["num"] = min(max(1, int(request.limit)), _MAX_NUM)
        try:
            params["start"] = max(1, int(params.get("start", 1)))
        except (TypeError, ValueError):
            params["start"] = 1
        sep = "&" if "?" in self.endpoint else "?"
        return f"{self.endpoint}{sep}{urlencode(params)}"

    @staticmethod
    def _raise_for_api_error(payload: dict, *,
                             secret: str | None = None) -> None:
        err = payload.get("error")
        if not isinstance(err, dict) or not err:
            return
        # Google API error shape: {"error": {"code": 400, "message": ...,
        #   "errors": [{"reason": "dailyLimitExceeded"|"keyInvalid"|...}]}}
        reasons = [str(e.get("reason") or "") for e in err.get("errors") or []
                   if isinstance(e, dict)]
        reason = reasons[0] if reasons else ""
        message = sanitize_error_text(
            str(err.get("message") or "")[:200],
            secrets=[secret] if secret else ())
        blob = f"{reason} {message}".lower()
        if any(k in blob for k in ("quota", "ratelimit", "dailylimit",
                                   "userratelimit", "toomanyrequests")):
            from .base import ProviderRateLimited
            raise ProviderRateLimited(f"google cse error {reason or err.get('code')}: {message}")
        if any(k in blob for k in ("keyinvalid", "badrequestkey", "auth",
                                   "forbidden", "accessnotconfigured")):
            raise ProviderAuthError(f"google cse error {reason or err.get('code')}: {message}")
        code = err.get("code")
        if isinstance(code, int) and code >= 500:
            from .base import ProviderUnavailable
            raise ProviderUnavailable(f"google cse error {code}: {message}")
        raise ProviderError(f"google cse error {reason or code}: {message}")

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
        return (f"GoogleSearchProvider(name={self.name!r}, cx={self.cx!r}, "
                f"secret_ref={self.secret_ref!r})")
