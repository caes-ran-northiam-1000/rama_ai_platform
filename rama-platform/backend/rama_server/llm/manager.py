"""Owns the active generation backend and a bounded generation queue."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path
from typing import Any
from collections.abc import AsyncIterator

from .backends import BackendError, DaemonBackend, EchoBackend, build_backend
from .base import (AudioPart, ChatMessage, DocumentPart, GenParams, ImagePart,
                  ModelBackend, TextPart, VideoPart)
from .capabilities import MODEL_CAPABILITIES, model_adapter_supports
from .orchestration import ModelProvider, ModelProviderRegistry, ModelRouteRequest, ModelRouter
from .contracts import AdapterRequest, ProviderEvent, StructuredOutputSpec, ToolDefinition

log = logging.getLogger("rama.models")
_RETRYABLE_HTTP_STATUS = re.compile(r"\bHTTP (?:408|425|429|5\d\d)\b")


def _retryable_profile_failure(exc: Exception) -> bool:
    """Retry only transport loss, timeouts, throttling, and upstream 5xx."""
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    cause = exc.__cause__
    while cause is not None:
        if type(cause).__module__.startswith("httpx") and any(
                name in type(cause).__name__
                for name in ("Timeout", "Connect", "Network", "Transport")):
            return True
        cause = cause.__cause__
    return bool(_RETRYABLE_HTTP_STATUS.search(str(exc)))


class ModelManager:
    def __init__(self, project_root: Path, allowed_hosts: list[str], concurrency: int = 2):
        self.project_root = project_root
        self.allowed_hosts = allowed_hosts
        self.backend: ModelBackend = EchoBackend()
        # The app-configured Rama model is the stable chat fallback. Admin
        # model-page actions may load another backend without replacing it.
        self._fallback_backend: ModelBackend = self.backend
        self.embedder: ModelBackend | None = None
        self.profile: dict[str, Any] = {"backend": "echo", "config": {}}
        self._fallback_profile: dict[str, Any] = self.profile
        self._active_signature = hashlib.sha256(json.dumps(
            ["echo", {}], sort_keys=True, default=str).encode()).hexdigest()
        self.last_error: str | None = None
        self.loaded_at: float = time.time()
        self._swap_lock = asyncio.Lock()
        self._sem = asyncio.Semaphore(max(1, concurrency))
        self._concurrency = max(1, concurrency)
        self._waiting = 0
        self._active = 0
        self._daemon_readiness = "unknown"
        self._daemon_readiness_by_backend: dict[int, str] = {}
        self._profile_backends: dict[str, ModelBackend] = {}
        self._profile_signatures: dict[str, str] = {}
        self._profile_meta: dict[str, dict[str, Any]] = {}
        self._profile_errors: dict[str, str] = {}
        self._profile_lock = asyncio.Lock()
        self._request_profile: ContextVar[str | None] = ContextVar(
            f"rama_model_profile_{id(self)}", default=None)
        self._request_used_fallback: ContextVar[bool] = ContextVar(
            f"rama_model_fallback_{id(self)}", default=False)
        self._request_selected_provider: ContextVar[str | None] = ContextVar(
            f"rama_model_selected_provider_{id(self)}", default=None)
        self.provider_registry = ModelProviderRegistry()
        self.model_router = ModelRouter(self.provider_registry)
        self._register_provider("default", self.backend, "echo", {})

    def _register_provider(self, provider_id: str, backend: ModelBackend,
                           kind: str, config: dict[str, Any]) -> None:
        """Publish a warmed backend to the shared capability-aware router."""
        profile = {"backend": kind, "config": config}
        stream_method = getattr(type(backend), "stream", None)
        capabilities = ({"text"} if callable(getattr(backend, "stream", None))
                        and stream_method is not ModelBackend.stream else set())
        for capability in MODEL_CAPABILITIES - {"text", "embeddings"}:
            if capability in {"tool-use", "structured-output"}:
                native_events = getattr(type(backend), "stream_events", None)
                if not callable(native_events):
                    continue
            if model_adapter_supports(profile, capability):
                capabilities.add(capability)
        if getattr(backend, "supports_embeddings", False):
            capabilities.add("embeddings")
        info_method = getattr(backend, "info", None)
        info = info_method() if callable(info_method) else {
            "backend": kind, "model": getattr(backend, "model", None), "loaded": True,
        }

        def number(key: str, default: float, low: float, high: float) -> float:
            try:
                return min(high, max(low, float(config.get(key, default))))
            except (TypeError, ValueError):
                return default

        def integer(keys: tuple[str, ...], default: int) -> int:
            for key in keys:
                try:
                    value = int(config.get(key))
                    if value > 0:
                        return value
                except (TypeError, ValueError):
                    continue
            return default

        is_local = (
            str(config.get("locality") or "").lower() == "local"
            or (config.get("locality") is None
                and (config.get("is_local") if isinstance(config.get("is_local"), bool)
                     else bool(getattr(backend, "is_local", False)))
                is True)
        )

        def optional_rate(key: str) -> float | None:
            raw = config.get(key)
            if raw is None or str(raw).strip() == "":
                return 0.0 if is_local else None
            try:
                return min(1_000_000.0, max(0.0, float(raw)))
            except (TypeError, ValueError):
                return None

        self.provider_registry.unregister(provider_id)
        self.provider_registry.register(ModelProvider(
            provider_id=provider_id, backend=backend,
            capabilities=frozenset(capabilities),
            context_window=integer(("context_window", "context_length"), 8192),
            max_output_tokens=integer(("max_output_tokens", "max_new_tokens"), 4096),
            input_cost_per_1k=optional_rate("input_cost_per_1k"),
            output_cost_per_1k=optional_rate("output_cost_per_1k"),
            quality_score=number("quality_score", 0.5, 0.0, 1.0),
            expected_latency_ms=number("expected_latency_ms", 1000.0, 0.0, 3_600_000.0),
            is_local=is_local,
            priority=integer(("priority",), 100),
            metadata={
                "backend": kind,
                "model": info.get("model"),
                "pricing_source": str(config.get("pricing_source") or "").strip() or None,
                "pricing_effective_date": str(config.get("pricing_effective_date") or "").strip() or None,
                "pricing_currency": "USD",
                "pricing_basis": "local_compute_excluded" if is_local else "configured_per_1k_tokens",
            },
        ))

    @staticmethod
    def _infer_route_request(messages: list[ChatMessage], params: GenParams,
                             preferred_provider: str) -> ModelRouteRequest:
        """Infer hard modality requirements and a conservative token budget."""
        capabilities = {"text"}
        input_tokens = 0
        for message in messages:
            if isinstance(message.content, str):
                input_tokens += (len(message.content.split()) * 4 + 2) // 3
                continue
            text_parts: list[str] = []
            for part in message.content:
                if isinstance(part, TextPart):
                    text_parts.append(part.text)
                elif isinstance(part, DocumentPart):
                    capabilities.add("document-in")
                    text_parts.append(part.text)
                elif isinstance(part, ImagePart):
                    capabilities.add("vision")
                    input_tokens += max(1, int(part.token_estimate or 768))
                elif isinstance(part, AudioPart):
                    if part.transcript:
                        text_parts.append(part.transcript)
                    else:
                        capabilities.add("audio-in")
                elif isinstance(part, VideoPart):
                    if part.transcript:
                        text_parts.append(part.transcript)
                    else:
                        capabilities.add("video")
                    if part.frames:
                        capabilities.add("vision")
            joined = " ".join(text_parts)
            input_tokens += (len(joined.split()) * 4 + 2) // 3
        output_tokens = min(max(1, params.max_new_tokens),
                            max(1, min(4096, max(2, params.context_length) // 2)))
        return ModelRouteRequest(
            capabilities=frozenset(capabilities),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            preferred_provider=preferred_provider,
        )

    @property
    def current_backend(self) -> ModelBackend:
        """Backend selected for this request, or its active profile/default."""
        selected_id = self._request_selected_provider.get()
        if selected_id:
            selected = self.provider_registry.get(selected_id)
            if selected is not None:
                return selected.backend
        profile_id = self._request_profile.get()
        if profile_id and self._request_used_fallback.get():
            return self._fallback_backend
        return self._profile_backends.get(profile_id, self._fallback_backend) if profile_id else self._fallback_backend

    @property
    def backend(self) -> ModelBackend:
        """Most recently loaded backend, retained for admin diagnostics/tests."""
        return self._backend

    @backend.setter
    def backend(self, value: ModelBackend) -> None:
        # Direct backend injection is used by embedders and tests. Treat it as
        # a fallback update only while the slot still points at that fallback.
        old = getattr(self, "_backend", None)
        self._backend = value
        fallback_updated = old is None or getattr(self, "_fallback_backend", None) is old
        if fallback_updated:
            self._fallback_backend = value
            registry = getattr(self, "provider_registry", None)
            if registry is not None:
                profile = getattr(self, "profile", {})
                kind = str(getattr(value, "name", None) or profile.get("backend") or "echo")
                config = dict(profile.get("config") or {})
                self._register_provider("default", value, kind, config)

    async def warm_profile(self, profile_id: str, kind: str,
                           config: dict[str, Any]) -> dict[str, Any]:
        """Keep a saved model backend ready without changing Rama's default."""
        try:
            result = await self._warm_profile(profile_id, kind, config)
        except BackendError as exc:
            self._profile_errors[profile_id] = str(exc)
            raise
        except Exception as exc:  # noqa: BLE001 - profile health remains observable
            self._profile_errors[profile_id] = f"{type(exc).__name__}: {exc}"
            raise BackendError(f"Could not warm {kind} model: {type(exc).__name__}: {exc}") from exc
        self._profile_errors.pop(profile_id, None)
        return result

    async def _warm_profile(self, profile_id: str, kind: str,
                            config: dict[str, Any]) -> dict[str, Any]:
        safe_config = dict(config)
        signature = hashlib.sha256(json.dumps(
            [kind, safe_config], sort_keys=True, default=str).encode()).hexdigest()
        async with self._profile_lock:
            if self._profile_signatures.get(profile_id) == signature:
                return self._profile_backends[profile_id].info()
            if signature == self._active_signature:
                new = self.backend
            else:
                try:
                    new = await asyncio.to_thread(
                        build_backend, kind, safe_config, self.allowed_hosts, self.project_root)
                except BackendError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise BackendError(f"Could not warm {kind} model: {type(exc).__name__}: {exc}") from exc
            if getattr(new, "name", "") == "daemon":
                try:
                    health = await new.health()
                except Exception as exc:  # noqa: BLE001
                    health = {"ok": False, "error": str(exc)}
                if not health.get("ok"):
                    await new.close()
                    raise BackendError(
                        f"model daemon is not ready ({health.get('daemon') or health.get('error') or 'unreachable'})")
                self._daemon_readiness_by_backend[id(new)] = "ready"
            warm = getattr(new, "warm", None) if signature != self._active_signature else None
            if callable(warm):
                try:
                    await warm()
                except Exception:
                    await new.close()
                    raise
            previous = self._profile_backends.get(profile_id)
            self._profile_backends[profile_id] = new
            self._register_provider(profile_id, new, kind, safe_config)
            self._profile_signatures[profile_id] = signature
            self._profile_meta[profile_id] = {
                "backend": kind,
                "config": {k: v for k, v in safe_config.items() if k != "api_key"},
                "loaded_at": time.time(),
            }
            if previous is not None and previous is not new and previous is not self.backend:
                try:
                    await previous.close()
                except Exception:  # noqa: BLE001
                    log.exception("closing replaced model profile backend failed")
            log.info("saved model profile warmed: %s (%s)", profile_id, kind)
            return new.info()

    def profile_loaded(self, profile_id: str) -> bool:
        return profile_id in self._profile_backends

    def profile_health(self, profile_id: str) -> str:
        """Cached readiness for UI status; never probes a provider on read."""
        if profile_id in self._profile_errors:
            return "degraded"
        return "ready" if profile_id in self._profile_backends else "not-loaded"

    def profile_locality(self, profile_id: str) -> str:
        """Report locality only when the warmed backend declares it."""
        backend = self._profile_backends.get(profile_id)
        if backend is None:
            return "unknown"
        locality = getattr(backend, "is_local", None)
        if isinstance(locality, bool):
            return "local" if locality else "remote"
        return "unknown"

    async def remove_profile(self, profile_id: str) -> None:
        async with self._profile_lock:
            backend = self._profile_backends.pop(profile_id, None)
            self._profile_signatures.pop(profile_id, None)
            self._profile_meta.pop(profile_id, None)
            self._profile_errors.pop(profile_id, None)
            self.provider_registry.unregister(profile_id)
        if (backend is not None and backend is not self.backend
                and backend is not self._fallback_backend):
            try:
                await backend.close()
            except Exception:  # noqa: BLE001
                log.exception("closing deleted model profile backend failed")

    @asynccontextmanager
    async def route_profile(self, profile_id: str | None):
        """Scope model selection and fallback telemetry to one chat request."""
        if profile_id is not None and profile_id not in self._profile_backends:
            raise BackendError("Selected model is not warm yet. Retry after it finishes loading.")
        profile_token = self._request_profile.set(profile_id)
        fallback_token = self._request_used_fallback.set(False)
        selected_token = self._request_selected_provider.set(None)
        try:
            yield
        finally:
            self._request_selected_provider.reset(selected_token)
            self._request_used_fallback.reset(fallback_token)
            self._request_profile.reset(profile_token)

    @property
    def request_used_fallback(self) -> bool:
        """Whether this routed request recovered through Rama's default model."""
        return self._request_used_fallback.get()

    async def close(self) -> None:
        registered = self.provider_registry.providers()
        registered_backend_ids = {id(provider.backend) for provider in registered}
        try:
            await self.provider_registry.close_all()
        except Exception:  # noqa: BLE001
            log.exception("closing provider registry failed")
        backends = [
            self.backend, self._fallback_backend, self.embedder,
            *self._profile_backends.values(),
        ]
        self._profile_backends.clear()
        self._profile_signatures.clear()
        self._profile_meta.clear()
        closed: set[int] = set(registered_backend_ids)
        self.embedder = None
        for backend in backends:
            if backend is None or id(backend) in closed:
                continue
            closed.add(id(backend))
            try:
                await backend.close()
            except Exception:  # noqa: BLE001
                log.exception("closing model backend failed")

    # ---- lifecycle ----------------------------------------------------------
    async def activate(self, backend: str, config: dict[str, Any]) -> dict[str, Any]:
        async with self._swap_lock:
            try:
                new = await asyncio.to_thread(build_backend, backend, config, self.allowed_hosts, self.project_root)
            except BackendError as exc:
                self.last_error = str(exc)
                raise
            except Exception as exc:  # model load failures (OOM, bad file)
                self.last_error = f"{type(exc).__name__}: {exc}"
                raise BackendError(self.last_error) from exc
            # Truthful readiness: a daemon backend is only "ready" when the
            # socket actually answers status=ready. Socket-file existence or
            # a live process is NOT sufficient — probe the real health path.
            if getattr(new, "name", "") == "daemon":
                try:
                    h = await new.health()
                except Exception as exc:
                    h = {"ok": False, "error": str(exc)}
                if not h.get("ok"):
                    try:
                        await new.close()
                    except Exception:
                        pass
                    raise BackendError(
                        f"model daemon not ready ({h.get('daemon') or h.get('error') or 'unreachable'})")
            if getattr(new, "name", "") == "daemon":
                self._daemon_readiness_by_backend[id(new)] = "ready"
            self._daemon_readiness = self._daemon_readiness_by_backend.get(id(new), "unknown")
            old = self.backend
            self._backend = new
            self._active_signature = hashlib.sha256(json.dumps(
                [backend, config], sort_keys=True, default=str).encode()).hexdigest()
            self.profile = {"backend": backend, "config": {k: v for k, v in config.items() if k != "api_key"}}
            self.last_error = None
            self.loaded_at = time.time()
            if old is not new and old is not self._fallback_backend and old not in self._profile_backends.values():
                try:
                    await old.close()
                except Exception:
                    log.exception("closing previous backend failed")
            return {**self.status(), **new.info(), "profile": self.profile,
                    "last_error": self.last_error,
                    "queue": {"active": self._active, "waiting": self._waiting,
                              "concurrency": self._concurrency}}

    async def activate_from_config(self, model_cfg: dict[str, Any]) -> None:
        kind = str(model_cfg.get("backend") or "echo")
        if kind == "daemon":
            try:
                probe = DaemonBackend(model_cfg.get("socket"), self.project_root)
                if (await probe.health()).get("ok"):
                    model_cfg = {**model_cfg, "backend": "daemon"}
                    log.info("shared runtime daemon is serving — using daemon backend")
            except Exception:
                pass
        try:
            previous_fallback = self._fallback_backend
            await self.activate(kind, model_cfg)
            # Explicit config loading (startup or Restore Rama default) is the
            # only operation that changes the stable fallback backend.
            self._fallback_backend = self.backend
            self._fallback_profile = self.profile
            self._register_provider("default", self._fallback_backend, kind, model_cfg)
            lifecycle = await self.provider_registry.initialize("default")
            if not lifecycle.get("ok"):
                raise BackendError(
                    f"default provider initialization failed: {lifecycle.get('error') or 'unknown error'}")
            if self._fallback_backend.supports_embeddings and model_cfg.get("embedding_model"):
                self.embedder = self._fallback_backend
            elif self.embedder is not None and self.embedder is not self._fallback_backend:
                self.embedder = None
            if (previous_fallback is not self._fallback_backend
                    and previous_fallback is not self.backend
                    and previous_fallback not in self._profile_backends.values()):
                try:
                    await previous_fallback.close()
                except Exception:  # noqa: BLE001
                    log.exception("closing previous Rama fallback failed")
            log.info("model backend %s ready", kind)
        except BackendError as exc:
            self.last_error = str(exc)
            log.error("required model backend '%s' unavailable: %s", kind, exc)
            raise

    @property
    def is_local(self) -> bool:
        """Locality of the ACTIVE backend's transport — follows backend
        swaps, not the provider name the manager is registered under."""
        return bool(getattr(self.current_backend, "is_local", False))

    def status(self) -> dict[str, Any]:
        profile_id = self._request_profile.get()
        selected_id = self._request_selected_provider.get()
        if selected_id:
            profile_id = selected_id if selected_id in self._profile_meta else None
        elif self._request_used_fallback.get():
            profile_id = None
        backend = self.current_backend
        info = backend.info()
        embedder_info = self.embedder.info() if self.embedder else {}
        if getattr(backend, "name", "") == "daemon":
            # readiness verified at activate() time; status is sync so we
            # report the last verified state honestly rather than re-probe.
            info["readiness"] = self._daemon_readiness_by_backend.get(id(backend), "unknown")
        active_profile = self._profile_meta.get(profile_id) if profile_id else self._fallback_profile
        return {**info, "profile": active_profile, "last_error": self.last_error,
                "providers": self.provider_status(),
                "embedding_model": embedder_info.get("model"),
                "embedding_backend": embedder_info.get("backend"),
                "embedding_dimensions": embedder_info.get("dimensions"),
                "embedding_max_seq_length": embedder_info.get("max_seq_length"),
                "loaded_at": self.loaded_at, "queue": {"active": self._active, "waiting": self._waiting,
                                                        "concurrency": self._concurrency},
                "embeddings": bool(self.embedder)}

    def provider_status(self) -> list[dict[str, Any]]:
        """Return safe routing metadata and health for every registered model."""
        result = []
        for provider in self.provider_registry.providers():
            result.append({
                "provider_id": provider.provider_id,
                "backend": provider.backend.name,
                "model": (provider.backend.info().get("model") if callable(getattr(provider.backend, "info", None)) else None),
                "capabilities": sorted(provider.capabilities),
                "context_window": provider.context_window,
                "max_output_tokens": provider.max_output_tokens,
                "is_local": provider.is_local,
                "quality_score": provider.quality_score,
                "expected_latency_ms": provider.expected_latency_ms,
                "input_cost_per_1k": provider.input_cost_per_1k,
                "output_cost_per_1k": provider.output_cost_per_1k,
                "pricing": {
                    "source": provider.metadata.get("pricing_source"),
                    "effective_date": provider.metadata.get("pricing_effective_date"),
                    "currency": provider.metadata.get("pricing_currency", "USD"),
                    "basis": provider.metadata.get("pricing_basis"),
                },
                "health": self.provider_registry.health(provider.provider_id),
            })
        return result

    async def probe_provider(self, provider_id: str) -> dict[str, Any]:
        """Run an explicit health probe for one registered provider."""
        return await self.provider_registry.probe(provider_id)

    # ---- generation ---------------------------------------------------------
    async def stream(self, messages: list[ChatMessage], params: GenParams,
                     cancel: threading.Event, queue_timeout: float = 120,
                     route_request: ModelRouteRequest | None = None,
                     provider_timeout: float = 600) -> AsyncIterator[str]:
        profile_id = self._request_profile.get()
        if route_request is None:
            # Profiles injected by older embedders/tests may not yet have a
            # registry entry. Preserve their legacy stream/fallback semantics.
            if profile_id is not None and self.provider_registry.get(profile_id) is None:
                route_request = None
            else:
                if profile_id is None:
                    default_provider = self.provider_registry.get("default")
                    if (default_provider is None
                            or default_provider.backend is not self._fallback_backend):
                        fallback_profile = self._fallback_profile or {}
                        fallback_kind = str(fallback_profile.get("backend") or
                                             getattr(self._fallback_backend, "name", "echo"))
                        fallback_config = dict(fallback_profile.get("config") or {})
                        self._register_provider(
                            "default", self._fallback_backend, fallback_kind, fallback_config)
                route_request = self._infer_route_request(
                    messages, params, profile_id or "default")
        self._waiting += 1
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=queue_timeout)
        except TimeoutError:
            raise BackendError("Server busy: generation queue timed out.") from None
        finally:
            self._waiting -= 1
        self._active += 1
        backend = self.current_backend
        profile_id = self._request_profile.get()
        fallback = (self._fallback_backend
                    if profile_id and backend is not self._fallback_backend
                    else None)
        emitted = False
        try:
            if route_request is not None:
                self._request_selected_provider.set(None)
                self._request_used_fallback.set(False)

                def selected_provider(provider_id: str) -> None:
                    self._request_selected_provider.set(provider_id)
                    self._request_used_fallback.set(
                        bool(route_request.preferred_provider
                             and provider_id != route_request.preferred_provider))

                async for chunk in self.model_router.stream(
                        route_request, messages, params, cancel,
                        timeout_s=provider_timeout,
                        on_provider_selected=selected_provider):
                    if cancel.is_set():
                        break
                    yield chunk
                return
            try:
                async for chunk in backend.stream(messages, params, cancel):
                    if cancel.is_set():
                        break
                    emitted = emitted or bool(chunk)
                    yield chunk
            except Exception as exc:
                if (fallback is None or emitted or cancel.is_set()
                        or not _retryable_profile_failure(exc)):
                    raise
                log.warning(
                    "saved model failed before output; trying Rama default (%s): %s",
                    profile_id, type(exc).__name__)
                async for chunk in fallback.stream(messages, params, cancel):
                    if cancel.is_set():
                        break
                    emitted = emitted or bool(chunk)
                    yield chunk
                self._request_used_fallback.set(True)
        finally:
            self._active -= 1
            self._sem.release()

    async def stream_events(
        self, messages: list[ChatMessage], params: GenParams,
        cancel: threading.Event, *,
        tools: tuple[ToolDefinition, ...] | list[ToolDefinition] = (),
        tool_choice: str = "auto",
        response_format: StructuredOutputSpec | None = None,
        route_request: ModelRouteRequest | None = None,
        queue_timeout: float = 120,
        provider_timeout: float = 600,
    ) -> AsyncIterator[ProviderEvent]:
        """Stream normalized provider events through the shared model router.

        Tool and schema capabilities become hard routing constraints. A model
        profile must explicitly declare them and its adapter must implement
        the corresponding native event transport.
        """
        if route_request is None:
            route_request = self._infer_route_request(
                messages, params, self._request_profile.get() or "default")
        required = set(route_request.capabilities)
        if tools:
            required.add("tool-use")
        if response_format is not None:
            required.add("structured-output")
        route_request = replace(route_request, capabilities=frozenset(required))
        adapter_request = AdapterRequest(
            messages=messages, params=params, tools=tuple(tools),
            tool_choice=tool_choice, response_format=response_format,
            cancellation=cancel,
        )
        self._waiting += 1
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=queue_timeout)
        except TimeoutError:
            raise BackendError("Server busy: generation queue timed out.") from None
        finally:
            self._waiting -= 1
        self._active += 1
        try:
            async for event in self.model_router.stream_events(
                route_request, adapter_request, cancel,
                timeout_s=provider_timeout,
            ):
                if cancel.is_set():
                    break
                yield event
        finally:
            self._active -= 1
            self._sem.release()

    async def complete(self, messages: list[ChatMessage], params: GenParams,
                       route_request: ModelRouteRequest | None = None,
                       provider_timeout: float = 600) -> str:
        cancel = threading.Event()
        return "".join([c async for c in self.stream(
            messages, params, cancel, route_request=route_request,
            provider_timeout=provider_timeout)])

    async def embed(self, texts: list[str]) -> list[list[float]] | None:
        if not self.embedder:
            return None
        return await self.embedder.embed(texts)

    def set_embedder(self, backend: ModelBackend | None) -> None:
        self.embedder = backend
