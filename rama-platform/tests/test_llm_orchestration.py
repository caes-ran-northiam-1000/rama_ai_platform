from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from collections.abc import AsyncIterator

import pytest

from rama_server.llm.base import (BackendError, ChatMessage, GenParams, ImagePart,
                                  ModelBackend, TextPart)
from rama_server.llm.manager import ModelManager
from rama_server.llm.orchestration import (
    ModelProvider, ModelProviderRegistry, ModelRouteRequest, ModelRouter,
)


class FakeBackend(ModelBackend):
    def __init__(self, name: str, chunks: list[str] | None = None,
                 error: Exception | None = None, latency: float = 0.0):
        self.name = name
        self.chunks = chunks or []
        self.error = error
        self.latency = latency
        self.last_params = None

    def info(self):
        return {"backend": self.name, "model": self.name, "loaded": True}

    async def health(self):
        return {"ok": True}

    async def stream(self, messages, params, cancel) -> AsyncIterator[str]:
        self.last_params = params
        if self.latency:
            await asyncio.sleep(self.latency)
        if self.error:
            raise self.error
        for chunk in self.chunks:
            if cancel.is_set():
                return
            yield chunk


def candidate(name: str, *, capabilities=frozenset({"text"}),
              quality=0.5, latency=100.0, cost=0.0, local=False,
              context=8192, output=4096, error=None, chunks=None, priority=100):
    return ModelProvider(
        provider_id=name, backend=FakeBackend(name, chunks=chunks, error=error, latency=latency / 1000),
        capabilities=capabilities, context_window=context, max_output_tokens=output,
        input_cost_per_1k=cost, output_cost_per_1k=cost,
        quality_score=quality, expected_latency_ms=latency, is_local=local,
        priority=priority,
    )


def test_registry_replaces_and_unregisters_provider():
    registry = ModelProviderRegistry()
    registry.register(candidate("local", local=True))
    assert registry.health("local")["state"] == "unknown"
    replacement = candidate("local", quality=0.9)
    registry.register(replacement)
    assert registry.get("local") is replacement
    registry.record_success("local", 12.0)
    assert registry.health("local")["state"] == "healthy"
    registry.unregister("local")
    assert registry.get("local") is None
    assert registry.health("local")["state"] == "unregistered"


def test_router_filters_capability_context_quality_cost_and_latency():
    registry = ModelProviderRegistry()
    registry.register(candidate("text-only"))
    registry.register(candidate("vision", capabilities=frozenset({"text", "vision"}),
                                context=4096, quality=0.9, latency=20, cost=0.01))
    registry.register(candidate("small-context", context=100))
    router = ModelRouter(registry)
    request = ModelRouteRequest(
        capabilities=frozenset({"text", "vision"}), input_tokens=1000,
        output_tokens=1000, min_quality=0.8, max_estimated_cost=0.03,
        max_latency_ms=100,
    )
    assert [provider.provider_id for provider in router.candidates(request)] == ["vision"]


def test_router_prefers_local_when_requested():
    registry = ModelProviderRegistry()
    registry.register(candidate("cloud", quality=0.8, latency=50))
    registry.register(candidate("local", quality=0.7, latency=100, local=True))
    router = ModelRouter(registry)
    assert router.candidates(ModelRouteRequest(preferred_local=True))[0].provider_id == "local"


def test_circuit_breaker_opens_and_recovers_after_cooldown():
    registry = ModelProviderRegistry(failure_threshold=2, cooldown_s=0.01)
    registry.register(candidate("unstable"))
    registry.record_failure("unstable", RuntimeError("first"))
    registry.record_failure("unstable", RuntimeError("second"))
    assert registry.health("unstable")["state"] == "open"
    assert not ModelRouter(registry).candidates(ModelRouteRequest())
    time.sleep(0.02)
    assert registry.health("unstable")["state"] == "half_open"
    assert ModelRouter(registry).candidates(ModelRouteRequest())


