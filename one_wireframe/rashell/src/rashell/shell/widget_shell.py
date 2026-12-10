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

from PySide6.QtWidgets import QWidget

from rashell.core.constants import HOME
from rashell.shell.main_window import AppShell as Shell


class WidgetShell(Shell):
    """Shell frame driven by a ``PAGES`` mapping instead of demo content.

    Mapping keys are page route keys. Values may be widgets or zero-argument
    factories; factories are evaluated once, the first time a page is requested.
    """

    PAGES: dict[str, Callable[[], QWidget] | QWidget] = {}
    TABS: tuple[str, ...] = ()

    def on_ready(self) -> None:
        configured_tabs = type(self).__dict__.get("workspace_tabs")
        if configured_tabs is None:
            names = self.TABS or tuple(self.PAGES)
            if names:
                self.workspace_tabs = tuple((name, name.replace("_", " ").title()) for name in names)
        for key, page in self.PAGES.items():
            if key in self._pages:
                widget = page if isinstance(page, QWidget) else page()
                self.add_page(key, widget)
            elif isinstance(page, QWidget):
                self.add_page(key, page)
            else:
                self._lazy[key] = (page, key.replace("_", " ").title())
        if self.workspace_tabs:
            self.add_workspace_tabs(self.workspace_tabs, self.open_workspace, selected=HOME)
        if hasattr(self, "drawer_list"):
            self._fill_drawer()

    def open_workspace(self, key: str) -> None:
        if key in self.PAGES or key in self._pages or key in self._lazy:
            self.show_page(key)
        else:
            self.show_page(HOME)

    def show_page(self, key: str, *, _record: bool = True) -> None:
        super().show_page(key, _record=_record)

    # -- optional overrides ---------------------------------------------------
    # def _drawer_pinned_entries(self): ...   # [(label, tab_index)]
    # def _drawer_recent_entries(self): ...   # [label]
    # def _inspector_entries(self): ...       # [(label, subtitle)]
    def app_widget(self, tab: str) -> QWidget | None:
        """Return the registered page widget, creating it once if necessary."""
        if tab in self._pages:
            return self._pages[tab][0]
        if tab not in self.PAGES:
            return None
        page = self.PAGES[tab]
        widget = page if isinstance(page, QWidget) else page()
        self.add_page(tab, widget)
        return self._pages[tab][0]
