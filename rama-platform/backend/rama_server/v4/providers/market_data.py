"""MarketDataService — normalized quotes, freshness labels, history cache.

Implements the *structured live-data* half of the provider ecosystem spec
(``docs/v4/packages/openweb_owis/03_PROVIDER_ECOSYSTEM/PROVIDER_ADAPTER_CONTRACTS.md``
and ``NEWS_AND_MARKET_DATA_SEMANTICS.md``): every quote is a
:class:`DataPoint` carrying asset identity, quote currency, price, price
type, venue, observation/retrieval timestamps and a staleness flag — never
a bare number.

Providers
---------
Any object with ``name`` and either::

    async def quotes(self, ids, vs_currency) -> list[DataPoint]
    async def quote(self, asset_id, vs_currency) -> DataPoint
    async def get_data(self, subject, metric, parameters) -> DataPoint   # OWIS shape

works — :class:`~.coingecko.CoinGeckoProvider` is the reference adapter.
The service does not fetch URLs itself; providers own transport.

Freshness labels
----------------
``live`` → ``fresh`` → ``recent`` → ``stale`` are derived from the age of
``observed_at`` against per-asset-class thresholds
(:data:`FRESHNESS_THRESHOLDS`). A point with no ``observed_at`` is
conservatively ``stale`` (an undated quote cannot be called fresh).
"""
from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, UTC
from typing import Any
from collections.abc import Iterable, Mapping

from .base import ProviderError, utcnow

log = logging.getLogger(__name__)

#: Freshness thresholds in seconds, per asset class. ``label`` boundaries:
#: age <= live → "live"; <= fresh → "fresh"; <= recent → "recent";
#: older (or undated) → "stale".
FRESHNESS_THRESHOLDS: dict[str, dict[str, float]] = {
    "crypto": {"live": 60.0, "fresh": 300.0, "recent": 3600.0},
    "equity": {"live": 15.0, "fresh": 60.0, "recent": 900.0},
    "fx": {"live": 5.0, "fresh": 30.0, "recent": 300.0},
    "commodity": {"live": 300.0, "fresh": 900.0, "recent": 7200.0},
    "default": {"live": 60.0, "fresh": 300.0, "recent": 3600.0},
}

FRESHNESS_LABELS = ("live", "fresh", "recent", "stale")


@dataclass
class DataPoint:
    """One normalized market-data observation.

    Field semantics follow ``market_data_semantics``: ``asset_id`` is the
    provider-stable identifier (ticker alone is ambiguous); ``price`` is a
    string to avoid float-precision lies; ``observed_at`` is when the price
    was true at the venue, ``retrieved_at`` when Rama fetched it — the two
    are never conflated.
    """

    asset_id: str
    symbol: str
    quote_currency: str
    price: str
    retrieved_at: datetime
    price_type: str = "reference"   # last_trade | bid | ask | midpoint | reference | index
    venue: str = ""                 # exchange name or "aggregated"
    observed_at: datetime | None = None
    stale: bool = False
    freshness: str | None = None    # live|fresh|recent|stale (service-filled)
    methodology: str | None = None  # provider aggregation method, if documented
    unit: str | None = None         # e.g. "USD per 1 BTC" — defaults to quote_currency
    raw: dict[str, Any] = field(default_factory=dict)

    def age_seconds(self, *, now: datetime | None = None) -> float | None:
        """Seconds between ``observed_at`` and ``now``; None if undated."""
        if self.observed_at is None:
            return None
        now = now or utcnow()
        observed = self.observed_at
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=UTC)
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        return max(0.0, (now - observed).total_seconds())


