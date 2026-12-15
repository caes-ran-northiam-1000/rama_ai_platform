"""Capability-aware model provider registry and resilient routing.

This module is the shared orchestration boundary over the existing ModelBackend
adapters. It owns routing and health policy; backends retain their native
protocol encoding.
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from .base import BackendError, ChatMessage, GenParams, ModelBackend
from .contracts import (AdapterRequest, Completed, ProviderError, ProviderEvent,
                        ToolCall, Usage, backend_events, validate_tool_call)
from .capabilities import MODEL_CAPABILITIES
from .contracts import normalize_routing_policy

log = logging.getLogger(__name__)

_RETRYABLE = re.compile(r"\bHTTP (?:408|425|429|5\d\d)\b", re.IGNORECASE)


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    cause = exc.__cause__
    while cause is not None:
        if type(cause).__module__.startswith("httpx") and any(
            token in type(cause).__name__ for token in ("Timeout", "Connect", "Network", "Transport")
        ):
            return True
        cause = cause.__cause__
    return bool(_RETRYABLE.search(str(exc)))


_CANCELLED = object()


async def _next_with_cancellation(iterator, cancellation: threading.Event,
                                  timeout_s: float):
    """Race one async iterator read against cancellation and its deadline."""
    task = asyncio.create_task(iterator.__anext__())
    deadline = time.monotonic() + timeout_s
    try:
        while not task.done():
            if cancellation.is_set():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                return _CANCELLED
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise TimeoutError("provider stream read timed out")
            await asyncio.wait({task}, timeout=min(0.025, remaining))
        if cancellation.is_set():
            await asyncio.gather(task, return_exceptions=True)
            return _CANCELLED
        return task.result()
    except BaseException:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        raise


@dataclass(frozen=True)
class ModelRouteRequest:
    """Constraints and preferences for selecting a model provider."""

    capabilities: frozenset[str] = frozenset({"text"})
    input_tokens: int = 0
    output_tokens: int = 1024
    preferred_local: bool = False
    max_estimated_cost: float | None = None
    max_latency_ms: float | None = None
    min_quality: float = 0.0
    provider_hint: str | None = None
    preferred_provider: str | None = None
    model_hint: str | None = None
    excluded: frozenset[str] = frozenset()
    strategy: str = "balanced"

    def __post_init__(self) -> None:
        normalized = frozenset(str(value).strip().lower().replace("_", "-")
                               for value in self.capabilities)
        unknown = normalized - MODEL_CAPABILITIES
        if unknown:
            raise ValueError(f"unknown model capabilities: {', '.join(sorted(unknown))}")
        if self.input_tokens < 0 or self.output_tokens < 0:
            raise ValueError("token estimates cannot be negative")
        if not 0.0 <= self.min_quality <= 1.0:
            raise ValueError("min_quality must be between 0 and 1")
        object.__setattr__(self, "strategy", normalize_routing_policy(self.strategy))
        object.__setattr__(self, "capabilities", normalized)


@dataclass(frozen=True)
class ModelProvider:
    """A registered backend plus normalized routing metadata."""

    provider_id: str
    backend: ModelBackend
    capabilities: frozenset[str] = frozenset({"text"})
    context_window: int = 8192
    max_output_tokens: int = 4096
    input_cost_per_1k: float | None = None
    output_cost_per_1k: float | None = None
    quality_score: float = 0.5
    expected_latency_ms: float = 1000.0
    is_local: bool = False
    priority: int = 100
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.provider_id.strip():
            raise ValueError("provider_id cannot be empty")
        normalized = frozenset(str(value).strip().lower().replace("_", "-")
                               for value in self.capabilities)
        unknown = normalized - MODEL_CAPABILITIES
        if unknown:
            raise ValueError(f"unknown model capabilities: {', '.join(sorted(unknown))}")
        if self.context_window < 1 or self.max_output_tokens < 1:
            raise ValueError("context and output limits must be positive")
        configured_costs = [value for value in
                            (self.input_cost_per_1k, self.output_cost_per_1k)
                            if value is not None]
        if any(value < 0 for value in configured_costs) or self.expected_latency_ms < 0:
            raise ValueError("cost and latency estimates cannot be negative")
        if not 0.0 <= self.quality_score <= 1.0:
            raise ValueError("quality_score must be between 0 and 1")
        object.__setattr__(self, "capabilities", normalized)

    def estimated_cost(self, request: ModelRouteRequest) -> float | None:
        if self.input_cost_per_1k is None or self.output_cost_per_1k is None:
            return None
        return ((request.input_tokens * self.input_cost_per_1k)
                + (request.output_tokens * self.output_cost_per_1k)) / 1000.0


@dataclass
class _ProviderHealth:
    state: str = "unknown"
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    latency_ema_ms: float | None = None
    last_error: str | None = None
    last_success_at: float | None = None
    last_failure_at: float | None = None
    open_until: float = 0.0
    latency_samples_ms: list[float] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost: float = 0.0
    unpriced_usage_records: int = 0


class ModelProviderRegistry:
    """Thread-safe provider catalog with health and circuit-breaker state."""

    def __init__(self, *, failure_threshold: int = 3,
                 cooldown_s: float = 30.0, latency_alpha: float = 0.2) -> None:
        self._providers: dict[str, ModelProvider] = {}
        self._health: dict[str, _ProviderHealth] = {}
        self._lock = threading.RLock()
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_s = max(0.001, float(cooldown_s))
        self.latency_alpha = min(1.0, max(0.01, float(latency_alpha)))

    def register(self, provider: ModelProvider) -> None:
        with self._lock:
            self._providers[provider.provider_id] = provider
            self._health.setdefault(provider.provider_id, _ProviderHealth())

    def unregister(self, provider_id: str) -> None:
        with self._lock:
            self._providers.pop(provider_id, None)
            self._health.pop(provider_id, None)

    def get(self, provider_id: str) -> ModelProvider | None:
        with self._lock:
            return self._providers.get(provider_id)

    def providers(self) -> tuple[ModelProvider, ...]:
        with self._lock:
            return tuple(self._providers.values())

    def health(self, provider_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._health.get(provider_id)
            if state is None:
                return {"state": "unregistered"}
            now = time.monotonic()
            status = "half_open" if state.state == "open" and now >= state.open_until else state.state
            samples = sorted(state.latency_samples_ms)
            def percentile(fraction: float) -> float | None:
                if not samples:
                    return None
                index = min(len(samples) - 1, max(0, int((len(samples) - 1) * fraction + 0.5)))
                return round(samples[index], 2)
            return {
                "state": status, "successes": state.successes,
                "failures": state.failures,
                "consecutive_failures": state.consecutive_failures,
                "latency_ema_ms": state.latency_ema_ms,
                "latency_p50_ms": percentile(0.50),
                "latency_p95_ms": percentile(0.95),
                "latency_sample_count": len(samples),
                "input_tokens": state.input_tokens,
                "output_tokens": state.output_tokens,
                "estimated_cost": round(state.estimated_cost, 8),
                "unpriced_usage_records": state.unpriced_usage_records,
                "last_error": state.last_error,
                "last_success_at": state.last_success_at,
                "last_failure_at": state.last_failure_at,
                "retry_at_monotonic": state.open_until if status == "open" else None,
            }

    def record_success(self, provider_id: str, latency_ms: float) -> None:
        with self._lock:
            state = self._health.get(provider_id)
            if state is None:
                return
            state.successes += 1
            state.consecutive_failures = 0
            state.state = "healthy"
            state.last_error = None
            state.last_success_at = time.time()
            latency = max(0.0, float(latency_ms))
            state.latency_ema_ms = (latency if state.latency_ema_ms is None else
                                    self.latency_alpha * latency
                                    + (1 - self.latency_alpha) * state.latency_ema_ms)
            state.latency_samples_ms.append(latency)
            if len(state.latency_samples_ms) > 256:
                del state.latency_samples_ms[:-256]

    def record_usage(self, provider_id: str, input_tokens: int,
                     output_tokens: int, estimated_cost: float | None) -> None:
        with self._lock:
            state = self._health.get(provider_id)
            if state is None:
                return
            state.input_tokens += max(0, int(input_tokens))
            state.output_tokens += max(0, int(output_tokens))
            if estimated_cost is None:
                state.unpriced_usage_records += 1
            else:
                state.estimated_cost += max(0.0, float(estimated_cost))

    def record_failure(self, provider_id: str, error: BaseException) -> None:
        with self._lock:
            state = self._health.get(provider_id)
            if state is None:
                return
            state.failures += 1
            state.consecutive_failures += 1
            state.last_failure_at = time.time()
            state.last_error = f"{type(error).__name__}: {error}"[:300]
            if state.consecutive_failures >= self.failure_threshold:
                state.state = "open"
                state.open_until = time.monotonic() + self.cooldown_s
            else:
                state.state = "degraded"

    async def probe(self, provider_id: str) -> dict[str, Any]:
        provider = self.get(provider_id)
        if provider is None:
            return {"ok": False, "state": "unregistered"}
        started = time.perf_counter()
        try:
            health_method = getattr(provider.backend, "health", None)
            if callable(health_method):
                result = await health_method()
            else:
                info = provider.backend.info()
                result = {"ok": bool(info.get("loaded", True)),
                          "note": "Backend does not expose an active health endpoint."}
            latency_ms = (time.perf_counter() - started) * 1000
            if result.get("ok"):
                self.record_success(provider_id, latency_ms)
            else:
                self.record_failure(provider_id, BackendError(str(result.get("error") or "health check failed")))
            return {**result, "latency_ms": round(latency_ms, 2),
                    "health": self.health(provider_id)}
        except Exception as exc:
            self.record_failure(provider_id, exc)
            return {"ok": False, "error": str(exc), "health": self.health(provider_id)}


class ModelRouter:
    """Selects eligible providers and retries only before any output is emitted."""

    def __init__(self, registry: ModelProviderRegistry) -> None:
        self.registry = registry

    def candidates(self, request: ModelRouteRequest) -> list[ModelProvider]:
        now = time.monotonic()
        eligible: list[ModelProvider] = []
        for provider in self.registry.providers():
            health = self.registry.health(provider.provider_id)
            if provider.provider_id in request.excluded:
                continue
            if health["state"] == "open" and (health.get("retry_at_monotonic") or 0) > now:
                continue
            if not request.capabilities.issubset(provider.capabilities):
                continue
            if request.input_tokens + request.output_tokens > provider.context_window:
                continue
            if request.output_tokens > provider.max_output_tokens:
                continue
            if provider.quality_score < request.min_quality:
                continue
            observed_latency = health.get("latency_ema_ms") or provider.expected_latency_ms
            if request.max_latency_ms is not None and observed_latency > request.max_latency_ms:
                continue
            estimated_cost = provider.estimated_cost(request)
            if request.max_estimated_cost is not None and (
                    estimated_cost is None or estimated_cost > request.max_estimated_cost):
                continue
            if request.provider_hint and provider.provider_id != request.provider_hint:
                continue
            if request.model_hint and str(provider.backend.info().get("model") or "") != request.model_hint:
                continue
            eligible.append(provider)
        return sorted(eligible, key=lambda item: self._score(item, request), reverse=True)

    def _score(self, provider: ModelProvider, request: ModelRouteRequest) -> tuple[float, int, str]:
        health = self.registry.health(provider.provider_id)
        observed_latency = health.get("latency_ema_ms")
        latency = (provider.expected_latency_ms if observed_latency is None
                   else observed_latency)
        cost = provider.estimated_cost(request)
        weights = {
            "balanced": (0.40, 0.25, 0.20, 0.15),
            "quality": (0.70, 0.10, 0.10, 0.10),
            "cost": (0.20, 0.60, 0.10, 0.10),
            "latency": (0.20, 0.10, 0.60, 0.10),
            "locality": (0.20, 0.10, 0.10, 0.60),
        }[request.strategy]
        score = (weights[0] * provider.quality_score
                 + weights[1] * (1.0 / (1.0 + cost) if cost is not None else 0.5)
                 + weights[2] / (1.0 + latency / 1000.0)
                 + weights[3] * (1.0 if provider.is_local else 0.0))
        if request.preferred_local and provider.is_local:
            score += 0.15
        if request.preferred_provider == provider.provider_id:
            score += 0.5
        if health["state"] == "degraded":
            score -= 0.25
        return score, -provider.priority, provider.provider_id

    async def stream(self, request: ModelRouteRequest, messages: list[ChatMessage],
                     params: GenParams, cancel: threading.Event, *,
                     timeout_s: float = 120.0, max_attempts: int = 3,
                     retry_base_delay_s: float = 0.1,
                     on_provider_selected: Callable[[str], None] | None = None) -> AsyncIterator[str]:
        """Stream from ranked candidates; never switch providers after first token."""
        attempted: set[str] = set()
        attempts = max(1, int(max_attempts))
        last_error: BaseException | None = None
        for attempt in range(attempts):
            ranked = self.candidates(replace(request, excluded=request.excluded | frozenset(attempted)))
            if not ranked:
                if last_error is not None:
                    raise BackendError(
                        f"No remaining model provider could complete the request: {type(last_error).__name__}: {last_error}"
                    ) from last_error
                raise BackendError("No healthy model provider satisfies the requested capabilities and limits.")
            provider = ranked[0]
            attempted.add(provider.provider_id)
            if on_provider_selected is not None:
                on_provider_selected(provider.provider_id)
            log.info("llm.route.selected provider=%s strategy=%s capabilities=%s estimated_cost=%.8f local=%s attempt=%d",
                     provider.provider_id, request.strategy,
                     ",".join(sorted(request.capabilities)),
                     (f"{provider.estimated_cost(request):.8f}"
                      if provider.estimated_cost(request) is not None else "unpriced"),
                     provider.is_local, attempt + 1)
            started = time.perf_counter()
            emitted = False
            routed_params = replace(
                params,
                context_length=min(params.context_length, provider.context_window),
                max_new_tokens=min(
                    params.max_new_tokens, provider.max_output_tokens,
                    request.output_tokens,
                    max(1, provider.context_window - request.input_tokens),
                ),
            )
            iterator = provider.backend.stream(messages, routed_params, cancel).__aiter__()
            try:
                while not cancel.is_set():
                    remaining = timeout_s - (time.perf_counter() - started)
                    if remaining <= 0:
                        raise TimeoutError(f"provider {provider.provider_id} exceeded {timeout_s:g}s")
                    try:
                        chunk = await _next_with_cancellation(iterator, cancel, remaining)
                        if chunk is _CANCELLED:
                            return
                    except StopAsyncIteration:
                        self.registry.record_success(provider.provider_id,
                                                      (time.perf_counter() - started) * 1000)
                        return
                    if chunk:
                        emitted = True
                        yield chunk
                return
            except Exception as exc:
                last_error = exc
                self.registry.record_failure(provider.provider_id, exc)
                if emitted or cancel.is_set() or attempt + 1 >= attempts:
                    raise BackendError(
                        f"Model provider {provider.provider_id} failed"
                        + (" after streaming began" if emitted else "")
                        + f": {type(exc).__name__}: {exc}") from exc
                if _retryable(exc):
                    await asyncio.sleep(max(0.0, retry_base_delay_s) * (2 ** attempt))
            finally:
                close = getattr(iterator, "aclose", None)
                if callable(close):
                    await close()

    async def stream_events(
        self, route: ModelRouteRequest, adapter_request: AdapterRequest,
        cancel: threading.Event, *, timeout_s: float = 120.0,
        max_attempts: int = 3,
    ) -> AsyncIterator[ProviderEvent]:
        """Route normalized events; fail over only before the first event."""
        attempted: set[str] = set()
        last_error: BaseException | None = None
        for attempt in range(max(1, int(max_attempts))):
            ranked = self.candidates(replace(
                route, excluded=route.excluded | frozenset(attempted)))
            if not ranked:
                if last_error:
                    raise BackendError(
                        f"No provider could complete the event request: {type(last_error).__name__}: {last_error}"
                    ) from last_error
                raise BackendError("No provider satisfies the requested event capabilities.")
            provider = ranked[0]
            attempted.add(provider.provider_id)
            log.info("llm.route.selected provider=%s strategy=%s capabilities=%s estimated_cost=%.8f local=%s attempt=%d mode=events",
                     provider.provider_id, route.strategy,
                     ",".join(sorted(route.capabilities)),
                     (f"{provider.estimated_cost(route):.8f}"
                      if provider.estimated_cost(route) is not None else "unpriced"),
                     provider.is_local, attempt + 1)
            started = time.perf_counter()
            emitted = False
            backend = provider.backend
            native = getattr(backend, "stream_events", None)
            routed_params = replace(
                adapter_request.params,
                context_length=min(adapter_request.params.context_length, provider.context_window),
                max_new_tokens=min(
                    adapter_request.params.max_new_tokens, provider.max_output_tokens,
                    route.output_tokens,
                    max(1, provider.context_window - route.input_tokens),
                ),
            )
            routed_request = replace(adapter_request, params=routed_params)
            iterator = (native(routed_request).__aiter__() if callable(native)
                        else backend_events(
                            backend, list(routed_request.messages),
                            routed_request.params, cancel).__aiter__())
            try:
                while not cancel.is_set():
                    remaining = timeout_s - (time.perf_counter() - started)
                    if remaining <= 0:
                        raise TimeoutError(
                            f"provider {provider.provider_id} exceeded {timeout_s:g}s")
                    try:
                        event = await _next_with_cancellation(
                            iterator, cancel, remaining)
                        if event is _CANCELLED:
                            return
                    except StopAsyncIteration:
                        self.registry.record_success(
                            provider.provider_id, (time.perf_counter() - started) * 1000)
                        return
                    if isinstance(event, ToolCall):
                        validate_tool_call(event, adapter_request.tools)
                    if isinstance(event, Usage):
                        actual_cost = event.estimated_cost
                        if actual_cost is not None:
                            cost_source = event.cost_source or "provider_reported"
                        else:
                            actual_cost = provider.estimated_cost(ModelRouteRequest(
                                input_tokens=event.input_tokens,
                                output_tokens=event.output_tokens,
                            ))
                            cost_source = "configured_rate" if actual_cost is not None else "unpriced"
                        event = replace(
                            event, estimated_cost=actual_cost,
                            cost_source=cost_source)
                        self.registry.record_usage(
                            provider.provider_id, event.input_tokens,
                            event.output_tokens, actual_cost)
                    emitted = True
                    if isinstance(event, Completed):
                        self.registry.record_success(
                            provider.provider_id, (time.perf_counter() - started) * 1000)
                        yield event
                        return
                    if isinstance(event, ProviderError):
                        self.registry.record_failure(
                            provider.provider_id, BackendError(event.message))
                        yield event
                        return
                    yield event
                return
            except Exception as exc:
                last_error = exc
                self.registry.record_failure(provider.provider_id, exc)
                if emitted or cancel.is_set() or attempt + 1 >= max_attempts:
                    raise BackendError(
                        f"Provider {provider.provider_id} event stream failed"
                        + (" after emitting an event" if emitted else "")
                        + f": {type(exc).__name__}: {exc}") from exc
                if _retryable(exc):
                    await asyncio.sleep(0.1 * (2 ** attempt))
            finally:
                close = getattr(iterator, "aclose", None)
                if callable(close):
                    await close()

    async def complete(self, request: ModelRouteRequest, messages: list[ChatMessage],
                       params: GenParams, *, timeout_s: float = 120.0) -> str:
        cancel = threading.Event()
        return "".join([chunk async for chunk in self.stream(
            request, messages, params, cancel, timeout_s=timeout_s)])


__all__ = ["ModelProvider", "ModelProviderRegistry", "ModelRouteRequest", "ModelRouter"]
