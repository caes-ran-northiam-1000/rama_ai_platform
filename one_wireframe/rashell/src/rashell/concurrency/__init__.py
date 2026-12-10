"""Small Qt thread-pool adapter that reports results and failures."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from rashell.diagnostics import debug_exception


class TaskSignals(QObject):
    succeeded = Signal(object)
    failed = Signal(object)
    finished = Signal()


class Task(QRunnable):
    def __init__(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self.function = function
        self.args = args
        self.kwargs = kwargs
        self.signals = TaskSignals()

    def run(self) -> None:
        try:
            self.signals.succeeded.emit(self.function(*self.args, **self.kwargs))
        except Exception as exc:
            debug_exception("background task", exc)
            self.signals.failed.emit(exc)
        finally:
            self.signals.finished.emit()


def submit(
    function: Callable[..., Any],
    *args: Any,
    pool: QThreadPool | None = None,
    **kwargs: Any,
) -> TaskSignals:
    """Run a callable in a Qt thread pool and return signals for its outcome."""
    task = Task(function, *args, **kwargs)
    (pool or QThreadPool.globalInstance()).start(task)
    return task.signals


__all__ = ["Task", "TaskSignals", "submit"]
