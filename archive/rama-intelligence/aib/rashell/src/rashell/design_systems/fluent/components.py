"""Fluent 2 extensions over the shared, accessible component primitives."""
from __future__ import annotations
from PySide6.QtGui import QColor
from ..shared.components import (
    BadgeTone, DataTable, EmptyState, InfoBar, ProgressRing, SegmentedControl,
    StatusBadge, SwitchControl, CheckboxControl, ListItem, ThemedDialog,
)

class FluentSwitch(SwitchControl):
    pass

class FluentBadge(StatusBadge):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        role = {BadgeTone.NEUTRAL: "muted", BadgeTone.INFO: "info", BadgeTone.SUCCESS: "success",
                BadgeTone.WARNING: "warning", BadgeTone.DANGER: "danger"}[self.tone]
        color = QColor(c.get(role, c["accent"]))
        self.setStyleSheet(f"QLabel#ramaStatusBadge {{ color:{color.name()}; background:rgba({color.red()},{color.green()},{color.blue()},18); border:1px solid {c['border']}; border-radius:{s(5)}px; padding:{s(3)}px {s(9)}px; font-weight:600; }}")

class FluentProgressRing(ProgressRing):
    pass

class FluentSegmentedControl(SegmentedControl):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        for value, button in self._buttons.items():
            selected = value == self._value
            bg, fg = (c["accent"], c["accent_text"]) if selected else (c["card"], c["text"])
            button.setStyleSheet(f"QToolButton {{ color:{fg}; background:{bg}; border:1px solid {c['border']}; border-radius:{s(5)}px; padding:{s(7)}px {s(12)}px; }} QToolButton:focus {{ border:2px solid {c['accent']}; }}")

class FluentEmptyState(EmptyState):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(f"QFrame#ramaEmptyState {{ background:{c['card']}; border:1px solid {c['border']}; border-radius:{s(6)}px; }}")

class FluentDataTable(DataTable):
    pass

class FluentInfoBar(InfoBar):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        role = {BadgeTone.NEUTRAL: "muted", BadgeTone.INFO: "info", BadgeTone.SUCCESS: "success",
                BadgeTone.WARNING: "warning", BadgeTone.DANGER: "danger"}[self.tone]
        color = QColor(c.get(role, c["accent"]))
        wash = f"rgba({color.red()},{color.green()},{color.blue()},20)"
        self.setStyleSheet(f"QFrame#ramaInfoBar {{ color:{c['text']}; background:{wash}; border-left:3px solid {color.name()}; border-radius:{s(5)}px; }}")

class FluentCheckbox(CheckboxControl):
    pass

class FluentListItem(ListItem):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(f"QFrame#ramaListItem {{ color:{c['text']}; background:{c['card']}; border:1px solid {c['border']}; border-radius:{s(5)}px; }} QFrame#ramaListItem:focus {{ border:2px solid {c['accent']}; }}")

class FluentDialog(ThemedDialog):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(f"QDialog#ramaThemedDialog {{ color:{c['text']}; background:{c['window']}; border:1px solid {c['border']}; border-radius:{s(8)}px; }} QLabel#dialogHeading {{ color:{c['text']}; font-size:{s(18)}px; font-weight:600; }}")

__all__ = ["BadgeTone", "FluentSwitch", "FluentBadge", "FluentProgressRing",
           "FluentSegmentedControl", "FluentEmptyState", "FluentDataTable", "FluentInfoBar",
           "FluentCheckbox", "FluentListItem", "FluentDialog"]

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QToolButton, QVBoxLayout, QWidget


