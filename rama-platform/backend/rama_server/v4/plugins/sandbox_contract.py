"""PluginRuntime contract — the sandbox boundary for v4 plugins.

v1 scope (documented limitation): **no arbitrary plugin code execution**.
Plugins are *adapters* — declared manifest + capability surface + an
optional in-process adapter object implementing :class:`PluginAdapter`.
There is no plugin loader, no entry-point resolution, no subprocess or
WASM sandbox yet; that lands with the Developer Studio/tool-SDK work in
``master_v4/10_AUTOMATION_AND_EXTENSIBILITY``.

What v1 *does* enforce:

- deny-by-default capabilities (:mod:`v4.plugins.grants`);
- lifecycle gating — only ``enabled`` plugins may run
  (:class:`PluginRegistry.runnable` / ``get_state``);
- declared-capability-only dispatch — :class:`SandboxedPluginRuntime`
  refuses any capability absent from the manifest, and any scope/egress
  outside the effective :class:`CapabilityGrants`;
- audit-friendly results — every call returns a :class:`PluginResult`
  with ok/error, never raises for capability denials.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .grants import CapabilityGrants, grants_for
from .manifest import PluginManifest, RUNNABLE_STATES
from .registry import PluginRegistry


@dataclass(frozen=True)
class PluginRequest:
    """A single capability invocation against a plugin."""

    plugin_id: str
    capability: str
    scope: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    actor: str | None = None  # user/org identity for policy decisions


@dataclass(frozen=True)
class PluginResult:
    """Uniform result envelope; ``ok=False`` covers denials and errors."""

    ok: bool
    plugin_id: str
    capability: str
    data: Any = None
    error: str | None = None
    denied: bool = False  # True when refused by grants/lifecycle, not by the adapter


@runtime_checkable
class PluginAdapter(Protocol):
    """In-process adapter a plugin provides (v1: connectors/built-ins only).

    Implementations MUST only touch the surfaces their manifest declares;
    the runtime contract cannot sandbox in-process Python — adapters are
    trusted code reviewed through the plugin checklist.
    """

    def invoke(self, capability: str,
               request: PluginRequest) -> PluginResult:
        """Execute ``capability`` for ``request`` and return a result."""
        ...


class PluginRuntime(Protocol):
    """Runtime surface callers use; :class:`SandboxedPluginRuntime` is the
    v1 implementation."""

    def run(self, request: PluginRequest) -> PluginResult:
        ...


class SandboxedPluginRuntime:
    """Grant- and lifecycle-enforcing dispatcher over a registry.

    Parameters
    ----------
    registry:
        :class:`PluginRegistry` (owns manifest + lifecycle state).
    adapters:
        Optional ``{plugin_id: PluginAdapter}`` map. Plugins without an
        adapter are manifest-only (catalog entries) and return
        ``ok=False, error="no adapter"`` for invocations — they can still
        be listed, granted and reviewed.
    policy:
        Optional :class:`CapabilityGrants` policy ceiling applied to every
        dispatch (see :func:`v4.plugins.grants.grants_for`).
    """

    def __init__(self,
                 registry: PluginRegistry,
                 adapters: dict[str, PluginAdapter] | None = None,
                 policy: Any = None) -> None:
        self._registry = registry
        self._adapters = dict(adapters or {})
        self._policy = policy

    # -- PluginRuntime protocol ----------------------------------------------

    def run(self, request: PluginRequest) -> PluginResult:
        manifest = self._registry.get(request.plugin_id)
        if manifest is None:
            return PluginResult(
                ok=False, plugin_id=request.plugin_id,
                capability=request.capability,
                error="unknown plugin", denied=True)

        state = self._registry.get_state(request.plugin_id)
        if state not in RUNNABLE_STATES:
            return PluginResult(
                ok=False, plugin_id=request.plugin_id,
                capability=request.capability,
                error=f"plugin state {state!r} is not runnable",
                denied=True)

        if request.capability not in manifest.capabilities:
            return PluginResult(
                ok=False, plugin_id=request.plugin_id,
                capability=request.capability,
                error="capability not declared in manifest", denied=True)

        grants = grants_for(manifest, self._policy)
        if not grants.authorize(request.capability, request.scope):
            return PluginResult(
                ok=False, plugin_id=request.plugin_id,
                capability=request.capability,
                error="capability/scope denied by grants", denied=True)

        adapter = self._adapters.get(request.plugin_id)
        if adapter is None:
            return PluginResult(
                ok=False, plugin_id=request.plugin_id,
                capability=request.capability,
                error="no adapter registered for plugin")
        return adapter.invoke(request.capability, request)

    # -- convenience ------------------------------------------------------------

    def register_adapter(self, plugin_id: str,
                         adapter: PluginAdapter) -> None:
        self._adapters[plugin_id] = adapter

    def capabilities(self, plugin_id: str) -> frozenset[str]:
        manifest = self._registry.get(plugin_id)
        return frozenset(manifest.capabilities) if manifest else frozenset()

    def grants(self, plugin_id: str) -> CapabilityGrants | None:
        return self._registry.grants_for(plugin_id, self._policy)