# ------------------------------------------------------------- service ----
class MarketDataService:
    """Facade over market-data providers with freshness + history caching.

    Parameters
    ----------
    providers:
        Iterable of provider objects (see module docstring). First provider
        that answers a query wins; failures are logged and the next is
        tried, so multiple venues give natural failover.
    asset_class:
        Default asset class used for freshness thresholds
        (``crypto``, ``equity``, ``fx``, ``commodity``, ``default``).
    thresholds:
        Optional override/extension of :data:`FRESHNESS_THRESHOLDS` —
        ``{class_name: {"live": s, "fresh": s, "recent": s}}``.
    history_size:
        Max retained quote points per ``(provider, asset_id, currency)``.
    """

    def __init__(self, providers: Iterable[Any] = (), *,
                 asset_class: str = "crypto",
                 thresholds: Mapping[str, Mapping[str, float]] | None = None,
                 history_size: int = 200) -> None:
        self.providers = [p for p in providers if p is not None]
        self.asset_class = asset_class if asset_class in FRESHNESS_THRESHOLDS \
            else "default"
        merged = {k: dict(v) for k, v in FRESHNESS_THRESHOLDS.items()}
        for k, v in (thresholds or {}).items():
            merged[str(k)] = {kk: float(vv) for kk, vv in v.items()}
        self.thresholds = merged
        self._history_size = max(1, int(history_size))
        # (provider_name, asset_id, quote_currency) -> deque[DataPoint]
        self._history: dict[tuple[str, str, str], deque[DataPoint]] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------- freshness ----
    def freshness_label(self, age_seconds: float | None,
                        asset_class: str | None = None) -> str:
        """Map an observation age to ``live|fresh|recent|stale``."""
        cls = asset_class or self.asset_class
        th = self.thresholds.get(cls) or self.thresholds["default"]
        if age_seconds is None:
            return "stale"
        age = float(age_seconds)
        if age <= th["live"]:
            return "live"
        if age <= th["fresh"]:
            return "fresh"
        if age <= th["recent"]:
            return "recent"
        return "stale"

    def annotate(self, point: DataPoint,
                 asset_class: str | None = None) -> DataPoint:
        """Fill ``freshness``/``stale`` on a point in place and return it."""
        label = self.freshness_label(point.age_seconds(), asset_class)
        point.freshness = label
        point.stale = point.stale or label == "stale"
        return point

    # ------------------------------------------------------------ quotes ---
    async def quote(self, asset_id: str, *, vs_currency: str = "usd",
                    provider: Any = None,
                    asset_class: str | None = None) -> DataPoint:
        """Latest quote for one asset; tries providers in order."""
        points = await self.quotes([asset_id], vs_currency=vs_currency,
                                   provider=provider,
                                   asset_class=asset_class)
        if not points:
            raise ProviderError(
                f"market_data: no quote returned for asset {asset_id!r}")
        return points[0]

    async def quotes(self, asset_ids: Iterable[str], *,
                     vs_currency: str = "usd",
                     provider: Any = None,
                     asset_class: str | None = None) -> list[DataPoint]:
        """Batch quotes; each result is freshness-annotated and cached."""
        ids = [str(a).strip() for a in asset_ids if str(a).strip()]
        if not ids:
            return []
        cls = asset_class or self.asset_class
        candidates = [provider] if provider is not None else list(self.providers)
        last_exc: BaseException | None = None
        for prov in candidates:
            try:
                points = await self._fetch_points(prov, ids, vs_currency)
            except Exception as exc:  # noqa: BLE001 - try next provider
                log.warning("market_data provider %r failed for %s: %s",
                            getattr(prov, "name", prov), ids[:3], exc)
                last_exc = exc
                continue
            out = [self.annotate(p, cls) for p in points]
            self._record_history(out)
            return out
        if last_exc is not None:
            raise last_exc
        return []

    async def _fetch_points(self, provider: Any, ids: list[str],
                            vs_currency: str) -> list[DataPoint]:
        """Dispatch to whichever quote API the provider exposes."""
        name = getattr(provider, "name", "?")
        if hasattr(provider, "quotes"):
            result = provider.quotes(ids, vs_currency)
            points = await result if _is_awaitable(result) else result
        elif hasattr(provider, "quote"):
            points = []
            for asset_id in ids:
                result = provider.quote(asset_id, vs_currency)
                point = await result if _is_awaitable(result) else result
                if point is not None:
                    points.append(point)
        elif hasattr(provider, "get_data"):
            # OWIS LiveDataProvider shape: subject=asset, metric=price_<ccy>
            points = []
            metric = f"price_{vs_currency.lower()}"
            for asset_id in ids:
                result = provider.get_data(asset_id, metric,
                                           {"vs_currency": vs_currency})
                point = await result if _is_awaitable(result) else result
                if point is not None:
                    points.append(point)
        else:
            raise ProviderError(
                f"provider {name!r} exposes no quotes/quote/get_data method")
        return [p for p in points if isinstance(p, DataPoint)]

    # ------------------------------------------------------------ history --
    def _record_history(self, points: Iterable[DataPoint]) -> None:
        with self._lock:
            for p in points:
                key = (p.venue or "unknown", p.asset_id, p.quote_currency)
                bucket = self._history.setdefault(
                    key, deque(maxlen=self._history_size))
                bucket.append(p)

    def quote_history(self, asset_id: str, *, vs_currency: str = "usd",
                      provider: str | None = None,
                      limit: int | None = None) -> list[DataPoint]:
        """Cached observations for an asset, oldest → newest."""
        with self._lock:
            out: list[DataPoint] = []
            for (venue, aid, ccy), bucket in self._history.items():
                if aid != asset_id or ccy != vs_currency:
                    continue
                if provider is not None and venue != provider:
                    continue
                out.extend(bucket)
            out.sort(key=lambda p: p.retrieved_at)
            return out[-limit:] if limit else out

    def history_keys(self) -> list[tuple[str, str, str]]:
        with self._lock:
            return sorted(self._history)

    def __repr__(self) -> str:
        return (f"MarketDataService(providers={[getattr(p, 'name', p) for p in self.providers]}, "
                f"asset_class={self.asset_class!r})")


def _is_awaitable(value: Any) -> bool:
    return hasattr(value, "__await__")
