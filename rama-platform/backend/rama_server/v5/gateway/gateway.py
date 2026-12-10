"""ProviderGateway — runtime policy enforcement for model calls (WP-04).

Boundary: request → validate PolicyEnvelope → select provider honoring
locality rules → invoke adapter → attribute usage. Fallback never widens
permissions. RESTRICTED can never reach a remote/unknown provider.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from ..contracts import (DataClass, PolicyEnvelope, ProviderCapability,
                         provider_class)
from .errors import (GatewayError, PolicyDenied, ProviderUnavailable,
                     UnsupportedCapability)

SUPPORTED = set(ProviderCapability)
_RETRYABLE_GATEWAY_CATEGORIES = {
    "provider_unavailable", "timeout", "rate_limited",
}


def _retryable_provider_failure(exc: GatewayError) -> bool:
    """Only transient provider failures may advance the fallback chain."""
    return exc.category in _RETRYABLE_GATEWAY_CATEGORIES


@dataclass
class GatewayRequest:
    capability: ProviderCapability
    messages: list[dict] | None = None      # chat
    texts: list[str] | None = None          # embed
    query: str | None = None                # rerank
    documents: list[Any] | None = None      # rerank
    uri: str | None = None                  # fetch
    audio: bytes | None = None              # transcribe
    policy: PolicyEnvelope | None = None
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    timeout_s: float | None = None
    params: dict = field(default_factory=dict)


@dataclass
class GatewayResult:
    capability: ProviderCapability
    provider: str
    trace_id: str
    text: str | None = None
    embeddings: list | None = None
    output: Any = None                      # rerank / fetch / transcribe
    usage: dict | None = None               # None = backend didn't report
    elapsed_ms: float = 0.0
    fell_back: bool = False


class ProviderGateway:
    """Routes capability requests through policy enforcement to adapters.

    adapters: {provider_name: adapter} — adapter has .name and async
      complete(messages, params) / embed(texts) (or .stream for chat).
    provider_meta: {name: {"class": "local"|"remote"}} optional overrides;
      absent entries fall back to canonical provider_class() (unknown →
      remote, fail-safe).
    """

    def __init__(self, adapters: dict, provider_meta: dict | None = None,
                 default_policy: PolicyEnvelope | None = None,
                 local_registry: set | None = None):
        self.adapters = adapters
        self.meta = provider_meta or {}
        self.default_policy = default_policy
        # Trusted locality registry: ONLY names explicitly registered here
        # (or canonical LOCAL_PROVIDERS) may be local. provider_meta can
        # never promote an unknown/remote provider to local — it may only
        # narrow (mark a canonical-local provider remote).
        self.local_registry = set(local_registry or set())

    def _adapter_locality(self, name: str) -> str | None:
        """Locality declared by the adapter itself (e.g. derived from the
        actual backend transport). Returns 'local'/'remote' or None when the
        adapter doesn't declare — name-based classification then applies.
        Adapter declarations are trusted server-side metadata: they may
        mark a canonical-local provider remote (the Lane-4 fix) and a
        transport-local provider local."""
        adapter = self.adapters.get(name)
        if adapter is None:
            return None
        loc = getattr(adapter, "locality", None)
        if callable(loc):
            try:
                loc = loc()
            except Exception:
                loc = None
        if loc in ("local", "remote"):
            return loc
        il = getattr(adapter, "is_local", None)
        if il is True:
            return "local"
        if il is False:
            return "remote"
        return None

    def _provider_class(self, name: str) -> str:
        # Transport truth first: an adapter that knows its backend locality
        # overrides BOTH the name registry and provider_meta. This is what
        # stops a remote-backed manager registered as "local-daemon" from
        # being fail-open under RESTRICTED/local_only policies.
        declared = self._adapter_locality(name)
        if declared is not None:
            return declared
        canon = provider_class(name)
        if canon == "local" or name in self.local_registry:
            return "local"
        # meta may downgrade a canonical-local provider to remote/unknown,
        # but can NEVER upgrade anything to local.
        m = self.meta.get(name, {})
        mc = m.get("class")
        if canon == "local" and mc in ("remote", "unknown"):
            return mc
        return "remote" if canon == "remote" else "unknown"

    def _ordered_providers(self, req: GatewayRequest) -> list[str]:
        pol = req.policy or self.default_policy
        allowed = (list(pol.allowed_providers)
                   if pol and pol.allowed_providers
                   else list(self.adapters))
        # local-only / RESTRICTED: canonical-local providers only
        if pol and (getattr(pol, "local_only", False)
                    or pol.data_class is DataClass.RESTRICTED):
            allowed = [p for p in allowed
                       if self._provider_class(p) == "local"]
        # fallback chain: only providers already permitted above
        if pol and getattr(pol, "fallback_chain", None):
            allowed += [p for p in pol.fallback_chain
                        if p in self.adapters and p not in allowed]
        # never serve a provider outside allowed set
        return [p for p in allowed if p in self.adapters]

    def _permits(self, name: str, pol: PolicyEnvelope | None) -> bool:
        if pol is None:
            return True
        in_allowlist = (not pol.allowed_providers
                        or name in pol.allowed_providers
                        or name in (pol.fallback_chain or []))
        locality_allowed = (
            not (getattr(pol, "local_only", False)
                 or pol.data_class is DataClass.RESTRICTED)
            or self._provider_class(name) == "local"
        )
        return in_allowlist and locality_allowed

    def supports(self, name: str, capability: ProviderCapability) -> bool:
        """Whether a registered adapter can execute a capability."""
        adapter = self.adapters.get(name)
        if adapter is None:
            return False
        declared = getattr(adapter, "capabilities", None)
        if declared is not None and capability not in declared and \
                capability.value not in declared:
            return False
        if capability is ProviderCapability.CHAT:
            return callable(getattr(adapter, "complete", None)) or \
                callable(getattr(adapter, "stream", None))
        return callable(getattr(adapter, capability.value, None))

    def _policy_for(self, capability: ProviderCapability,
                    policy: PolicyEnvelope | None) -> PolicyEnvelope | None:
        """Apply gateway defaults to an operation without changing policy.

        An explicitly supplied policy is a request contract and must match.
        The gateway-level policy is a shared set of constraints, so its
        capability label is adapted to the operation being dispatched.
        """
        if policy is not None:
            if policy.capability is not capability:
                raise PolicyDenied("policy capability does not match request")
            return policy
        default = self.default_policy
        if default is not None and default.capability is not capability:
            return default.model_copy(update={"capability": capability})
        return default

    async def invoke(self, req: GatewayRequest,
                     cancel: Any = None) -> GatewayResult:
        import asyncio

        if req.capability not in SUPPORTED:
            raise UnsupportedCapability(req.capability.value)
        pol = self._policy_for(req.capability, req.policy)
        ordered = [p for p in self._ordered_providers(req)
                   if self._permits(p, pol)]
        if not ordered:
            raise PolicyDenied("no provider satisfies policy")
        last_err: Exception | None = None
        for i, name in enumerate(ordered):
            adapter = self.adapters[name]
            if not self.supports(name, req.capability):
                continue
            t0 = time.time()
            try:
                # Bound buffered calls too: otherwise a stuck completion or
                # embedder can occupy a worker forever and never reach a
                # permitted fallback. wait_for cancels the in-flight call.
                timeout = self._timeout if req.timeout_s is None else req.timeout_s
                if timeout <= 0:
                    raise GatewayError("request timeout must be positive",
                                       category="invalid_request")
                if req.capability is ProviderCapability.CHAT:
                    call = self._chat(adapter, req, cancel)
                elif req.capability is ProviderCapability.EMBED:
                    call = self._embed(adapter, req)
                else:
                    method = getattr(adapter, req.capability.value, None)
                    if not callable(method):
                        continue
                    call = self._invoke_extended(method, req)
                output = await asyncio.wait_for(call, timeout=timeout)
                if cancel is not None and getattr(cancel, "is_set", lambda: False)():
                    raise GatewayError("cancelled", category="cancelled")
                if req.capability is ProviderCapability.CHAT:
                    return GatewayResult(req.capability, name, req.trace_id,
                                         text=output,
                                         elapsed_ms=(time.time()-t0)*1000,
                                         fell_back=i > 0)
                if req.capability is ProviderCapability.EMBED:
                    return GatewayResult(req.capability, name, req.trace_id,
                                         embeddings=output,
                                         elapsed_ms=(time.time()-t0)*1000,
                                         fell_back=i > 0)
                return GatewayResult(req.capability, name, req.trace_id,
                                     output=output,
                                     elapsed_ms=(time.time()-t0)*1000,
                                     fell_back=i > 0)
            except TimeoutError:
                last_err = GatewayError("provider request timed out",
                                        category="timeout")
                if cancel is not None and getattr(cancel, "is_set", lambda: False)():
                    raise GatewayError("cancelled", category="cancelled") from None
                continue
            except GatewayError as exc:
                if not _retryable_provider_failure(exc):
                    # Policy and contract errors are terminal. Keep their
                    # category while stripping adapter detail.
                    raise GatewayError(f"provider error ({exc.category})",
                                       category=exc.category) from None
                last_err = exc
                if cancel is not None and getattr(cancel, "is_set",
                                                  lambda: False)():
                    raise GatewayError("cancelled",
                                       category="cancelled") from None
                continue
            except Exception as exc:
                last_err = exc
                if cancel is not None and getattr(cancel, "is_set",
                                                  lambda: False)():
                    raise GatewayError("cancelled",
                                       category="cancelled") from None
                continue
        raise ProviderUnavailable(
            "all providers failed; last: "
            f"{type(last_err).__name__ if last_err else 'none'}")

    async def _chat(self, adapter, req, cancel):
        if hasattr(adapter, "complete"):
            return await adapter.complete(req.messages or [], req.params)
        out = []
        async for chunk in adapter.stream(req.messages or [], req.params,
                                          cancel):
            out.append(chunk)
        return "".join(out)

    async def _embed(self, adapter, req):
        return await adapter.embed(req.texts or [])

    async def _invoke_extended(self, method, req):
        """Call the stable positional contract for non-chat providers."""
        if req.capability is ProviderCapability.RERANK:
            return await method(req.query or "", req.documents or [],
                                req.params)
        if req.capability is ProviderCapability.FETCH:
            return await method(req.uri or "", req.params)
        if req.capability is ProviderCapability.TRANSCRIBE:
            return await method(req.audio or b"", req.params)
        raise UnsupportedCapability(req.capability.value)

    async def stream(self, messages, params=None, cancel=None,
                     policy: PolicyEnvelope | None = None,
                     timeout_s: float | None = None):
        """Manager-compatible streaming: policy checked BEFORE first chunk;
        chunks forwarded incrementally; cancellation + timeout honored."""
        import asyncio
        cap = ProviderCapability.CHAT
        pol = self._policy_for(ProviderCapability.CHAT, policy)
        ordered = [p for p in self._ordered_providers(
            GatewayRequest(cap, policy=pol)) if self._permits(p, pol)]
        if not ordered:
            raise PolicyDenied("no provider satisfies policy")
        last_err = None
        for name in ordered:
            adapter = self.adapters[name]
            if not self.supports(name, ProviderCapability.CHAT) or \
                    not hasattr(adapter, "stream"):
                continue
            emitted = False
            try:
                ait = adapter.stream(messages, params, cancel)
                bound = timeout_s or self._timeout
                try:
                    first = await asyncio.wait_for(
                        ait.__anext__(), timeout=bound)
                except StopAsyncIteration:
                    return
                yield first
                emitted = True
                # timeout applies to EVERY chunk, not just the first;
                # aclose() releases the manager's semaphore on any exit
                try:
                    while True:
                        try:
                            chunk = await asyncio.wait_for(
                                ait.__anext__(), timeout=bound)
                        except StopAsyncIteration:
                            break
                        yield chunk
                finally:
                    aclose = getattr(ait, "aclose", None)
                    if aclose is not None:
                        try:
                            await aclose()
                        except Exception:
                            pass
                return
            except GatewayError as exc:
                if cancel is not None and getattr(cancel, "is_set",
                                                  lambda: False)():
                    raise GatewayError("cancelled",
                                       category="cancelled") from None
                if emitted:
                    raise GatewayError(
                        "provider stream interrupted after output began",
                        category=exc.category) from None
                if not _retryable_provider_failure(exc):
                    raise GatewayError(f"provider error ({exc.category})",
                                       category=exc.category) from None
                last_err = exc
                if cancel is not None and getattr(cancel, "is_set",
                                                  lambda: False)():
                    raise GatewayError("cancelled",
                                       category="cancelled") from None
                continue
            except Exception as exc:
                if cancel is not None and getattr(cancel, "is_set",
                                                  lambda: False)():
                    raise GatewayError("cancelled",
                                       category="cancelled") from None
                if emitted:
                    raise GatewayError(
                        "provider stream interrupted after output began",
                        category="provider_unavailable") from None
                last_err = exc
                if cancel is not None and getattr(cancel, "is_set",
                                                  lambda: False)():
                    raise GatewayError("cancelled",
                                       category="cancelled") from None
                continue
        raise ProviderUnavailable(
            "all providers failed; last: "
            f"{type(last_err).__name__ if last_err else 'none'}")

    async def embed(self, texts, policy: PolicyEnvelope | None = None,
                    timeout_s: float | None = None):
        """Manager-compatible embed: policy-checked vector routing."""
        result = await self.invoke(GatewayRequest(
            ProviderCapability.EMBED, texts=texts, policy=policy,
            timeout_s=timeout_s))
        return result.embeddings

    async def complete(self, messages, params=None, policy=None,
                       timeout_s: float | None = None):
        """Manager-compatible buffered completion through the gateway."""
        parts = []
        async for chunk in self.stream(messages, params, None, policy,
                                       timeout_s):
            parts.append(chunk)
        return "".join(parts)

    _timeout = 120.0  # default bound; per-request override via invoke()


class ModelManagerGatewayAdapter:
    """Thin adapter exposing the existing ModelManager through the gateway."""

    def __init__(self, manager, name: str = "local-model-manager",
                 capabilities: set | None = None):
        self.manager = manager
        self.name = name
        self.capabilities = capabilities or {ProviderCapability.CHAT,
                                             ProviderCapability.EMBED}

    @property
    def locality(self) -> str:
        """Locality of the manager's ACTIVE backend transport — not the
        provider name this adapter is registered under. 'unknown' when the
        backend doesn't declare (gateway then falls back to name rules)."""
        be = getattr(self.manager, "current_backend", None) or getattr(self.manager, "backend", None)
        il = getattr(be, "is_local", None)
        if callable(il):
            try:
                il = il()
            except Exception:
                il = None
        if il is True:
            return "local"
        if il is False:
            return "remote"
        return "unknown"

    async def complete(self, messages, params=None):
        from ...llm.base import ChatMessage, GenParams
        msgs = [m if hasattr(m, "role") else ChatMessage(**m)
                for m in (messages or [])]
        p = params
        if p is None or not hasattr(p, "max_tokens"):
            try:
                p = GenParams()
            except Exception:
                p = params
        return await self.manager.complete(msgs, p)

    async def embed(self, texts):
        return await self.manager.embed(texts or [])

    async def stream(self, messages, params=None, cancel=None):
        """Delegate to ModelManager.stream preserving chunk delivery.
        Must be a genuine async iterator (yield), not a coroutine returning one."""
        async for chunk in self.manager.stream(messages, params, cancel):
            yield chunk
