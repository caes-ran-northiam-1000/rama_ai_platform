"""ConfigWatcher — consumers subscribe to a profile's revision and receive
typed change sets (which leaves changed + apply modes), not a bare boolean.
Debounced; baseline revision captured at construction so pre-launch edits
aren't missed (fixes F30)."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

from .config_schema import diff_configs, get_leaf
from .config_store import read_config, read_revision


class ConfigWatcher:
    def __init__(self, root: Path, profile: Path, *,
                 interval: float = 1.0,
                 on_change: Callable[[list[dict]], None] | None = None):
        self.root = Path(root)
        self.profile = Path(profile)
        self.interval = interval
        self.on_change = on_change
        self._baseline_rev = read_revision(self.profile)
        self._baseline_config = read_config(self.profile, strict=False)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="config-watcher")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self.poll()

    def poll(self) -> list[dict] | None:
        """Check once; returns change list if revision advanced, else None."""
        rev = read_revision(self.profile)
        if rev == self._baseline_rev:
            return None
        new_config = read_config(self.profile, strict=False)
        changes = diff_configs(self._baseline_config, new_config)
        # annotate apply mode already in diff; filter to schema-known leaves
        self._baseline_rev = rev
        self._baseline_config = new_config
        if changes and self.on_change:
            self.on_change(changes)
        return changes


def apply_mode_handlers(changes: list[dict]) -> dict[str, list[dict]]:
    """Group changes by apply mode for consumer handlers."""
    groups: dict[str, list[dict]] = {}
    for c in changes:
        groups.setdefault(c.get("apply", "restart"), []).append(c)
    return groups
