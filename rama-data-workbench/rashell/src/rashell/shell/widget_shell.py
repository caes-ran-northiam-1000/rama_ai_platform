"""WidgetShell — adopt the full Rashell frame around an existing app.

Subclass it, declare ``PAGES`` (tab label -> widget or zero-arg callable
returning a widget), and the app gets the TFCC-style frame for free:
frameless translucent window, traffic lights, top Railing tab switcher,
monolist drawer, inspector panel and per-tab pages.

    class MyApp(WidgetShell):
        TABS = ["Dashboard", "Logs", "Settings"]
        PAGES = {"Dashboard": lambda: DashboardWidget(),
                 "Logs": LogsWidget}

        def __init__(self, *a, **kw):
            super().__init__()
            ...app setup...

Run it like any Qt app: ``QApplication(sys.argv); win = MyApp(); win.show()``.
For apps built on ``QMainWindow`` content, return the content widget (or a
widget containing it) from each page factory.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import QWidget

from rashell.shell.main_window import AppShell as Shell


class WidgetShell(Shell):
    """Shell frame driven by a ``PAGES`` mapping instead of demo content."""

    PAGES: dict[str, "Callable[[], QWidget] | QWidget"] = {}

    def _page_for(self, tab: str) -> QWidget:
        factory = self.PAGES.get(tab)
        if factory is None:
            return super()._v4_page(tab)
        if isinstance(factory, QWidget):
            return factory
        try:
            return factory()
        except TypeError:
            return factory(self)

    def _v4_page(self, tab):  # noqa: D401 - Shell hook
        return self._page_for(tab)

    # -- optional overrides ---------------------------------------------------
    # def _drawer_pinned_entries(self): ...   # [(label, tab_index)]
    # def _drawer_recent_entries(self): ...   # [label]
    # def _inspector_entries(self): ...       # [(label, subtitle)]
    def app_widget(self, tab: str) -> QWidget | None:
        """Return the live widget for a tab (for app-side lookups)."""
        w = self._page_for(tab)
        return w if isinstance(w, QWidget) else None
