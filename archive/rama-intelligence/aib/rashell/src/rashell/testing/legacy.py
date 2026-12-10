"""pytest helpers: build shells without exec() and without touching user settings."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QApplication

from rashell.app.application import make_shell
from rashell.core.runtime import clear_current
from rashell.shell import AppShell


def make_test_shell(window_cls: type[AppShell] = AppShell, **kwargs: Any) -> AppShell:
    """`make_shell(..., memory=True)`: settings live in memory, nothing is shown."""
    kwargs.setdefault("app_name", "Rama Test")
    kwargs.setdefault("org", "Rama")
    return make_shell(window_cls, memory=True, **kwargs)


def settle(shell: AppShell | None = None) -> None:
    """Flush the coalesced restyle timer and pending events."""
    if shell is not None:
        shell.ui.apply()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def reset_runtime() -> None:
    """Forget the registry that get_ui()/get_prefs() read (test isolation)."""
    clear_current()
