"""Compatibility helpers: adopt existing windows into the shell runtime."""

from __future__ import annotations

from typing import Any

from rashell.core.runtime import bind_window, current_prefs, current_ui


def adopt_main_window(window: Any, *, prefs: Any = None, ui: Any = None,
                      primary: bool = True) -> Any:
    """Bind an already-created window to the active Prefs/UIStyle context.

    Used by apps that build their QMainWindow themselves instead of going
    through ``make_shell()``/``run()``.
    """
    prefs = prefs if prefs is not None else current_prefs()
    ui = ui if ui is not None else current_ui()
    if prefs is None or ui is None:
        raise RuntimeError(
            "adopt_main_window() called before run()/make_shell()")
    bind_window(window, prefs=prefs, ui=ui, primary=primary)
    return window
