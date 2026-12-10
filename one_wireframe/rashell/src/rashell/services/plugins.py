"""Explicit, failure-isolated discovery for Rama Shell extension points."""
from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import entry_points
from rashell.diagnostics import debug_exception
from typing import Any, Callable


@dataclass(frozen=True)
class PluginResult:
    name: str
    group: str
    loaded: bool
    value: Any = None
    error: str = ""


class PluginManager:
    """Loads Python entry points only when asked; failures never abort the host app.

    Supported groups: ``rashell.themes``, ``.pages``, ``.widgets`` and
    ``.services``. A loaded object may expose ``register(manager)`` or be a
    callable accepting the manager. The host decides what registration means.
    """

    GROUPS = (
        "rashell.themes", "rashell.pages",
        "rashell.widgets", "rashell.services",
    )

    def __init__(self) -> None:
        self.results: list[PluginResult] = []
        self._loaded: set[tuple[str, str]] = set()
        self._registrars: dict[str, Callable[[Any], Any]] = {}

    def register_group_handler(self, group: str, registrar: Callable[[Any], Any]) -> None:
        if group not in self.GROUPS:
            raise ValueError(f"Unsupported plugin group: {group!r}")
        self._registrars[group] = registrar

    def discover(self, groups: tuple[str, ...] | None = None) -> list[tuple[str, str]]:
        selected = groups or self.GROUPS
        available = entry_points()
        found = []
        for group in selected:
            if group not in self.GROUPS:
                raise ValueError(f"Unsupported plugin group: {group!r}")
            entries = available.select(group=group) if hasattr(available, "select") else available.get(group, ())
            found.extend((group, point.name) for point in entries)
        return found

    def load_all(self, manager: Any, groups: tuple[str, ...] | None = None) -> list[PluginResult]:
        selected = groups or self.GROUPS
        available = entry_points()
        new_results: list[PluginResult] = []
        for group in selected:
            if group not in self.GROUPS:
                raise ValueError(f"Unsupported plugin group: {group!r}")
            entries = available.select(group=group) if hasattr(available, "select") else available.get(group, ())
            for point in entries:
                key = (group, point.name)
                if key in self._loaded:
                    continue
                try:
                    plugin = point.load()
                    handler = self._registrars.get(group)
                    if handler is not None:
                        value = handler(plugin)
                    elif callable(getattr(plugin, "register", None)):
                        value = plugin.register(manager)
                    elif callable(plugin):
                        value = plugin(manager)
                    else:
                        raise TypeError("Plugin must expose register(manager) or be callable")
                    result = PluginResult(point.name, group, True, value=value)
                    self._loaded.add(key)
                except Exception as exc:  # plugin faults are isolated from the shell
                    debug_exception(f"loading plugin {point.name!r} from {group}", exc)
                    result = PluginResult(point.name, group, False, error=f"{type(exc).__name__}: {exc}")
                self.results.append(result)
                new_results.append(result)
        return new_results
