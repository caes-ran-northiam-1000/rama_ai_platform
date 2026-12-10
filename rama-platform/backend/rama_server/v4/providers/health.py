"""Provider health telemetry — latency/error rates, quota capture, cost hooks.

:class:`ProviderHealthTracker` is a process-local observability sidecar for
the provider adapters in this package. Adapters accept an optional
``health_tracker`` constructor argument and report each call through
:meth:`ProviderHealthTracker.record_success` /
:meth:`~ProviderHealthTracker.record_failure` (convenience wrappers
:meth:`note_success` / :meth:`note_failure` keep call sites one line).

It deliberately does **not** own the circuit breaker —
:class:`~.registry.ProviderRegistry` already implements health states and
breaker logic. Instead the tracker exposes :meth:`breaker_input`, a snapshot
of the raw signals (consecutive failures, failure rate, latency percentiles,
last error kind) a router/registry *could* feed into breaker decisions, plus
:meth:`snapshot` for admin/observability endpoints.

Quota capture
-------------
:meth:`record_success` / :meth:`note_success` accept the response header
mapping; ``x-ratelimit-*``, ``retry-after`` and ``x-quota-*`` style headers
are retained verbatim (values only — never credentials) so dashboards can
show remaining quota. Secrets must never appear in headers we retain; if a
provider echoes a credential header we still store it under its own name —
callers should pass only provider response headers, which are safe.

Cost estimation hooks
---------------------
Providers with per-call billing can register a callable via
:meth:`add_cost_hook`; it receives a context dict (``provider``,
``latency_s``, ``status``, ``headers``, ``params``) and returns a cost in
abstract units (e.g. USD micros or quota points). Accumulated totals are
exposed through :meth:`estimated_cost`.

Also provides :func:`fetch_url_with_headers` — a drop-in sibling of
:func:`~.base.fetch_url_bytes` that additionally returns response headers.
Keyed adapters use it so quota/rate-limit headers reach the tracker.
"""
from __future__ import annotations

import logging
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Callable, Iterable, Mapping
from urllib.parse import urlparse

from .base import (ProviderError, ProviderErrorKind, ProviderHTTPError,
                   ProviderUnavailable, classify_http, sanitize_error_text,
                   sanitize_url)

log = logging.getLogger(__name__)

_DEFAULT_UA = "rama-v4-provider/0.1 (+https://rama.local)"
_ALLOWED_SCHEMES = {"http", "https"}

#: Response headers retained verbatim as "quota" telemetry. Matching is
#: case-insensitive on the lowercased header name; the value is stored as-is.
_QUOTA_HEADER_NAMES = {
    "x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset",
    "x-ratelimit-used", "x-ratelimit-window",
    "retry-after", "retry-after-ms",
    "x-quota-limit", "x-quota-remaining", "x-quota-reset",
    "x-cg-rate-limit-limit", "x-cg-rate-limit-remaining",
    "x-cg-rate-limit-reset", "x-cg-demo-api-key",
    "x-request-id", "x-trace-id",
}

#: Header-name fragments that mark a header as quota-ish even when not listed.
_QUOTA_HEADER_SUBSTRINGS = ("ratelimit", "rate-limit", "quota", "retry-after")


# ------------------------------------------------------------ http fetch --
@dataclass(frozen=True)
class UrlResponse:
    """Result of :func:`fetch_url_with_headers`."""

    body: bytes
    headers: Mapping[str, str]
    status: int
    url: str


