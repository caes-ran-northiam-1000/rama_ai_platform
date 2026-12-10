"""Ctrl+K command palette."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDialog, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget


class CommandPalette(QDialog):
    def __init__(self, parent: QWidget, commands: list[tuple[str, str, Callable[[], None]]]):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.commands = commands
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Type a command…  layout · filter · theme · export · pause")
        self.edit.textChanged.connect(self._filter)
        self.edit.installEventFilter(self)
        self.edit.returnPressed.connect(self._run)
        self.list = QListWidget()
        self.list.itemActivated.connect(lambda _i: self._run())
        lay.addWidget(self.edit)
        lay.addWidget(self.list)
        self.setFixedSize(520, 380)
        self._filter("")

    def _filter(self, text: str) -> None:
        words = text.lower().split()
        self.list.clear()
        for label, hint, fn in self.commands:
            if all(w in label.lower() for w in words):
                it = QListWidgetItem(f"{label}        {hint}" if hint else label)
                it.setData(Qt.ItemDataRole.UserRole, fn)
                self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _run(self) -> None:
        it = self.list.currentItem()
        if not it:
            return
        fn = it.data(Qt.ItemDataRole.UserRole)
        self.accept()
        fn()

    def eventFilter(self, obj, ev):  # noqa: N802
        if obj is self.edit and ev.type() == QEvent.Type.KeyPress:
            k = ev.key()
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                row = self.list.currentRow() + (1 if k == Qt.Key.Key_Down else -1)
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, row)))
                return True
        return super().eventFilter(obj, ev)

    def popup(self) -> None:
        p = self.parentWidget().window()
        g = p.geometry()
        self.move(g.x() + (g.width() - self.width()) // 2, g.y() + 90)
        self.edit.clear()
        self.show()
        self.edit.setFocus()
