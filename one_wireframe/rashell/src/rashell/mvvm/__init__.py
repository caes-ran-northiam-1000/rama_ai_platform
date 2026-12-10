"""Minimal QObject base for notifying Qt views about model changes."""
from PySide6.QtCore import QObject, Signal


class ViewModel(QObject):
    property_changed = Signal(str)

    def notify_property_changed(self, name: str) -> None:
        if not name:
            raise ValueError("Property name must not be empty")
        self.property_changed.emit(name)


__all__ = ["ViewModel"]