def fetch_url_with_headers(url: str, *, timeout: float = 15.0,
                           max_bytes: int = 2 * 1024 * 1024,
                           headers: Mapping[str, str] | None = None,
                           ) -> UrlResponse:
    """Fetch ``url`` like :func:`~.base.fetch_url_bytes` but also return
    response headers (lowercased names) for quota/telemetry capture.

    Same guarantees: http/https scheme allowlist, timeout, hard byte cap,
    :class:`~.base.ProviderError` taxonomy on failures.
    """
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES or not parsed.hostname:
        raise ProviderHTTPError(0, url, f"scheme '{parsed.scheme or '?'}' not allowed")

    req_headers = {"User-Agent": _DEFAULT_UA, "Accept": "*/*"}
    if headers:
        req_headers.update({str(k): str(v) for k, v in headers.items()})
    request = urllib.request.Request(url, headers=req_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 - scheme allowlisted
            status = int(getattr(resp, "status", 200) or 200)
            if status >= 400:
                _raise_for_status(status, url)
            resp_headers = {str(k).lower(): str(v)
                            for k, v in resp.headers.items()}
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ProviderUnavailable(
                        f"{sanitize_url(url)}: response exceeds "
                        f"{max_bytes} bytes")
                chunks.append(chunk)
            return UrlResponse(body=b"".join(chunks),
                               headers=resp_headers, status=status, url=url)
    except ProviderError:
        raise
    except urllib.error.HTTPError as exc:  # pragma: no cover - urlopen raises >=400
        _raise_for_status(exc.code, url)
    except (OSError, ValueError) as exc:
        raise ProviderUnavailable(
            sanitize_error_text(f"{url}: {exc}")) from None
    raise ProviderUnavailable(
        sanitize_error_text(f"{url}: no response"))  # unreachable


def _raise_for_status(status: int, url: str) -> None:
    exc_cls = classify_http(status)
    if exc_cls is ProviderHTTPError:
        raise ProviderHTTPError(status, url)
    raise exc_cls(f"HTTP {status} for {sanitize_url(url)}")


# --------------------------------------------------------------- tracker ---
@dataclass
class _ProviderStats:
    calls: int = 0
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    error_kinds: dict[str, int] = field(default_factory=dict)
    #: bounded latency samples in seconds
    latencies: deque[float] = field(default_factory=lambda: deque(maxlen=200))
    quota_headers: dict[str, str] = field(default_factory=dict)
    retry_after_s: float | None = None
    last_error: str | None = None
    last_error_kind: str | None = None
    last_latency_s: float | None = None
    last_success_at: float | None = None  # time.time() wall clock
    last_failure_at: float | None = None
    cost_units: float = 0.0


class ProviderHealthTracker:
    """Per-provider success/latency/error/quota/cost telemetry.

    Thread-safe; safe to share across adapters and the registry layer.
    """

    def __init__(self, *, latency_window: int = 200) -> None:
        self._latency_window = max(8, int(latency_window))
        self._stats: dict[str, _ProviderStats] = {}
        self._cost_hooks: dict[str, Callable[[dict[str, Any]], float]] = {}
        self._lock = threading.RLock()

    # ---------------------------------------------------------- recording --
    def record_success(self, name: str, *, latency_s: float | None = None,
                       headers: Mapping[str, str] | None = None,
                       context: Mapping[str, Any] | None = None) -> None:
        """Record a successful provider call.

        ``headers`` should be the *response* headers (see
        :func:`fetch_url_with_headers`); quota/rate-limit headers are
        retained. ``context`` is forwarded to registered cost hooks.
        """
        with self._lock:
            st = self._stats.setdefault(name, _ProviderStats())
            st.calls += 1
            st.successes += 1
            st.consecutive_failures = 0
            st.last_success_at = time.time()
            if latency_s is not None:
                st.latencies.append(max(0.0, float(latency_s)))
                st.last_latency_s = float(latency_s)
            if headers:
                self._capture_quota_locked(st, headers)
            st.cost_units += self._run_cost_hook_locked(
                name, st, latency_s=latency_s, headers=headers,
                context=context, ok=True)

    def record_failure(self, name: str, exc: BaseException, *,
                       latency_s: float | None = None,
                       headers: Mapping[str, str] | None = None,
                       context: Mapping[str, Any] | None = None) -> None:
        """Record a failed provider call; classifies the error kind."""
        kind = self._kind_of(exc)
        with self._lock:
            st = self._stats.setdefault(name, _ProviderStats())
            st.calls += 1
            st.failures += 1
            st.consecutive_failures += 1
            st.last_failure_at = time.time()
            st.last_error = sanitize_error_text(
                f"{type(exc).__name__}: {exc}")[:300]
            st.last_error_kind = kind
            st.error_kinds[kind] = st.error_kinds.get(kind, 0) + 1
            if latency_s is not None:
                st.latencies.append(max(0.0, float(latency_s)))
                st.last_latency_s = float(latency_s)
            if headers:
                self._capture_quota_locked(st, headers)
            st.cost_units += self._run_cost_hook_locked(
                name, st, latency_s=latency_s, headers=headers,
                context=context, ok=False)

    # -------------------------------------------------- adapter convenience
    def note_success(self, name: str, *, latency_s: float | None = None,
                     headers: Mapping[str, str] | None = None,
                     context: Mapping[str, Any] | None = None) -> None:
        """Alias of :meth:`record_success` — short name for adapter call sites."""
        self.record_success(name, latency_s=latency_s, headers=headers,
                            context=context)

    def note_failure(self, name: str, exc: BaseException, *,
                     latency_s: float | None = None,
                     headers: Mapping[str, str] | None = None,
                     context: Mapping[str, Any] | None = None) -> None:
        """Alias of :meth:`record_failure` — short name for adapter call sites."""
        self.record_failure(name, exc, latency_s=latency_s, headers=headers,
                            context=context)

    # ------------------------------------------------------------- quota --
    @staticmethod
    def _capture_quota_locked(st: _ProviderStats,
                              headers: Mapping[str, str]) -> None:
        for raw_key, value in headers.items():
            key = str(raw_key).lower()
            keep = (key in _QUOTA_HEADER_NAMES
                    or any(s in key for s in _QUOTA_HEADER_SUBSTRINGS))
            if keep:
                st.quota_headers[key] = str(value)
        retry = headers.get("retry-after") or headers.get("retry-after-ms")
        if retry is not None:
            try:
                st.retry_after_s = float(str(retry).strip())
            except ValueError:
                st.retry_after_s = None

    # -------------------------------------------------------------- cost --
    def add_cost_hook(self, name: str,
                      hook: Callable[[dict[str, Any]], float]) -> None:
        """Register a per-call cost estimator for ``name``.

        ``hook(context) -> float`` where ``context`` contains ``provider``,
        ``latency_s``, ``ok``, ``headers`` and any adapter-supplied ``params``.
        Return value is accumulated into ``cost_units`` (abstract units —
        USD micros, quota points, whatever the deployment bills in).
        """
        with self._lock:
            self._cost_hooks[name] = hook

    def remove_cost_hook(self, name: str) -> None:
        with self._lock:
            self._cost_hooks.pop(name, None)

    def _run_cost_hook_locked(self, name: str, st: _ProviderStats, *,
                              latency_s: float | None,
                              headers: Mapping[str, str] | None,
                              context: Mapping[str, Any] | None,
                              ok: bool) -> float:
        hook = self._cost_hooks.get(name)
        if hook is None:
            return 0.0
        try:
            ctx = {"provider": name, "latency_s": latency_s, "ok": ok,
                   "headers": dict(headers or {})}
            if context:
                ctx.update(context)
            value = float(hook(ctx))
            return value if value == value else 0.0  # NaN guard
        except Exception as exc:  # noqa: BLE001 - cost hooks must never break calls
            log.warning("cost hook for %r failed: %s", name, exc)
            return 0.0

    # ------------------------------------------------------------ reports --
    @staticmethod
    def _kind_of(exc: BaseException) -> str:
        if isinstance(exc, ProviderError):
            return str(exc.kind or ProviderErrorKind.PROVIDER_UNAVAILABLE)
        return "unknown"

    @staticmethod
    def _latency_summary(latencies: Iterable[float]) -> dict[str, float]:
        samples = sorted(latencies)
        if not samples:
            return {"count": 0}
        n = len(samples)

        def _pct(p: float) -> float:
            idx = min(n - 1, max(0, int(round(p * (n - 1)))))
            return samples[idx]

        return {
            "count": n,
            "avg_s": sum(samples) / n,
            "p50_s": _pct(0.50),
            "p95_s": _pct(0.95),
            "max_s": samples[-1],
        }

    def stats(self, name: str) -> dict[str, Any]:
        """Full telemetry snapshot for one provider (empty dict if unseen)."""
        with self._lock:
            st = self._stats.get(name)
            if st is None:
                return {}
            calls = st.calls or 1
            return {
                "name": name,
                "calls": st.calls,
                "successes": st.successes,
                "failures": st.failures,
                "success_rate": st.successes / calls,
                "failure_rate": st.failures / calls,
                "consecutive_failures": st.consecutive_failures,
                "error_kinds": dict(st.error_kinds),
                "latency": self._latency_summary(st.latencies),
                "last_latency_s": st.last_latency_s,
                "last_error": st.last_error,
                "last_error_kind": st.last_error_kind,
                "last_success_at": st.last_success_at,
                "last_failure_at": st.last_failure_at,
                "quota_headers": dict(st.quota_headers),
                "retry_after_s": st.retry_after_s,
                "estimated_cost_units": st.cost_units,
            }

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """``{provider_name: stats}`` for every provider seen so far."""
        with self._lock:
            names = list(self._stats)
        return {n: self.stats(n) for n in sorted(names)}

    def breaker_input(self, name: str) -> dict[str, Any]:
        """Raw signals a circuit breaker / registry health layer can consume.

        The registry owns the actual breaker; this is the data feed —
        consecutive failures, rolling failure rate, latency p95 and the
        last classified error kind. Suggested use::

            signal = tracker.breaker_input(name)
            if signal["consecutive_failures"] >= threshold: ...
        """
        snap = self.stats(name)
        if not snap:
            return {"name": name, "calls": 0, "consecutive_failures": 0,
                    "failure_rate": 0.0, "error_rate": 0.0,
                    "p95_latency_s": None, "last_error_kind": None}
        return {
            "name": name,
            "calls": snap["calls"],
            "successes": snap["successes"],
            "failures": snap["failures"],
            "consecutive_failures": snap["consecutive_failures"],
            "failure_rate": snap["failure_rate"],
            "error_rate": snap["failure_rate"],
            "p95_latency_s": snap["latency"].get("p95_s"),
            "avg_latency_s": snap["latency"].get("avg_s"),
            "last_error_kind": snap["last_error_kind"],
            "last_error": snap["last_error"],
            "quota_headers": snap["quota_headers"],
            "retry_after_s": snap["retry_after_s"],
        }

    def estimated_cost(self, name: str) -> float:
        """Accumulated cost units for ``name`` (0.0 when no hook/unknown)."""
        with self._lock:
            st = self._stats.get(name)
            return st.cost_units if st is not None else 0.0

    def reset(self, name: str | None = None) -> None:
        """Clear stats for one provider (or all when ``name`` is None)."""
        with self._lock:
            if name is None:
                self._stats.clear()
            else:
                self._stats.pop(name, None)

    def __repr__(self) -> str:
        return f"ProviderHealthTracker(providers={len(self._stats)})"
