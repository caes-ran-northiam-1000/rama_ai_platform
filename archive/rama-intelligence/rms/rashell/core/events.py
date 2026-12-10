"""Small, owner-aware event bus for shell and application-level events."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal


class EventBus(QObject):
    """Publish named events without coupling pages to one another.

    Subscribers receive ``callback(payload)``. Pass an owner QObject to make
    the subscription automatically disconnect when that owner is destroyed.
    """

    published = Signal(str, object)

    def subscribe(
        self, topic: str, callback: Callable[[Any], None], owner: QObject | None = None
    ) -> Callable[[], None]:
        if not topic or not callable(callback):
            raise ValueError("An event topic and callable subscriber are required")

        def dispatch(name: str, payload: Any) -> None:
            if name == topic:
                callback(payload)

        connection = self.published.connect(dispatch)
        state = {"connected": True}

        def disconnect() -> None:
            if state["connected"]:
                state["connected"] = False
                try:
                    import warnings
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", RuntimeWarning)
                        QObject.disconnect(connection)
                except (RuntimeError, TypeError):
                    pass

        if owner is not None:
            owner.destroyed.connect(lambda *_args: disconnect())
        return disconnect

    def publish(self, topic: str, payload: Any = None) -> None:
        if not topic:
            raise ValueError("Event topic must be non-empty")
        self.published.emit(topic, payload)
