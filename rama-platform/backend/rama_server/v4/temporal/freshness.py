"""FreshnessService — OWIS freshness & cache policy (v4 temporal).

Implements ``docs/v4/packages/openweb_owis/05_RESEARCH_PIPELINE/
FRESHNESS_AND_CACHE_POLICY.md``: freshness is **task-specific** — TTLs are
defined per data class, never one global TTL.

Data classes and default TTLs (seconds; ``None`` = immutable/no expiry):

    market_quote      very short — provider/UX-defined threshold
    breaking_news     short TTL; publisher timestamps preserved
    general_news      moderate TTL with update checks
    gov_data          respects release cadence + revision dates
    scholarly         stable metadata; watch corrections/retractions
    reference_web     cache only if terms allow; record fetch time + hash
    historical_snapshot  immutable capture w/ archive timestamp

Stale handling: stale data may be shown **only** with a clear stale label
and only when the caller's policy permits it (``allow_stale``). Cache keys
are ``provider + normalized query + filters + locale + scope`` — private
(workspace-scoped) results are never shared across workspaces because
``scope`` is part of the key and enforced on lookup.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Iterable, Mapping

# -- data classes -------------------------------------------------------------

DATA_CLASSES = (
    "market_quote",
    "breaking_news",
    "general_news",
    "gov_data",
    "scholarly",
    "reference_web",
    "historical_snapshot",
)

# Default TTLs in seconds. ``None`` means the class does not expire by age
# (immutability / cadence-driven freshness handled separately).
DEFAULT_TTLS: dict[str, float | None] = {
    "market_quote": 60.0,          # ~1 min; providers may tighten
    "breaking_news": 15 * 60.0,    # 15 min
    "general_news": 6 * 3600.0,    # 6 h
    "gov_data": 24 * 3600.0,       # 24 h baseline; release cadence may extend
    "scholarly": None,             # stable metadata; retraction-checked instead
    "reference_web": 7 * 24 * 3600.0,  # 7 d, terms permitting
    "historical_snapshot": None,   # immutable capture
}

# Classes whose freshness is driven by an upstream timestamp (publisher
# time, release date) rather than purely by fetch age.
UPSTREAM_TS_CLASSES = {"breaking_news", "general_news", "gov_data",
                       "market_quote", "scholarly"}


@dataclass(frozen=True)
class FreshnessPolicy:
    """Per-call freshness policy.

    ``allow_stale``: may stale results be returned (always labeled)?
    ``max_stale_factor``: how many TTLs past expiry is still servable
    (e.g. 2.0 = up to 2×TTL old). ``None`` TTL classes ignore both.
    """
    allow_stale: bool = True
    max_stale_factor: float = 2.0


@dataclass
class FreshnessVerdict:
    """Result of a freshness check — safe to serialize to API clients."""
    data_class: str
    fresh: bool
    stale: bool
    age_seconds: float | None
    ttl_seconds: float | None
    stale_label: str | None
    observed_at: float | None      # upstream timestamp (publisher/release)
    retrieved_at: float | None     # when Rama fetched it
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "data_class": self.data_class,
            "fresh": self.fresh,
            "stale": self.stale,
            "age_seconds": self.age_seconds,
            "ttl_seconds": self.ttl_seconds,
            "stale_label": self.stale_label,
            "observed_at": self.observed_at,
            "retrieved_at": self.retrieved_at,
            "detail": dict(self.detail),
        }


class FreshnessService:
    """TTL registry + stale labeling + OWIS cache-key policy."""

    def __init__(self,
                 ttls: Mapping[str, float | None] | None = None,
                 policy: FreshnessPolicy | None = None):
        self._ttls: dict[str, float | None] = dict(DEFAULT_TTLS)
        if ttls:
            for k, v in ttls.items():
                if k not in DATA_CLASSES:
                    raise ValueError(
                        f"unknown data class {k!r}; expected one of "
                        f"{sorted(DATA_CLASSES)}")
                self._ttls[k] = v
        self.policy = policy or FreshnessPolicy()

    # -- TTLs ------------------------------------------------------------------

    def ttl_for(self, data_class: str) -> float | None:
        """TTL seconds for a data class; ``None`` = non-expiring."""
        if data_class not in self._ttls:
            raise ValueError(
                f"unknown data class {data_class!r}; expected one of "
                f"{sorted(DATA_CLASSES)}")
        return self._ttls[data_class]

    def set_ttl(self, data_class: str, ttl: float | None) -> None:
        if data_class not in DATA_CLASSES:
            raise ValueError(f"unknown data class {data_class!r}")
        self._ttls[data_class] = ttl

    # -- staleness -------------------------------------------------------------

    @staticmethod
    def _as_epoch(ts: float | int | str | None) -> float | None:
        if ts is None:
            return None
        if isinstance(ts, (int, float)):
            return float(ts)
        # ISO-8601 string
        from .model import parse_ts
        dt = parse_ts(str(ts))
        if dt is None:
            return None
        return dt.timestamp()

    def check(self, data_class: str, *,
              retrieved_at: float | int | str | None = None,
              observed_at: float | int | str | None = None,
              now: float | int | str | None = None,
              policy: FreshnessPolicy | None = None,
              extra: Mapping[str, Any] | None = None) -> FreshnessVerdict:
        """Evaluate freshness for one datum.

        Age basis: for upstream-timestamped classes prefer ``observed_at``
        (publisher/release time) falling back to ``retrieved_at``; otherwise
        use ``retrieved_at``. ``now`` accepts epoch seconds or ISO string.
        """
        pol = policy or self.policy
        ttl = self.ttl_for(data_class)
        now_ts = self._as_epoch(now) if now is not None else time.time()
        ret_ts = self._as_epoch(retrieved_at)
        obs_ts = self._as_epoch(observed_at)

        basis = obs_ts if (data_class in UPSTREAM_TS_CLASSES
                           and obs_ts is not None) else ret_ts
        age = None if basis is None else max(0.0, (now_ts or 0.0) - basis)

        detail = dict(extra or {})
        if ttl is None:
            # Immutable / cadence-driven class — never stale by age.
            return FreshnessVerdict(
                data_class=data_class, fresh=True, stale=False,
                age_seconds=age, ttl_seconds=None, stale_label=None,
                observed_at=obs_ts, retrieved_at=ret_ts, detail=detail)

        if age is None:
            # Expiring class with no timestamp — cannot prove freshness.
            label = "stale: unknown age"
            return FreshnessVerdict(
                data_class=data_class, fresh=False, stale=True,
                age_seconds=None, ttl_seconds=ttl, stale_label=label,
                observed_at=obs_ts, retrieved_at=ret_ts, detail=detail)

        if age <= ttl:
            return FreshnessVerdict(
                data_class=data_class, fresh=True, stale=False,
                age_seconds=age, ttl_seconds=ttl, stale_label=None,
                observed_at=obs_ts, retrieved_at=ret_ts, detail=detail)

        beyond = age > ttl * pol.max_stale_factor
        detail["beyond_max_stale"] = beyond
        label = self._stale_label(data_class, age, ttl, ret_ts, obs_ts)
        return FreshnessVerdict(
            data_class=data_class, fresh=False, stale=True,
            age_seconds=age, ttl_seconds=ttl, stale_label=label,
            observed_at=obs_ts, retrieved_at=ret_ts, detail=detail)

    @staticmethod
    def _stale_label(data_class: str, age: float, ttl: float,
                     retrieved_at: float | None,
                     observed_at: float | None) -> str:
        basis = "observed" if observed_at is not None else "retrieved"
        return (f"stale: {data_class} data is {age:.0f}s old "
                f"(ttl {ttl:.0f}s, by {basis} time)")

    def label_for(self, verdict_or_class: FreshnessVerdict | str,
                  **kwargs: Any) -> str | None:
        """Convenience: stale label string or None for API payloads."""
        if isinstance(verdict_or_class, FreshnessVerdict):
            return verdict_or_class.stale_label
        return self.check(verdict_or_class, **kwargs).stale_label

    # -- cache keys ------------------------------------------------------------

    @staticmethod
    def _normalize_query(query: str) -> str:
        return " ".join(str(query).casefold().split())

    @staticmethod
    def _normalize_filters(filters: Mapping[str, Any] | Iterable | None
                           ) -> dict[str, Any]:
        if filters is None:
            return {}
        if isinstance(filters, Mapping):
            items = filters.items()
        else:
            items = (kv.split("=", 1) for kv in filters if isinstance(kv, str))
        out: dict[str, Any] = {}
        for k, v in items:
            if isinstance(v, str):
                v = " ".join(v.casefold().split())
            out[str(k)] = v
        return dict(sorted(out.items()))

    def cache_key(self, *, provider: str, query: str,
                  filters: Mapping[str, Any] | Iterable | None = None,
                  locale: str | None = None,
                  scope: str = "public",
                  data_class: str | None = None,
                  policy_id: str | None = None) -> str:
        """OWIS cache key: provider + normalized query + filters + locale +
        policy scope (+ data class / policy id when given).

        ``scope`` MUST be the workspace/tenant id for private data — the key
        never crosses workspaces. Use ``"public"`` for shared web results.
        """
        payload = {
            "provider": str(provider),
            "query": self._normalize_query(query),
            "filters": self._normalize_filters(filters),
            "locale": (locale or "").casefold() or None,
            "scope": str(scope),
            "data_class": data_class,
            "policy": policy_id,
        }
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def cache_key_parts(self, *, provider: str, query: str,
                        filters: Mapping[str, Any] | Iterable | None = None,
                        locale: str | None = None,
                        scope: str = "public",
                        data_class: str | None = None,
                        policy_id: str | None = None) -> dict[str, Any]:
        """Human-readable key material (for logging/debug; hash via
        ``cache_key`` for storage)."""
        return {
            "provider": provider,
            "query": self._normalize_query(query),
            "filters": self._normalize_filters(filters),
            "locale": locale,
            "scope": scope,
            "data_class": data_class,
            "policy": policy_id,
        }
