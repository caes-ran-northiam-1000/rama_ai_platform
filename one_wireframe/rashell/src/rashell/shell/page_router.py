"""Page registration, lazy creation, and stacked-widget lifetime management."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QStackedWidget, QWidget


PageFactory = Callable[[], QWidget]
PageEntry = tuple[QWidget, str]


class PageRouter:
    """Own route definitions and the widget stack backing those routes."""

    def __init__(self, stack: QStackedWidget) -> None:
        self.stack = stack
        self.pages: dict[str, PageEntry] = {}
        self.lazy: dict[str, tuple[PageFactory, str]] = {}

    def add_page(self, key: str, widget: QWidget, title: str) -> tuple[PageEntry | None, bool]:
        """Register or replace a page; return its previous entry and identity status."""
        widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.lazy.pop(key, None)
        old = self.pages.get(key)
        if old is not None and old[0] is widget:
            self.pages[key] = (widget, title)
            return old, True
        self.pages[key] = (widget, title)
        self.stack.addWidget(widget)
        if old is not None:
            self.stack.removeWidget(old[0])
            old[0].deleteLater()
        return old, False

    def add_lazy(self, key: str, factory: PageFactory, title: str) -> None:
        """Register a factory that is evaluated the first time its route opens."""
        self.lazy[key] = (factory, title)

    def resolve(self, key: str) -> PageEntry:
        """Return a page entry, building its lazy widget once if necessary."""
        entry = self.pages.get(key)
        if entry is not None:
            return entry
        factory, title = self.lazy.pop(key)
        self.add_page(key, factory(), title)
        return self.pages[key]

    def set_title(self, key: str, title: str) -> None:
        if key in self.lazy:
            self.lazy[key] = (self.lazy[key][0], title)
        else:
            widget, _old_title = self.pages[key]
            self.pages[key] = (widget, title)

    def remove(self, key: str) -> QWidget | None:
        """Remove a route and its stacked widget, returning the widget if built."""
        self.lazy.pop(key, None)
        entry = self.pages.pop(key, None)
        if entry is None:
            return None
        widget, _title = entry
        self.stack.removeWidget(widget)
        widget.deleteLater()
        return widget
