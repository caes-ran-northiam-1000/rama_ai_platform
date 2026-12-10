"""CoinGecko adapter — ``market_data`` category provider (keyless by default).

Endpoints used::

    GET /search?query=…                                  coin discovery → SearchHit
    GET /simple/price?ids=…&vs_currencies=…&include_last_updated_at=true
    GET /coins/markets?vs_currency=…&ids=…&price_change_percentage=24h

CoinGecko's public API needs no key; a demo/pro key can still be supplied
via ``secret_ref`` and is sent as ``x-cg-demo-api-key`` /
``x-cg-pro-api-key`` (``api_key_header`` selects which) to lift rate
limits — plaintext never touches config.

DataPoint mapping (``market_data_semantics``):

- ``asset_id``    ← ``id`` (e.g. ``"bitcoin"``) — ticker alone is ambiguous
- ``symbol``      ← ``symbol`` upper-cased
- ``quote_currency`` ← requested ``vs_currency``
- ``price``       ← ``current_price`` as **string** (no float lies)
- ``price_type``  ← ``"reference"`` (CoinGecko aggregates exchanges; it is
  not a single-venue last trade)
- ``venue``       ← ``"coingecko"`` (aggregated index)
- ``observed_at`` ← ``last_updated`` (exchange-side timestamp)
- ``retrieved_at``← fetch time — never conflated with ``observed_at``
- ``stale``       ← filled by :class:`~.market_data.MarketDataService`
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, UTC
from typing import Any
from collections.abc import Iterable, Mapping
from urllib.parse import urlencode, urlparse

from .base import (ProviderAuthError, ProviderError, ProviderRateLimited,
                   SearchHit, SearchRequest, run_blocking, sanitize_error_text,
                   utcnow)
from .health import fetch_url_with_headers
from .market_data import DataPoint

log = logging.getLogger(__name__)

_DEFAULT_BASE_URL = "https://api.coingecko.com/api/v3"
_DEFAULT_UA = "rama-v4-coingecko/0.1"
_MAX_IDS_PER_CALL = 250  # /coins/markets ids param is comma-joined; keep URLs sane
_COIN_PAGE = "https://www.coingecko.com/en/coins"

#: Header names CoinGecko accepts for demo/pro keys.
_API_KEY_HEADERS = ("x-cg-demo-api-key", "x-cg-pro-api-key")


def _parse_iso(raw: Any) -> datetime | None:
    if not raw:
        return None
    if isinstance(raw, (int, float)):
        # CoinGecko emits unix seconds in some payloads.
        try:
            return datetime.fromtimestamp(float(raw), tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(raw, str):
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


class CoinGeckoProvider:
    """Market-data provider over the CoinGecko public API.

    Parameters
    ----------
    secret_ref / vault / api_key_header:
        Optional credential for higher rate limits. ``api_key_header`` must
        be ``"x-cg-demo-api-key"`` (default) or ``"x-cg-pro-api-key"``.
    base_url:
        API root (default ``https://api.coingecko.com/api/v3``); override
        for self-hosted/proxy deployments.
    params:
        Static params merged into every call (e.g. ``{"locale": "en"}``).
    health_tracker:
        Optional :class:`~.health.ProviderHealthTracker`.
    """

    def __init__(self, *, secret_ref: str | None = None, vault: Any = None,
                 api_key_header: str = "x-cg-demo-api-key",
                 name: str = "coingecko", category: str = "market_data",
                 base_url: str = _DEFAULT_BASE_URL,
                 params: Mapping[str, Any] | None = None,
                 health_tracker: Any = None,
                 timeout: float = 15.0,
                 max_bytes: int = 1024 * 1024,
                 user_agent: str = _DEFAULT_UA) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ProviderError(
                f"coingecko base_url must be an absolute http(s) URL, got {base_url!r}")
        if api_key_header.lower() not in _API_KEY_HEADERS:
            raise ProviderError(
                f"api_key_header must be one of {_API_KEY_HEADERS}")
        self.name = name
        self.category = category
        self.base_url = base_url.rstrip("/")
        self.secret_ref = secret_ref
        self._vault = vault
        self.api_key_header = api_key_header.lower()
        self.params = dict(params or {})
        self.health = health_tracker
        self.timeout = float(timeout)
        self.max_bytes = int(max_bytes)
        self.user_agent = user_agent

    # ------------------------------------------------------------ http ----
    async def _get(self, path: str, params: Mapping[str, Any],
                   *, auth: bool = True) -> tuple[Any, Mapping[str, str]]:
        """GET ``{base_url}{path}`` → (json payload, response headers)."""
        query = dict(self.params)
        query.update({k: v for k, v in params.items() if v is not None})
        url = f"{self.base_url}{path}"
        if query:
            url = f"{url}?{urlencode(query)}"
        headers = {"Accept": "application/json", "User-Agent": self.user_agent}
        api_key = None
        if auth:
            api_key = _resolve_secret(self.secret_ref, self._vault)
            if api_key:
                headers[self.api_key_header] = api_key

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
            key = _resolve_secret(self.secret_ref, self._vault)
            raise ProviderError(sanitize_error_text(
                f"{self.name}: unexpected fetch failure: {exc}",
                secrets=[key] if key else ())) from None
        latency = time.monotonic() - started
        self._note_success(resp.headers, latency)

        try:
            payload = json.loads(resp.body.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError(
                f"{self.name}: response is not valid JSON: {exc}") from None
        self._raise_for_api_error(payload, secret=api_key)
        return payload, resp.headers

    @staticmethod
    def _raise_for_api_error(payload: Any, *,
                             secret: str | None = None) -> None:
        """CoinGecko error shapes: dict with ``error``/``status.error_code``."""
        scrub = lambda s: sanitize_error_text(  # noqa: E731
            s, secrets=[secret] if secret else ())
        if not isinstance(payload, dict):
            return
        status = payload.get("status")
        if isinstance(status, dict) and status.get("error_code") not in (None, 0):
            code = str(status.get("error_code"))
            msg = scrub(str(status.get("error_message") or "")[:200])
            if code in {"10010", "10011"} or "rate" in msg.lower():
                raise ProviderRateLimited(f"coingecko error {code}: {msg}")
            raise ProviderError(f"coingecko error {code}: {msg}")
        err = payload.get("error")
        if isinstance(err, str) and err.strip():
            blob = err.lower()
            err = scrub(err[:200])
            blob = err.lower()
            if "rate" in blob or "quota" in blob:
                raise ProviderRateLimited(f"coingecko error: {err[:200]}")
            if "key" in blob or "auth" in blob or "plan" in blob:
                raise ProviderAuthError(f"coingecko error: {err[:200]}")
            raise ProviderError(f"coingecko error: {err[:200]}")

    # ------------------------------------------------ search protocol -----
    async def search(self, request: SearchRequest) -> list[SearchHit]:
        """Coin/name discovery → canonical coingecko.com coin-page URLs."""
        payload, _ = await self._get("/search", {"query": request.query})
        coins = payload.get("coins") if isinstance(payload, dict) else None
        retrieved_at = utcnow()
        hits: list[SearchHit] = []
        for row in coins or []:
            if not isinstance(row, dict):
                continue
            asset_id = str(row.get("id") or "").strip()
            if not asset_id:
                continue
            symbol = str(row.get("symbol") or "").upper()
            name = str(row.get("name") or asset_id)
            rank = row.get("market_cap_rank")
            snippet = (f"symbol {symbol}" +
                       (f" · market cap rank #{rank}" if rank else ""))
            hits.append(SearchHit(
                provider=self.name,
                title=f"{name} ({symbol})"[:300],
                url=f"{_COIN_PAGE}/{asset_id}",
                snippet=snippet or None,
                retrieved_at=retrieved_at,
                published_at=None,
                source_id=asset_id,
            ))
            if len(hits) >= max(1, request.limit):
                break
        return hits

    # ------------------------------------------------------ market data ---
    async def quotes(self, asset_ids: Iterable[str],
                     vs_currency: str = "usd") -> list[DataPoint]:
        """Batch quotes via ``/coins/markets`` → list[DataPoint]."""
        ids = [str(a).strip().lower() for a in asset_ids if str(a).strip()]
        if not ids:
            return []
        points: list[DataPoint] = []
        ccy = vs_currency.lower()
        for chunk in _chunks(ids, _MAX_IDS_PER_CALL):
            payload, _ = await self._get(
                "/coins/markets",
                {"vs_currency": ccy, "ids": ",".join(chunk),
                 "price_change_percentage": "24h"})
            if not isinstance(payload, list):
                raise ProviderError(f"{self.name}: markets payload is not a list")
            retrieved_at = utcnow()
            for row in payload:
                if not isinstance(row, dict):
                    continue
                points.append(self._row_to_point(row, ccy, retrieved_at))
        return points

    async def quote(self, asset_id: str,
                    vs_currency: str = "usd") -> DataPoint | None:
        """Single-asset quote (convenience over :meth:`quotes`)."""
        points = await self.quotes([asset_id], vs_currency)
        return points[0] if points else None

    async def simple_prices(self, asset_ids: Iterable[str],
                            vs_currencies: Iterable[str] = ("usd",)
                            ) -> dict[str, Any]:
        """Raw ``/simple/price`` payload — cheapest bulk price lookup.

        Returns CoinGecko's native shape ``{id: {<ccy>: price,
        <ccy>_last_updated_at: epoch}}``. Prefer :meth:`quotes` for
        normalized :class:`DataPoint` objects.
        """
        ids = [str(a).strip().lower() for a in asset_ids if str(a).strip()]
        ccys = [str(c).strip().lower() for c in vs_currencies if str(c).strip()]
        if not ids or not ccys:
            return {}
        payload, _ = await self._get(
            "/simple/price",
            {"ids": ",".join(ids[:_MAX_IDS_PER_CALL]),
             "vs_currencies": ",".join(ccys),
             "include_last_updated_at": "true"})
        if not isinstance(payload, dict):
            raise ProviderError(f"{self.name}: simple/price payload is not an object")
        return payload

    async def get_data(self, subject: str, metric: str,
                       parameters: Mapping[str, Any] | None = None
                       ) -> DataPoint:
        """OWIS ``LiveDataProvider`` shape: subject=asset id/symbol,
        metric=``price`` or ``price_<currency>``."""
        params = dict(parameters or {})
        vs_currency = str(params.get("vs_currency")
                          or params.get("currency") or "usd").lower()
        # Accept metric "price"/"last_price" optionally suffixed with a
        # currency: "price_usd", "last_price_eur". A bare currency suffix
        # wins over parameters.
        m = metric.lower()
        for prefix in ("last_price_", "price_"):
            if m.startswith(prefix):
                suffix = m[len(prefix):].strip()
                if suffix:
                    vs_currency = suffix
                break
        if m in {"last_price", "price", ""} or m.startswith(("price_", "last_price_")):
            pass  # recognized metric shape
        else:
            log.debug("coingecko get_data: unrecognized metric %r (treated as price)", metric)
        point = await self.quote(subject, vs_currency)
        if point is None:
            raise ProviderError(
                f"{self.name}: no data for subject {subject!r} metric {metric!r}")
        return point

    # ----------------------------------------------------------- mapping ---
    @staticmethod
    def _row_to_point(row: dict, vs_currency: str,
                      retrieved_at: datetime) -> DataPoint:
        price = row.get("current_price")
        return DataPoint(
            asset_id=str(row.get("id") or "").lower(),
            symbol=str(row.get("symbol") or "").upper(),
            quote_currency=vs_currency.upper(),
            price=str(price) if price is not None else "",
            price_type="reference",       # aggregated index, not venue last-trade
            venue="coingecko",
            observed_at=_parse_iso(row.get("last_updated")),
            retrieved_at=retrieved_at,
            stale=False,                  # MarketDataService.annotate() decides
            methodology="coingecko_aggregated",
            unit=f"{vs_currency.upper()} per 1 {str(row.get('symbol') or '').upper()}",
            raw={k: row.get(k) for k in (
                "market_cap", "total_volume", "ath", "atl",
                "price_change_percentage_24h", "price_change_percentage_7d",
                "market_cap_rank", "last_updated") if k in row},
        )

    # --------------------------------------------------------- telemetry --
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
        return (f"CoinGeckoProvider(name={self.name!r}, "
                f"base_url={self.base_url!r}, secret_ref={self.secret_ref!r})")


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]
