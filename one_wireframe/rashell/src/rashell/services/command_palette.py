"""Keyboard-first command palette backed by the shared ActionRegistry."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QVBoxLayout, QWidget,
)

from ..i18n import tr
from .actions import ActionRegistry


def action_id_rank(action_id: str, rank: dict[str, int]) -> int:
    return rank.get(action_id, 10_000)


class CommandPalette(QDialog):
    """Search and invoke registered actions with Ctrl+K / a caller-owned shortcut."""

    def __init__(self, registry: ActionRegistry, parent: QWidget | None = None, prefs=None) -> None:
        super().__init__(parent)
        self.registry = registry
        self.prefs = prefs
        self.setObjectName("commandPalette")
        self.setWindowTitle(tr("Command Palette"))
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(tr("Search commands…"))
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName(tr("Search commands"))
        layout.addWidget(self.search)
        self.results = QListWidget(self)
        self.results.setObjectName("commandResults")
        self.results.setAccessibleName(tr("Available commands"))
        layout.addWidget(self.results)
        self.hint = QLabel(tr("↑ ↓ to navigate · Enter to run · Esc to close"), self)
        self.hint.setObjectName("commandHint")
        layout.addWidget(self.hint)
        self.search.textChanged.connect(self._populate)
        self.search.returnPressed.connect(self._invoke_current)
        self.results.itemActivated.connect(lambda _item: self._invoke_current())
        self._populate("")

    def open(self) -> None:
        self._populate(self.search.text())
        self.show()
        self.raise_()
        self.activateWindow()
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def _populate(self, query: str) -> None:
        needle = query.casefold().strip()
        self.results.clear()
        matches = []
        enabled = list(self.registry.enabled())
        if not needle and self.prefs is not None:
            recent = self.prefs["command_palette_recent"]
            rank = {action_id: index for index, action_id in enumerate(reversed(recent))}
            enabled.sort(key=lambda info: (action_id_rank(info.id, rank), info.title.casefold()))
        for info in enabled:
            haystack = " ".join((info.title, info.category, info.description, info.shortcut)).casefold()
            if not needle or needle in haystack:
                matches.append(info)
        for info in matches:
            suffix = f"   {info.shortcut}" if info.shortcut else ""
            item = QListWidgetItem(f"{info.title}{suffix}")
            item.setData(Qt.ItemDataRole.UserRole, info.id)
            item.setToolTip(" · ".join(x for x in (info.category, info.description) if x))
            self.results.addItem(item)
        if self.results.count():
            self.results.setCurrentRow(0)

    def _invoke_current(self) -> None:
        item = self.results.currentItem()
        if item is None:
            return
        action_id = item.data(Qt.ItemDataRole.UserRole)
        try:
            action = self.registry.get(action_id)
        except KeyError:
            self._populate(self.search.text())
            return
        if action.isEnabled():
            action.trigger()
            if self.prefs is not None:
                recent = list(self.prefs["command_palette_recent"])
                recent = [item for item in recent if item != action_id]
                recent.append(action_id)
                self.prefs.set("command_palette_recent", recent[-20:])
            self.accept()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.results.count():
            delta = -1 if event.key() == Qt.Key.Key_Up else 1
            row = (self.results.currentRow() + delta) % self.results.count()
            self.results.setCurrentRow(row)
            event.accept()
            return
        super().keyPressEvent(event)
