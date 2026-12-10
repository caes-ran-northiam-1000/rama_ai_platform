"""In-window toast notifications and a small notification event service."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from PySide6.QtCore import QEvent, QTimer, Signal, QObject
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

Severity = Literal["info", "success", "warning", "error"]


@dataclass(frozen=True)
class Notification:
    title: str
    message: str
    severity: Severity = "info"
    created_at: datetime = datetime.min.replace(tzinfo=timezone.utc)


class Toast(QFrame):
    dismissed = Signal()

    def __init__(self, notification: Notification, parent: QWidget) -> None:
        super().__init__(parent)
        self.notification = notification
        self.setObjectName("ramaToast")
        self.setProperty("severity", notification.severity)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        title = QLabel(notification.title or notification.severity.title(), self)
        title.setObjectName("toastTitle")
        message = QLabel(notification.message, self)
        message.setObjectName("toastMessage")
        message.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(message)
        self.setMaximumWidth(420)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self.adjustSize()

    def show_for(self, duration_ms: int = 4200) -> None:
        self.adjustSize()
        self.show()
        self._timer.start(max(500, duration_ms))

    def dismiss(self) -> None:
        self.hide()
        self.deleteLater()
        self.dismissed.emit()


class NotificationCenter(QObject):
    notification = Signal(object)

    def __init__(self, parent: QObject | None = None, *, history_limit: int = 200) -> None:
        super().__init__(parent)
        self.history: deque[Notification] = deque(maxlen=max(1, history_limit))
        self.enabled = True
        self._attached: set[int] = set()

    def send(self, title: str, message: str, severity: Severity = "info") -> Notification:
        if severity not in ("info", "success", "warning", "error"):
            raise ValueError(f"Unsupported notification severity: {severity!r}")
        item = Notification(title, message, severity, datetime.now(timezone.utc))
        self.history.append(item)
        self.notification.emit(item)
        return item

    def attach(self, parent: QWidget, *, duration_ms: int = 4200) -> None:
        """Render notifications as non-modal toasts in the bottom-right of parent."""
        marker = id(parent)
        if marker in self._attached:
            return
        self._attached.add(marker)
        toasts: list[Toast] = []

        def place_all() -> None:
            if not parent.isVisible():
                return
            y = parent.height() - 16
            for toast in reversed(tuple(toasts)):
                if not toast.isVisible():
                    continue
                toast.adjustSize()
                y -= toast.height()
                x = max(8, parent.width() - toast.width() - 20)
                toast.move(x, max(8, y))
                toast.raise_()
                y -= 8

        def display(item: Notification) -> None:
            if not self.enabled:
                return
            toast = Toast(item, parent)
            toasts.append(toast)
            toast.dismissed.connect(lambda target=toast: toasts.remove(target) if target in toasts else None)
            toast.dismissed.connect(place_all)
            parent.installEventFilter(_ToastPositionFilter(toast, place_all))
            toast.show_for(duration_ms)
            place_all()
        self.notification.connect(display)


class _ToastPositionFilter(QObject):
    def __init__(self, toast: Toast, reposition) -> None:
        super().__init__(toast)
        self.reposition = reposition

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show):
            self.reposition()
        return False