def test_router_fails_over_before_first_token_and_records_health():
    registry = ModelProviderRegistry()
    registry.register(candidate("broken", error=TimeoutError("upstream timeout"), quality=0.9))
    registry.register(candidate("healthy", chunks=["hello", " world"], quality=0.8))
    router = ModelRouter(registry)
    result = asyncio.run(router.complete(
        ModelRouteRequest(), [ChatMessage("user", "hi")], GenParams()))
    assert result == "hello world"
    assert registry.health("broken")["failures"] == 1
    assert registry.health("healthy")["successes"] == 1


def test_router_never_retries_after_emitting_partial_output():
    registry = ModelProviderRegistry()
    registry.register(candidate("partial", chunks=["partial"], quality=0.9))
    registry.register(candidate("backup", chunks=["backup"], quality=0.4))
    backend = registry.get("partial").backend

    async def broken_stream(messages, params, cancel):
        yield "partial"
        raise RuntimeError("connection dropped")
    backend.stream = broken_stream

    router = ModelRouter(registry)
    async def scenario():
        output = []
        with pytest.raises(BackendError, match="after streaming began"):
            async for chunk in router.stream(
                ModelRouteRequest(), [ChatMessage("user", "hi")],
                GenParams(), threading.Event()):
                output.append(chunk)
        assert output == ["partial"]
    asyncio.run(scenario())


def test_router_enforces_total_provider_timeout_and_fails_over():
    registry = ModelProviderRegistry()
    registry.register(candidate("slow", latency=100, quality=1.0))
    registry.register(candidate("fast", chunks=["ok"], latency=0, quality=0.5))
    router = ModelRouter(registry)
    result = asyncio.run(router.complete(
        ModelRouteRequest(), [ChatMessage("user", "hi")], GenParams(), timeout_s=0.02))
    assert result == "ok"


def test_route_request_rejects_unknown_capabilities_and_bad_limits():
    with pytest.raises(ValueError, match="unknown model capabilities"):
        ModelRouteRequest(capabilities=frozenset({"telepathy"}))
    with pytest.raises(ValueError, match="cannot be negative"):
        ModelRouteRequest(input_tokens=-1)


def test_model_manager_registers_default_and_routes_through_shared_orchestrator():
    manager = ModelManager(Path.cwd(), [])
    assert manager.provider_registry.get("default") is not None

    async def scenario():
        try:
            answer = await manager.complete(
                [ChatMessage("user", "hello")], GenParams(),
                route_request=ModelRouteRequest(capabilities=frozenset({"text"})))
            assert "hello" in answer
            status = manager.provider_status()
            assert any(item["provider_id"] == "default" for item in status)
        finally:
            await manager.close()
    asyncio.run(scenario())


def test_model_manager_auto_routes_image_requests_to_vision_capable_provider():
    manager = ModelManager(Path.cwd(), [])
    vision_backend = FakeBackend("vision", chunks=["vision answer"])
    manager._register_provider("vision-profile", vision_backend, "openai", {
        "supports_images": True, "context_window": 8192, "max_output_tokens": 4096,
    })

    async def scenario():
        try:
            answer = await manager.complete(
                [ChatMessage("user", [TextPart("text", "What is shown?"),
                                      ImagePart("image", "image/png", "cG5n")])],
                GenParams())
            assert answer == "vision answer"
            health = manager.provider_registry.health("vision-profile")
            assert health["successes"] == 1
        finally:
            await manager.close()
    asyncio.run(scenario())


def test_router_fails_over_from_auth_failure_without_transient_retry_delay():
    registry = ModelProviderRegistry()
    registry.register(candidate("bad-key", error=BackendError("HTTP 401 unauthorized"), quality=0.9))
    registry.register(candidate("healthy", chunks=["recovered"], quality=0.8))
    result = asyncio.run(ModelRouter(registry).complete(
        ModelRouteRequest(), [ChatMessage("user", "hi")], GenParams()))
    assert result == "recovered"


