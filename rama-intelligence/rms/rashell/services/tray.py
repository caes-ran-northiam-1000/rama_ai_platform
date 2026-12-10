"""Optional system-tray integration with graceful platform fallback."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget


class TrayService:
    def __init__(self, window: QWidget, *, icon: QIcon | None = None,
                 app_name: str = "Rama Shell") -> None:
        self.window = window
        self.tray: QSystemTrayIcon | None = None
        self.menu = QMenu(window)
        self._actions: dict[str, QAction] = {}
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(icon or window.windowIcon(), window)
            self.tray.setToolTip(app_name)
            self.tray.setContextMenu(self.menu)
            self.tray.activated.connect(self._activated)

    @property
    def available(self) -> bool:
        return self.tray is not None

    def add_action(self, action_id: str, title: str, callback: Callable[[], None]) -> QAction:
        if action_id in self._actions:
            raise ValueError(f"Tray action already registered: {action_id}")
        action = QAction(title, self.menu)
        action.triggered.connect(lambda _checked=False: callback())
        self.menu.addAction(action)
        self._actions[action_id] = action
        return action

    def add_separator(self) -> None:
        self.menu.addSeparator()

    def show(self) -> bool:
        if self.tray is None:
            return False
        self.tray.show()
        return True

    def hide(self) -> None:
        if self.tray is not None:
            self.tray.hide()

    def show_message(self, title: str, message: str, milliseconds: int = 4000) -> bool:
        if self.tray is None:
            return False
        self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, milliseconds)
        return True

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.window.showNormal()
            self.window.raise_()
            self.window.activateWindow()
