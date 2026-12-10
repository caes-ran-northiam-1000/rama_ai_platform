"""Slash-command model and the floating suggestion popup."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QVBoxLayout, QWidget)

from .theme import Theme, css, current_theme

ROW_H = 34
MAX_ROWS = 6


@dataclass
class SlashCommand:
    name: str                                   # without the leading "/"
    description: str = ""
    callback: Optional[Callable[[str], None]] = None   # receives the args text
    takes_args: bool = False                    # True: insert "/name " and wait


class SlashPopup(QWidget):
    """Frameless, non-focus-stealing list shown above the composer card."""

    chosen = Signal(object)    # SlashCommand

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent, Qt.WindowType.ToolTip
                         | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._theme = current_theme()
        self._commands: list[SlashCommand] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._card = QFrame()
        self._card.setObjectName("SlashCard")
        outer.addWidget(self._card)
        inner = QVBoxLayout(self._card)
        inner.setContentsMargins(6, 6, 6, 6)

        self._list = QListWidget()
        self._list.setFrameShape(QFrame.Shape.NoFrame)
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.itemClicked.connect(
            lambda it: self.chosen.emit(it.data(Qt.ItemDataRole.UserRole)))
        inner.addWidget(self._list)
        self.apply_theme(self._theme)

    def set_commands(self, cmds: list[SlashCommand]) -> None:
        self._commands = list(cmds)
        self._list.clear()
        for c in cmds:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, c)
            item.setSizeHint(QSize(10, ROW_H))
            self._list.addItem(item)
            self._list.setItemWidget(item, self._row(c))
        if cmds:
            self._list.setCurrentRow(0)
        self._list.setFixedHeight(min(len(cmds), MAX_ROWS) * ROW_H + 4)
        self.adjustSize()

    def _row(self, c: SlashCommand) -> QWidget:
        w = QWidget()
        w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 0, 10, 0)
        name = QLabel(f"/{c.name}")
        desc = QLabel(c.description)
        t = self._theme
        name.setStyleSheet(f"color:{t.text};font-size:{t.small_size + 1}px;"
                           f"font-weight:600;background:transparent;")
        desc.setStyleSheet(f"color:{t.text_muted};font-size:{t.small_size}px;"
                           f"background:transparent;")
        lay.addWidget(name)
        lay.addWidget(desc, 1)
        return w

    def move_selection(self, delta: int) -> None:
        n = self._list.count()
        if n:
            self._list.setCurrentRow((self._list.currentRow() + delta) % n)

    def current_command(self) -> Optional[SlashCommand]:
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def show_above(self, anchor: QWidget) -> None:
        self.setFixedWidth(anchor.width())
        self.adjustSize()
        g = anchor.mapToGlobal(QPoint(0, 0))
        self.move(g.x(), g.y() - self.height() - 6)
        if not self.isVisible():
            self.show()

    def apply_theme(self, t: Theme) -> None:
        self._theme = t
        self._card.setStyleSheet(
            f"#SlashCard{{background:{t.card};border:1px solid {t.border};"
            f"border-radius:14px;}}")
        self._list.setStyleSheet(
            f"QListWidget{{background:transparent;border:none;outline:none;}}"
            f"QListWidget::item{{border-radius:8px;}}"
            f"QListWidget::item:selected{{background:{css(t.hover)};}}")
        # rebuild rows so label colours follow the theme
        if self._commands:
            cur = self._list.currentRow()
            self.set_commands(self._commands)
            self._list.setCurrentRow(max(cur, 0))