def test_model_manager_does_not_route_embedding_only_profiles_for_chat():
    class EmbedderOnly:
        name = "sentence_transformers"
        supports_embeddings = True
        is_local = True

        def info(self):
            return {"backend": self.name, "model": "test-embedder", "loaded": True}

        async def embed(self, texts):
            return [[1.0] for _ in texts]

        async def close(self):
            return None

    manager = ModelManager(Path.cwd(), [])
    manager._register_provider("embed-only", EmbedderOnly(), "sentence_transformers", {})
    provider = manager.provider_registry.get("embed-only")
    assert provider is not None
    assert provider.capabilities == frozenset({"embeddings"})
    assert "embed-only" not in {
        item.provider_id for item in manager.model_router.candidates(ModelRouteRequest())
    }
    asyncio.run(manager.close())


def test_model_manager_keeps_fallback_signal_until_chat_scope_finishes():
    manager = ModelManager(Path.cwd(), [])
    broken = FakeBackend("broken", error=TimeoutError("provider timed out"))
    manager._profile_backends["broken-profile"] = broken
    manager._register_provider("broken-profile", broken, "openai", {})
    async def scenario():
        try:
            async with manager.route_profile("broken-profile"):
                answer = await manager.complete(
                    [ChatMessage("user", "fallback check")], GenParams())
                assert "fallback check" in answer
                assert manager.request_used_fallback is True
                assert manager.current_backend is manager._fallback_backend
        finally:
            await manager.close()
    asyncio.run(scenario())


def test_router_applies_provider_context_and_output_limits_to_generation():
    registry = ModelProviderRegistry()
    provider = candidate("bounded", context=4096, output=512, chunks=["ok"])
    registry.register(provider)
    request = ModelRouteRequest(input_tokens=100, output_tokens=256)
    result = asyncio.run(ModelRouter(registry).complete(
        request, [ChatMessage("user", "hi")], GenParams()))
    assert result == "ok"
    assert provider.backend.last_params.context_length == 4096
    assert provider.backend.last_params.max_new_tokens == 256


@pytest.mark.parametrize("event_mode", [False, True])
def test_router_cancels_a_provider_read_that_is_still_pending(event_mode):
    class HangingBackend(FakeBackend):
        def __init__(self):
            super().__init__("hanging")
            self.cancelled = False

        async def stream(self, messages, params, cancel) -> AsyncIterator[str]:
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True
            if False:
                yield ""

    backend = HangingBackend()
    registry = ModelProviderRegistry()
    registry.register(ModelProvider(
        provider_id="hanging", backend=backend,
        capabilities=frozenset({"text"})))
    router = ModelRouter(registry)
    cancel = threading.Event()

    async def scenario():
        if event_mode:
            from rama_server.llm.contracts import AdapterRequest
            request = AdapterRequest(
                messages=[ChatMessage("user", "hello")], params=GenParams(),
                cancellation=cancel)
            async def consume():
                return [event async for event in router.stream_events(
                    ModelRouteRequest(), request, cancel, timeout_s=5)]
        else:
            async def consume():
                return [chunk async for chunk in router.stream(
                    ModelRouteRequest(), [ChatMessage("user", "hello")],
                    GenParams(), cancel, timeout_s=5)]
        task = asyncio.create_task(consume())
        await asyncio.sleep(0.02)
        cancel.set()
        result = await asyncio.wait_for(task, timeout=0.5)
        assert result == []
        assert backend.cancelled

    asyncio.run(scenario())


def test_provider_circuit_recovers_after_cooldown_and_successful_probe():
    backend = FakeBackend("recovering", chunks=["ok"])
    async def health():
        return {"ok": True, "provider": "recovering"}
    backend.health = health
    registry = ModelProviderRegistry(failure_threshold=1, cooldown_s=0.001)
    registry.register(ModelProvider(
        provider_id="recovering", backend=backend,
        capabilities=frozenset({"text"})))
    registry.record_failure("recovering", BackendError("HTTP 503 unavailable"))
    assert registry.health("recovering")["state"] == "open"

    async def scenario():
        await asyncio.sleep(0.01)
        assert registry.health("recovering")["state"] == "half_open"
        assert [p.provider_id for p in ModelRouter(registry).candidates(
            ModelRouteRequest())] == ["recovering"]
        probe = await registry.probe("recovering")
        assert probe["ok"] is True
        assert registry.health("recovering")["state"] == "healthy"
        assert registry.health("recovering")["consecutive_failures"] == 0

    asyncio.run(scenario())


