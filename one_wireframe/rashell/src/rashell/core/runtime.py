"""Per-window runtime context with a safe, documented fallback.

Resolution order for :func:`current_ui` / :func:`current_prefs`:

1. The shell window that is currently active (or that owns the focus widget,
   including dialogs parented to a shell).
2. The *primary* window's context — the first shell bound with
   ``primary=True`` (``window_id == "main"``). This is the compatibility
   fallback used before any window is active, e.g. in tests or non-GUI code.

Creating additional windows never replaces the primary context, and closing
a window removes its binding, so ``get_ui()`` / ``get_prefs()`` can never
silently return a destroyed window's context.
"""
from __future__ import annotations

import weakref
from typing import TYPE_CHECKING, Any

from rashell.diagnostics import debug_exception

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget
    from ..style.ui_style import UIStyle
    from .prefs import Prefs

# key -> weakref to the primary window's Prefs/UIStyle (survives until GC)
_FALLBACK: dict[str, Any] = {}
# widget -> (prefs, ui); weak keys drop dead windows automatically
_WINDOWS: Any = None  # WeakKeyDictionary, created lazily (Qt may be absent)


def _windows() -> Any:
    global _WINDOWS
    if _WINDOWS is None:
        from weakref import WeakKeyDictionary
        _WINDOWS = WeakKeyDictionary()
    return _WINDOWS


def set_current(*, prefs: Prefs | None = None, ui: UIStyle | None = None) -> None:
    """Compatibility helper: record a process fallback context.

    Values are stored as weak references so a closed window's context is never
    resurrected. Prefer :func:`bind_window`, which ``AppShell`` calls itself.
    """
    if prefs is not None:
        try:
            _FALLBACK["prefs"] = weakref.ref(prefs)
        except TypeError:
            _FALLBACK["prefs"] = prefs
    if ui is not None:
        try:
            _FALLBACK["ui"] = weakref.ref(ui)
        except TypeError:
            _FALLBACK["ui"] = ui


def _fallback(key: str) -> Any:
    ref = _FALLBACK.get(key)
    if ref is None:
        return None
    obj = ref() if callable(ref) else ref
    if obj is None:
        _FALLBACK.pop(key, None)
        return None
    return obj


def bind_window(window: QWidget, *, prefs: Prefs, ui: UIStyle,
                primary: bool = False) -> None:
    """Bind a context to a shell window; active-window lookup becomes per-window.

    ``primary=True`` (the default ``main`` window) also records the process
    fallback used when no bound window can be resolved.
    """
    windows = _windows()
    windows[window] = (prefs, ui)
    try:
        window_ref = weakref.ref(window)

        def _unbind(*_args: Any) -> None:
            bound = window_ref()
            if bound is not None:
                windows.pop(bound, None)

        window.destroyed.connect(_unbind)
    except (AttributeError, TypeError):
        pass
    if primary:
        set_current(prefs=prefs, ui=ui)


def _context_for_window(win: QWidget) -> tuple[Any, Any] | None:
    """Find the bound context for *win*, also matching embedded shells whose
    top-level window differs from the bound widget."""
    windows = _windows()
    try:
        if win in windows:
            return windows[win]
    except TypeError:
        return None
    for bound, context in list(windows.items()):
        try:
            if bound.window() is win or bound is win:
                return context
        except RuntimeError:
            continue
    # Dialogs/popups parented to a shell: walk the widget parent chain.
    parent = win.parentWidget()
    while parent is not None:
        try:
            if parent in windows:
                return windows[parent]
        except TypeError:
            break
        parent = parent.parentWidget()
    return None


def _candidate_windows() -> list[Any]:
    """Top-level windows that could own the current interaction, best first."""
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
    except (ImportError, RuntimeError) as exc:
        debug_exception("finding active shell windows", exc)
        return []
    if app is None:
        return []
    candidates: list[Any] = []

    def add(widget: Any) -> None:
        while widget is not None and widget not in candidates:
            candidates.append(widget)
            widget = widget.parentWidget()

    active = app.activeWindow()
    if active is not None:
        add(active)
    focus = app.focusWidget()
    if focus is not None:
        win = focus.window()
        if win is not None:
            add(win)
    return candidates


def _active_context() -> tuple[Any, Any] | None:
    for win in _candidate_windows():
        context = _context_for_window(win)
        if context is not None:
            return context
    return None


def current_ui() -> UIStyle | None:
    """UIStyle of the active shell window, else the primary window's, else None."""
    context = _active_context()
    if context is not None:
        return context[1]
    return _fallback("ui")


def current_prefs() -> Prefs | None:
    """Prefs of the active shell window, else the primary window's, else None."""
    context = _active_context()
    if context is not None:
        return context[0]
    return _fallback("prefs")


def clear_current() -> None:
    """Drop the fallback and every window binding (test isolation)."""
    _FALLBACK.clear()
    try:
        _windows().clear()
    except AttributeError as exc:
        debug_exception("clearing shell window bindings", exc)


def px(ui: UIStyle | None, value: float) -> int:
    return ui.s(value) if ui is not None else round(value)
