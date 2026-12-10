"""The workspace rail row (a plain toolbar under the native title bar)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame


class TitleBar(QFrame):
    """Top rail row. It only drags/zooms the window when it IS the title bar
    (custom frameless window or macOS unified title bar); otherwise the native
    title bar above it does that and this row behaves like any toolbar."""

    def __init__(self, draggable: bool):
        super().__init__()
        self.setObjectName("titleBar")
        self._draggable = draggable

    def mousePressEvent(self, event) -> None:
        if self._draggable and event.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None:
                handle.startSystemMove()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if self._draggable and event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            win.showNormal() if win.isMaximized() else win.showMaximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