# Expansion-only lifecycle and usage coverage.

def test_event_router_fails_over_on_retryable_provider_error_before_any_event():
    from rama_server.llm.contracts import AdapterRequest, Completed, ProviderError, TextDelta

    registry = ModelProviderRegistry()
    first = candidate("event-first", quality=0.9)
    backup = candidate("event-backup", quality=0.8)
    async def unavailable(request):
        yield ProviderError("overloaded", "provider temporarily unavailable",
                            retryable=True)
    async def recovered(request):
        yield TextDelta("recovered")
        yield Completed()
    first.backend.stream_events = unavailable
    backup.backend.stream_events = recovered
    registry.register(first)
    registry.register(backup)
    router = ModelRouter(registry)

    async def collect():
        request = AdapterRequest(messages=[ChatMessage("user", "hello")],
                                 params=GenParams())
        return [event async for event in router.stream_events(
            ModelRouteRequest(), request, threading.Event())]

    events = asyncio.run(collect())
    assert [event.text for event in events if isinstance(event, TextDelta)] == ["recovered"]
    assert isinstance(events[-1], Completed)
    assert registry.health("event-first")["failures"] == 1
    assert registry.health("event-backup")["successes"] == 1


def test_event_router_never_fails_over_after_response_event():
    from rama_server.llm.contracts import AdapterRequest, ProviderError, TextDelta

    registry = ModelProviderRegistry()
    first = candidate("event-partial", quality=0.9)
    backup = candidate("event-unused", quality=0.8)
    async def partial(request):
        yield TextDelta("partial")
        yield ProviderError("overloaded", "provider temporarily unavailable",
                            retryable=True)
    async def unused(request):
        yield TextDelta("must not run")
    first.backend.stream_events = partial
    backup.backend.stream_events = unused
    registry.register(first)
    registry.register(backup)

    async def collect():
        request = AdapterRequest(messages=[ChatMessage("user", "hello")],
                                 params=GenParams())
        output = []
        with pytest.raises(BackendError, match="after emitting an event"):
            async for event in ModelRouter(registry).stream_events(
                ModelRouteRequest(), request, threading.Event()):
                output.append(event)
        return output

    events = asyncio.run(collect())
    assert len(events) == 1 and isinstance(events[0], TextDelta)
    assert events[0].text == "partial"
    assert registry.health("event-unused")["successes"] == 0


@pytest.mark.parametrize("kwargs", [
    {"input_tokens": True},
    {"output_tokens": 1.5},
    {"min_quality": float("nan")},
    {"min_quality": float("inf")},
    {"max_latency_ms": float("nan")},
    {"max_estimated_cost": -0.01},
])
def test_route_request_rejects_non_finite_or_malformed_constraints(kwargs):
    with pytest.raises(ValueError):
        ModelRouteRequest(**kwargs)


@pytest.mark.parametrize("kwargs", [
    {"context_window": True},
    {"max_output_tokens": 0},
    {"priority": -1},
    {"quality_score": float("nan")},
    {"expected_latency_ms": float("inf")},
    {"input_cost_per_1k": float("nan")},
])
def test_provider_rejects_invalid_routing_metadata(kwargs):
    aliases = {
        "context_window": "context",
        "max_output_tokens": "output",
        "quality_score": "quality",
        "expected_latency_ms": "latency",
        "input_cost_per_1k": "cost",
    }
    normalized = {aliases.get(key, key): value for key, value in kwargs.items()}
    with pytest.raises(ValueError):
        candidate("invalid", **normalized)


def test_router_respects_zero_observed_latency_for_latency_constraint():
    registry = ModelProviderRegistry()
    provider = candidate("zero-latency", latency=500)
    registry.register(provider)
    registry.record_success("zero-latency", 0)
    assert ModelRouter(registry).candidates(
        ModelRouteRequest(max_latency_ms=0))[0] is provider


