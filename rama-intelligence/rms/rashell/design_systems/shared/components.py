"""Shared theme-reactive controls used by Material, Fluent and neutral surfaces."""
from __future__ import annotations

from enum import Enum
from typing import Any, Iterable

from PySide6.QtCore import Qt, Signal, QRectF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QFrame, QHBoxLayout, QLabel, QTableView, QToolButton, QVBoxLayout, QWidget,
)


class BadgeTone(Enum):
    NEUTRAL = "neutral"
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    DANGER = "danger"


class ThemeReactive:
    """Mixin for shared widgets: one scoped UIStyle subscription per instance."""
    def bind_theme(self, ui: Any, callback) -> None:
        self.ui = ui
        ui.watch(self, callback)


class StatusBadge(QLabel, ThemeReactive):
    def __init__(self, text: str, ui: Any, tone: BadgeTone = BadgeTone.NEUTRAL,
                 parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.tone = tone
        self.setObjectName("ramaStatusBadge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAccessibleName(f"{tone.value}: {text}")
        self.bind_theme(ui, self._apply_theme)

    def _apply_theme(self) -> None:
        c = self.ui.colors
        key = {BadgeTone.NEUTRAL: "muted", BadgeTone.INFO: "info",
               BadgeTone.SUCCESS: "success", BadgeTone.WARNING: "warning",
               BadgeTone.DANGER: "danger"}[self.tone]
        color = QColor(c.get(key, c["accent"]))
        rgba = f"rgba({color.red()},{color.green()},{color.blue()},28)"
        border = f"rgba({color.red()},{color.green()},{color.blue()},100)"
        self.setStyleSheet(
            f"QLabel#ramaStatusBadge {{ color:{color.name()}; background:{rgba};"
            f" border:1px solid {border}; border-radius:{self.ui.s(10)}px;"
            f" padding:{self.ui.s(3)}px {self.ui.s(9)}px; font-weight:600; }}"
        )


class SwitchControl(QCheckBox, ThemeReactive):
    """Accessible switch semantics on top of Qt's keyboard-operable checkbox."""
    def __init__(self, text: str, ui: Any, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("ramaSwitch")
        self.setAccessibleName(text or "Switch")
        self.bind_theme(ui, self._apply_theme)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(
            f"QCheckBox#ramaSwitch {{ color:{c['text']}; spacing:{s(10)}px; }}"
            f"QCheckBox#ramaSwitch::indicator {{ width:{s(38)}px; height:{s(22)}px;"
            f" border-radius:{s(11)}px; background:{c['border']}; }}"
            f"QCheckBox#ramaSwitch::indicator:checked {{ background:{c['accent']}; }}"
            f"QCheckBox#ramaSwitch::indicator:focus {{ border:2px solid {c['accent']}; }}"
        )


class SegmentedControl(QWidget, ThemeReactive):
    valueChanged = Signal(object)

    def __init__(self, options: Iterable[tuple[str, Any]], ui: Any,
                 value: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ramaSegmentedControl")
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[Any, QToolButton] = {}
        layout = QHBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        entries = list(options)
        if not entries:
            raise ValueError("SegmentedControl requires at least one option")
        for label, item_value in entries:
            button = QToolButton(self)
            button.setText(label)
            button.setCheckable(True)
            button.setAccessibleName(label)
            self._group.addButton(button)
            self._buttons[item_value] = button
            layout.addWidget(button)
            button.clicked.connect(lambda _checked=False, v=item_value: self._select(v, emit=True))
        initial = value if value in self._buttons else entries[0][1]
        self._value = initial
        self._buttons[initial].setChecked(True)
        self.bind_theme(ui, self._apply_theme)

    @property
    def value(self) -> Any:
        return self._value

    def set_value(self, value: Any, *, emit: bool = False) -> None:
        if value not in self._buttons:
            raise ValueError(f"Unknown segmented value: {value!r}")
        self._select(value, emit=emit)

    def _select(self, value: Any, *, emit: bool) -> None:
        changed = value != self._value
        self._value = value
        self._buttons[value].setChecked(True)
        self._apply_theme()
        if changed and emit:
            self.valueChanged.emit(value)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self._layout.setSpacing(s(2))
        for value, button in self._buttons.items():
            selected = value == self._value
            bg = c["accent"] if selected else c["card"]
            fg = c["accent_text"] if selected else c["text"]
            button.setStyleSheet(
                f"QToolButton {{ color:{fg}; background:{bg}; border:1px solid {c['border']};"
                f" border-radius:{s(8)}px; padding:{s(7)}px {s(12)}px; }}"
                f"QToolButton:focus {{ border:2px solid {c['accent']}; }}"
            )


class ProgressRing(QWidget, ThemeReactive):
    """A lightweight determinate ring; set value=None for an indeterminate visual."""
    def __init__(self, ui: Any, value: float | None = 0, *, size: int = 36,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._value = value
        self._size = size
        self.setAccessibleName("Progress indicator" if value is None else f"Progress {value:.0f}%")
        self.bind_theme(ui, self._apply_theme)

    def _apply_theme(self) -> None:
        self.setFixedSize(self.ui.s(self._size), self.ui.s(self._size))
        self.update()

    def set_value(self, value: float | None) -> None:
        if value is not None and not 0 <= value <= 100:
            raise ValueError("Progress value must be between 0 and 100")
        self._value = value
        self.setAccessibleName("Progress indicator" if value is None else f"Progress {value:.0f}%")
        self.update()

    def paintEvent(self, _event) -> None:
        s, c = self.ui.s, self.ui.colors
        rect = QRectF(s(3), s(3), self.width() - s(6), self.height() - s(6))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(c["border"]), s(3), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(rect, 0, 360 * 16)
        pen.setColor(QColor(c["accent"]))
        painter.setPen(pen)
        span = 270 * 16 if self._value is None else round(360 * 16 * self._value / 100)
        painter.drawArc(rect, 90 * 16, -span)
        painter.end()


class EmptyState(QFrame, ThemeReactive):
    def __init__(self, title: str, description: str, ui: Any,
                 action_text: str = "", action_callback=None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ramaEmptyState")
        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(ui.s(24), ui.s(24), ui.s(24), ui.s(24))
        heading = QLabel(title, self)
        heading.setObjectName("emptyStateTitle")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body = QLabel(description, self)
        body.setObjectName("emptyStateDescription")
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(heading)
        layout.addWidget(body)
        if action_text:
            button = QToolButton(self)
            button.setText(action_text)
            button.clicked.connect(lambda _checked=False: action_callback() if action_callback else None)
            button.setAccessibleName(action_text)
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)
        self.bind_theme(ui, self._apply_theme)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self._layout.setContentsMargins(s(24), s(24), s(24), s(24))
        self.setStyleSheet(f"QFrame#ramaEmptyState {{ background:{c['card']}; border:1px dashed {c['border']}; border-radius:{s(14)}px; }}")


class DataTable(QTableView, ThemeReactive):
    """Accessible table wrapper with sensible defaults and theme-reactive grid styling."""
    def __init__(self, ui: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ramaDataTable")
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.setSortingEnabled(True)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        self.horizontalHeader().setStretchLastSection(True)
        self.setAccessibleName("Data table")
        self.bind_theme(ui, self._apply_theme)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(
            f"QTableView#ramaDataTable {{ color:{c['text']}; background:{c['card']};"
            f" alternate-background-color:{c['window']}; gridline-color:{c['border']};"
            f" selection-background-color:{c['accent']}; selection-color:{c['accent_text']};"
            f" border:1px solid {c['border']}; border-radius:{s(8)}px; }}"
        )


class InfoBar(QFrame, ThemeReactive):
    def __init__(self, message: str, ui: Any, tone: BadgeTone = BadgeTone.INFO,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tone = tone
        self.setObjectName("ramaInfoBar")
        layout = QHBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(ui.s(12), ui.s(8), ui.s(12), ui.s(8))
        self.label = QLabel(message, self)
        self.label.setWordWrap(True)
        self.label.setAccessibleName(message)
        layout.addWidget(self.label)
        self.bind_theme(ui, self._apply_theme)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        role = {BadgeTone.NEUTRAL: "muted", BadgeTone.INFO: "info", BadgeTone.SUCCESS: "success",
                BadgeTone.WARNING: "warning", BadgeTone.DANGER: "danger"}[self.tone]
        color = QColor(c.get(role, c["accent"]))
        wash = f"rgba({color.red()},{color.green()},{color.blue()},22)"
        self._layout.setContentsMargins(s(12), s(8), s(12), s(8))
        self.setStyleSheet(f"QFrame#ramaInfoBar {{ color:{c['text']}; background:{wash}; border-left:3px solid {color.name()}; border-radius:{s(6)}px; }}")


class CheckboxControl(QCheckBox, ThemeReactive):
    """Keyboard-native checkbox with an explicit focus indicator and theme binding."""
    def __init__(self, text: str, ui: Any, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setAccessibleName(text or "Checkbox")
        self.bind_theme(ui, self._apply_theme)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(
            f"QCheckBox {{ color:{c['text']}; spacing:{s(8)}px; }}"
            f"QCheckBox::indicator {{ width:{s(18)}px; height:{s(18)}px;"
            f" border:1px solid {c['border']}; border-radius:{s(4)}px; background:{c['card']}; }}"
            f"QCheckBox::indicator:checked {{ background:{c['accent']}; border-color:{c['accent']}; }}"
            f"QCheckBox:focus {{ outline:2px solid {c['accent']}; }}"
        )


class ListItem(QFrame, ThemeReactive):
    """Reusable two-line list row with optional leading and trailing widgets."""
    clicked = Signal()

    def __init__(self, title: str, ui: Any, subtitle: str = "", *,
                 leading: QWidget | None = None, trailing: QWidget | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ramaListItem")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)
        row = QHBoxLayout(self)
        self._row_layout = row
        row.setContentsMargins(ui.s(12), ui.s(9), ui.s(12), ui.s(9))
        row.setSpacing(ui.s(10))
        if leading is not None:
            row.addWidget(leading)
        text_col = QVBoxLayout()
        text_col.setSpacing(ui.s(2))
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("listItemTitle")
        text_col.addWidget(self.title_label)
        if subtitle:
            self.subtitle_label = QLabel(subtitle, self)
            self.subtitle_label.setObjectName("listItemSubtitle")
            self.subtitle_label.setWordWrap(True)
            text_col.addWidget(self.subtitle_label)
        row.addLayout(text_col, 1)
        if trailing is not None:
            row.addWidget(trailing)
        self.bind_theme(ui, self._apply_theme)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self._row_layout.setContentsMargins(s(12), s(9), s(12), s(9))
        self._row_layout.setSpacing(s(10))
        self.setStyleSheet(
            f"QFrame#ramaListItem {{ color:{c['text']}; background:{c['card']};"
            f" border:1px solid {c['border']}; border-radius:{s(8)}px; }}"
            f"QFrame#ramaListItem:focus {{ border:2px solid {c['accent']}; }}"
        )

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


from PySide6.QtWidgets import QDialog, QDialogButtonBox


class ThemedDialog(QDialog, ThemeReactive):
    """Accessible themed dialog with an owned content slot and standard buttons."""
    def __init__(self, title: str, ui: Any, content: QWidget | None = None, *,
                 buttons: QDialogButtonBox.StandardButton = QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setAccessibleName(title)
        self.setObjectName("ramaThemedDialog")
        root = QVBoxLayout(self)
        self._root_layout = root
        root.setContentsMargins(ui.s(20), ui.s(18), ui.s(20), ui.s(16))
        self.heading = QLabel(title, self)
        self.heading.setObjectName("dialogHeading")
        root.addWidget(self.heading)
        if content is not None:
            root.addWidget(content, 1)
        self.button_box = QDialogButtonBox(buttons, self)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        root.addWidget(self.button_box)
        self.bind_theme(ui, self._apply_theme)

    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self._root_layout.setContentsMargins(s(20), s(18), s(20), s(16))
        self.setStyleSheet(
            f"QDialog#ramaThemedDialog {{ color:{c['text']}; background:{c['window']}; }}"
            f"QLabel#dialogHeading {{ color:{c['text']}; font-size:{s(18)}px; font-weight:600; }}"
        )
