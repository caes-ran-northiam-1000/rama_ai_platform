"""ProviderRegistry — catalog, per-workspace enablement, health, circuit breaker.

Providers are registered as *instances* (anything satisfying the
:class:`~.base.SearchProvider` protocol plus a ``category`` attribute). The
registry never imports provider modules itself — callers wire adapters in::

    registry = ProviderRegistry()
    registry.register(RSSProvider(feeds=[...]))
    registry.register(PublicJsonProvider(api="hn_algolia"))
    hits = await registry.search("news", request, workspace_id="ws-1")

Health model
------------
Each provider carries one of these states (``HEALTH_STATES``):

- ``healthy``        — last call succeeded (or never called)
- ``degraded``       — last failure was transient (timeout, 5xx, network)
- ``rate_limited``   — provider signalled HTTP 429 / quota exhaustion
- ``auth_failed``    — provider signalled 401/403 / bad credentials
- ``unavailable``    — circuit breaker open, or repeated hard failures
- ``disabled``       — administratively disabled (globally or per-workspace)

Failures are reported via :meth:`ProviderRegistry.record_success` /
:meth:`record_failure`; :meth:`ProviderRegistry.search` does this
automatically around each adapter call. A simple circuit breaker opens after
``failure_threshold`` consecutive failures and stays open for ``cooldown``
seconds; the first call after cooldown is allowed through as a half-open probe.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Iterable

from .base import (ProviderAuthError, ProviderError, ProviderRateLimited,
                   ProviderUnavailable, SearchHit, SearchRequest,
                   SearchProvider)

log = logging.getLogger(__name__)

#: Canonical provider categories.
CATEGORIES = ("web_search", "news", "market_data", "fetch", "archive")

#: Health states, ordered roughly healthy → broken.
HEALTH_STATES = ("healthy", "degraded", "rate_limited", "auth_failed",
                 "unavailable", "disabled")

#: workspace_id wildcard — enable/disable entries without a workspace apply
#: to every workspace.
GLOBAL = "*"


class RegistryError(Exception):
    """Registry misuse (duplicate name, unknown provider, bad category)."""


@dataclass
class _Health:
    state: str = "healthy"
    since: float = field(default_factory=time.monotonic)
    consecutive_failures: int = 0
    last_error: str | None = None
    circuit_open_until: float = 0.0
    last_success_at: float | None = None


@dataclass
class _Entry:
    provider: SearchProvider
    health: _Health = field(default_factory=_Health)
    #: (workspace_id|GLOBAL) -> enabled flag; missing key = enabled
    workspace_enabled: dict[str, bool] = field(default_factory=dict)


class ProviderRegistry:
    """In-process registry of search/fetch providers.

    Not persisted — workspace enablement is runtime state. A future router
    can hydrate it from ``config.json`` / a ``providers`` settings section.
    """

    def __init__(self, *, failure_threshold: int = 3, cooldown: float = 60.0,
                 degraded_cooldown: float = 30.0) -> None:
        self._entries: dict[str, _Entry] = {}
        self._failure_threshold = max(1, int(failure_threshold))
        self._cooldown = max(1.0, float(cooldown))
        self._degraded_cooldown = max(1.0, float(degraded_cooldown))
        self._lock = threading.RLock()

    # ---------------------------------------------------------- register --
    def register(self, provider: SearchProvider, *,
                 enabled: bool | None = None,
                 workspaces: Iterable[str] | None = None) -> SearchProvider:
        """Register a provider instance. ``name`` must be unique.

        ``enabled=False`` disables it globally; ``workspaces`` optionally
        pre-seeds per-workspace enablement for the given ids.
        """
        name = getattr(provider, "name", None)
        category = getattr(provider, "category", None)
        if not name or not isinstance(name, str):
            raise RegistryError("provider must define a non-empty 'name'")
        if category not in CATEGORIES:
            raise RegistryError(
                f"provider '{name}' has unknown category '{category}' "
                f"(expected one of {CATEGORIES})")
        with self._lock:
            if name in self._entries:
                raise RegistryError(f"provider '{name}' is already registered")
            entry = _Entry(provider=provider)
            if enabled is False:
                entry.workspace_enabled[GLOBAL] = False
            for ws in workspaces or ():
                entry.workspace_enabled[ws] = True
            self._entries[name] = entry
        log.info("registered provider %r (category=%s)", name, category)
        return provider

    def unregister(self, name: str) -> None:
        with self._lock:
            if self._entries.pop(name, None) is None:
                raise RegistryError(f"provider '{name}' is not registered")

    def get(self, name: str) -> SearchProvider:
        with self._lock:
            entry = self._entries.get(name)
        if entry is None:
            raise RegistryError(f"provider '{name}' is not registered")
        return entry.provider

    # ------------------------------------------------------------ lookup --
    def names(self, *, category: str | None = None,
              workspace_id: str | None = None) -> list[str]:
        """Registered provider names, optionally filtered by category and
        limited to providers enabled for ``workspace_id``."""
        with self._lock:
            entries = list(self._entries.items())
        out = []
        for name, entry in entries:
            if category and getattr(entry.provider, "category", None) != category:
                continue
            if workspace_id is not None and not self.is_enabled(name, workspace_id):
                continue
            out.append(name)
        return sorted(out)

    def providers(self, *, category: str | None = None,
                  workspace_id: str | None = None) -> list[SearchProvider]:
        return [self.get(n) for n in self.names(category=category,
                                                workspace_id=workspace_id)]

    def categories(self) -> dict[str, list[str]]:
        """``{category: [provider names]}`` for the whole registry."""
        out: dict[str, list[str]] = {c: [] for c in CATEGORIES}
        for name, entry in self._entries.items():
            cat = getattr(entry.provider, "category", None)
            if cat in out:
                out[cat].append(name)
        return {c: sorted(v) for c, v in out.items() if v}

    # ------------------------------------------------------ enable/disable
    def set_enabled(self, name: str, enabled: bool, *,
                    workspace_id: str | None = None) -> None:
        """Enable/disable a provider globally (``workspace_id=None``) or for
        one workspace. Workspace entries override the global flag."""
        key = workspace_id if workspace_id else GLOBAL
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                raise RegistryError(f"provider '{name}' is not registered")
            if enabled:
                entry.workspace_enabled.pop(key, None)
            else:
                entry.workspace_enabled[key] = False
            if key == GLOBAL:
                entry.health.state = "disabled" if not enabled else "healthy"
                entry.health.since = time.monotonic()

    def is_enabled(self, name: str, workspace_id: str | None = None) -> bool:
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                return False
            flags = entry.workspace_enabled
            if workspace_id and workspace_id in flags:
                return bool(flags[workspace_id])
            if GLOBAL in flags:
                return bool(flags[GLOBAL])
            return True

    # ------------------------------------------------------------- health --
    def health(self, name: str, *, workspace_id: str | None = None) -> dict[str, Any]:
        """Public health snapshot for one provider."""
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                raise RegistryError(f"provider '{name}' is not registered")
            h = entry.health
            enabled = self.is_enabled(name, workspace_id)
            state = "disabled" if not enabled else h.state
            now = time.monotonic()
            circuit_open = h.circuit_open_until > now
            return {
                "name": name,
                "category": getattr(entry.provider, "category", None),
                "state": state,
                "enabled": enabled,
                "consecutive_failures": h.consecutive_failures,
                "circuit_open": circuit_open,
                "circuit_open_seconds": max(0.0, h.circuit_open_until - now),
                "last_error": h.last_error,
                "last_success_at": (
                    time.time() - (now - h.last_success_at)
                    if h.last_success_at is not None else None),
                "since_seconds": now - h.since,
            }

    def health_all(self, *, workspace_id: str | None = None) -> dict[str, dict[str, Any]]:
        return {name: self.health(name, workspace_id=workspace_id)
                for name in sorted(self._entries)}

    def record_success(self, name: str) -> None:
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                return
            h = entry.health
            h.state = "healthy"
            h.since = time.monotonic()
            h.consecutive_failures = 0
            h.circuit_open_until = 0.0
            h.last_error = None
            h.last_success_at = time.monotonic()

    def record_failure(self, name: str, exc: BaseException) -> None:
        """Classify a provider failure into a health state + breaker count."""
        state = self._classify(exc)
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                return
            h = entry.health
            h.state = state
            h.since = time.monotonic()
            h.last_error = f"{type(exc).__name__}: {exc}"[:300]
            h.consecutive_failures += 1
            if h.consecutive_failures >= self._failure_threshold:
                cooldown = (self._cooldown if state in {"unavailable", "auth_failed"}
                            else self._degraded_cooldown)
                h.circuit_open_until = time.monotonic() + cooldown
                h.state = "unavailable"
                log.warning("provider %r circuit opened for %.0fs after %d failures",
                            name, cooldown, h.consecutive_failures)

    @staticmethod
    def _classify(exc: BaseException) -> str:
        if isinstance(exc, ProviderRateLimited):
            return "rate_limited"
        if isinstance(exc, ProviderAuthError):
            return "auth_failed"
        if isinstance(exc, ProviderUnavailable):
            return "unavailable"
        if isinstance(exc, ProviderError):
            return "degraded"
        # Unknown exceptions are treated as transient provider failures.
        return "degraded"

    # -------------------------------------------------------------- query --
    async def search(self, category: str, request: SearchRequest, *,
                     workspace_id: str | None = None,
                     fail_fast: bool = False) -> list[SearchHit]:
        """Fan out to every healthy, enabled provider in ``category``.

        Returns merged hits sorted by ``retrieved_at`` desc. Per-provider
        failures are recorded on the registry and skipped unless
        ``fail_fast=True``. Disabled/circuit-open providers are skipped.
        """
        hits: list[SearchHit] = []
        for name in self.names(category=category, workspace_id=workspace_id):
            provider = self.get(name)
            if not self._usable(name, workspace_id):
                continue
            try:
                result = await provider.search(request)
            except Exception as exc:  # noqa: BLE001 - isolate provider failures
                self.record_failure(name, exc)
                log.warning("provider %r search failed: %s", name, exc)
                if fail_fast:
                    raise
                continue
            self.record_success(name)
            hits.extend(result or [])
        hits.sort(key=lambda h: h.retrieved_at, reverse=True)
        return hits[: max(1, request.limit * 4)]  # generous pre-cap; caller trims

    def _usable(self, name: str, workspace_id: str | None) -> bool:
        """Enabled + circuit closed."""
        if not self.is_enabled(name, workspace_id):
            return False
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                return False
            return entry.health.circuit_open_until <= time.monotonic()

    # ------------------------------------------------------------ utils ---
    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, name: str) -> bool:
        return name in self._entries

    def __repr__(self) -> str:
        return f"ProviderRegistry({len(self._entries)} providers)"