def test_provider_registry_initializes_and_closes_backend_lifecycle():
    registry = ModelProviderRegistry()
    provider = candidate("lifecycle")
    calls = []

    async def initialize():
        calls.append("initialize")

    async def close():
        calls.append("close")

    provider.backend.initialize = initialize
    provider.backend.close = close
    registry.register(provider)

    async def scenario():
        ready = await registry.initialize("lifecycle")
        assert ready["ok"] is True and ready["lifecycle"] == "ready"
        closed = await registry.close("lifecycle")
        assert closed["ok"] is True and closed["lifecycle"] == "closed"

    asyncio.run(scenario())
    assert calls == ["initialize", "close"]
    assert registry.health("lifecycle")["lifecycle"] == "closed"


def test_provider_registry_lifecycle_failure_is_reported_without_crashing():
    registry = ModelProviderRegistry()
    provider = candidate("broken-init")

    async def initialize():
        raise RuntimeError("initialization failed")

    provider.backend.initialize = initialize
    registry.register(provider)
    result = asyncio.run(registry.initialize("broken-init"))
    assert result["ok"] is False
    assert result["lifecycle"] == "failed"
    assert registry.health("broken-init")["failures"] == 1


def test_closed_provider_is_excluded_from_routing():
    registry = ModelProviderRegistry()
    provider = candidate("closed")
    registry.register(provider)

    async def close():
        return None

    provider.backend.close = close
    asyncio.run(registry.close("closed"))
    assert ModelRouter(registry).candidates(ModelRouteRequest()) == []


def test_provider_registry_accumulates_normalized_usage():
    from rama_server.llm.contracts import Usage

    registry = ModelProviderRegistry()
    registry.register(candidate("accounting"))
    registry.record_usage("accounting", Usage(
        input_tokens=100, output_tokens=25, cache_read_tokens=40,
        cache_write_tokens=10, reasoning_tokens=5, estimated_cost=0.012,
    ))
    usage = registry.health("accounting")["usage"]
    assert usage == {
        "input_tokens": 100, "output_tokens": 25,
        "cache_read_tokens": 40, "cache_write_tokens": 10,
        "reasoning_tokens": 5, "estimated_cost": 0.012, "reports": 1,
    }


def test_stream_events_records_usage_once_from_usage_event_or_completion():
    from rama_server.llm.contracts import AdapterRequest, Completed, Usage

    registry = ModelProviderRegistry()
    provider = candidate("usage-stream")
    async def stream_events(_request):
        yield Usage(input_tokens=12, output_tokens=4, cache_read_tokens=3)
        yield Completed(usage=Usage(input_tokens=12, output_tokens=4, cache_read_tokens=3))
    provider.backend.stream_events = stream_events
    registry.register(provider)
    router = ModelRouter(registry)

    async def collect():
        request = AdapterRequest(messages=[ChatMessage("user", "hi")],
                                 params=GenParams())
        return [event async for event in router.stream_events(
            ModelRouteRequest(), request, threading.Event())]

    asyncio.run(collect())
    usage = registry.health("usage-stream")["usage"]
    assert usage["input_tokens"] == 12
    assert usage["output_tokens"] == 4
    assert usage["cache_read_tokens"] == 3
    assert usage["reports"] == 1


def test_model_manager_shutdown_closes_registered_provider_once():
    manager = ModelManager(Path("."), allowed_hosts=[])
    backend = manager.backend
    calls = []

    async def close():
        calls.append("closed")

    backend.close = close
    asyncio.run(manager.close())
    assert calls == ["closed"]
    assert manager.provider_registry.health("default")["lifecycle"] == "closed"


def test_close_all_propagates_shared_backend_close_failure_to_aliases():
    class SharedBackend(FakeBackend):
        def __init__(self):
            super().__init__("shared")
            self.close_calls = 0

        async def close(self):
            self.close_calls += 1
            raise RuntimeError("close failed")

    backend = SharedBackend()
    registry = ModelProviderRegistry()
    registry.register(ModelProvider("primary", backend))
    registry.register(ModelProvider("alias", backend))

    result = asyncio.run(registry.close_all())

    assert backend.close_calls == 1
    assert result["primary"]["ok"] is False
    assert result["alias"]["ok"] is False
    assert result["alias"]["shared_backend"] is True
    assert registry.health("primary")["lifecycle"] == "failed"
    assert registry.health("alias")["lifecycle"] == "failed"