class FluentTextField(QLineEdit):
    """Fluent text input with a scoped theme subscription and accessible name."""
    def __init__(self, ui, placeholder: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = ui
        self.setPlaceholderText(placeholder)
        self.setAccessibleName(placeholder or "Text field")
        self.ui.watch(self, self._apply_theme)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(
            f"QLineEdit {{ color:{c['text']}; background:{c['input']}; border:1px solid {c['border']};"
            f" border-radius:{s(5)}px; padding:{s(8)}px {s(10)}px; selection-background-color:{c['accent']}; }}"
            f"QLineEdit:focus {{ border:2px solid {c['accent']}; }}"
        )


class FluentNavigationView(QFrame):
    """Compact keyboard-operable navigation list for Fluent-style application pages."""
    currentChanged = Signal(str)

    def __init__(self, ui, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = ui
        self.setObjectName("fluentNavigationView")
        self.setAccessibleName("Application navigation")
        self._items: dict[str, QToolButton] = {}
        self._callbacks: dict[str, object] = {}
        self._current = ""
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(ui.s(6), ui.s(6), ui.s(6), ui.s(6))
        self._layout.setSpacing(ui.s(3))
        self.ui.watch(self, self._apply_theme)

    def add_item(self, key: str, title: str, callback, *, icon: str = "") -> QToolButton:
        if not key or key in self._items:
            raise ValueError(f"Navigation key must be unique and non-empty: {key!r}")
        button = QToolButton(self)
        button.setText(f"{icon}  {title}" if icon else title)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if icon else Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setCheckable(True)
        button.setAccessibleName(title)
        button.clicked.connect(lambda _checked=False, item=key: self.set_current(item, invoke=True))
        self._layout.addWidget(button)
        self._items[key] = button
        self._callbacks[key] = callback
        if not self._current:
            self.set_current(key)
        self._apply_theme()
        return button

    def set_current(self, key: str, *, invoke: bool = False) -> None:
        if key not in self._items:
            raise KeyError(f"Unknown navigation key {key!r}; available: {', '.join(self._items)}")
        changed = key != self._current
        self._current = key
        for item_key, button in self._items.items():
            button.setChecked(item_key == key)
        self._apply_theme()
        if changed:
            self.currentChanged.emit(key)
        if invoke:
            callback = self._callbacks.get(key)
            if callable(callback):
                callback()

    @property
    def current(self) -> str:
        return self._current

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self._layout.setContentsMargins(s(6), s(6), s(6), s(6))
        self._layout.setSpacing(s(3))
        self.setStyleSheet(f"QFrame#fluentNavigationView {{ background:{c['sidebar']}; border:1px solid {c['border']}; border-radius:{s(8)}px; }}")
        for key, button in self._items.items():
            selected = key == self._current
            bg = c["accent"] if selected else "transparent"
            fg = c["accent_text"] if selected else c["text"]
            button.setStyleSheet(f"QToolButton {{ text-align:left; color:{fg}; background:{bg}; border:0; border-radius:{s(5)}px; padding:{s(9)}px {s(12)}px; }} QToolButton:focus {{ border:2px solid {c['accent']}; }}")


class FluentCommandBar(QFrame):
    """Horizontal row of keyboard-accessible contextual actions."""
    def __init__(self, ui, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = ui
        self.setObjectName("fluentCommandBar")
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(ui.s(6), ui.s(4), ui.s(6), ui.s(4))
        self._layout.setSpacing(ui.s(4))
        self.ui.watch(self, self._apply_theme)

    def add_action(self, title: str, callback, *, tooltip: str = "") -> QToolButton:
        button = QToolButton(self)
        button.setText(title)
        button.setAccessibleName(tooltip or title)
        if tooltip:
            button.setToolTip(tooltip)
        button.clicked.connect(lambda _checked=False: callback())
        self._layout.addWidget(button)
        self._apply_theme()
        return button

    def add_stretch(self) -> None:
        self._layout.addStretch(1)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self._layout.setContentsMargins(s(6), s(4), s(6), s(4))
        self._layout.setSpacing(s(4))
        self.setStyleSheet(f"QFrame#fluentCommandBar {{ background:{c['card']}; border-bottom:1px solid {c['border']}; }} QToolButton {{ color:{c['text']}; background:transparent; border:0; border-radius:{s(4)}px; padding:{s(6)}px {s(10)}px; }} QToolButton:hover {{ background:{c['hover']}; }} QToolButton:focus {{ border:2px solid {c['accent']}; }}")

__all__ += ["FluentTextField", "FluentNavigationView", "FluentCommandBar"]
