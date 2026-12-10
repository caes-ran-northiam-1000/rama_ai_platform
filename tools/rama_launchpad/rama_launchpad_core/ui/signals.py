"""Signal and animation clock infrastructure for Rama Launchpad."""
from __future__ import annotations
import time

try:
    from PySide6.QtCore import QObject, QTimer, Signal

    class _Clock:
        """Shared animation clock (one timer drives every pulse)."""
        def __init__(self) -> None:
            self._t0 = time.monotonic()
            self._subs: list = []
            self._timer = QTimer()
            self._timer.setInterval(33)
            self._timer.timeout.connect(self._emit)
            self._timer.start()

        @property
        def phase(self) -> float:
            return ((time.monotonic() - self._t0) % 1.8) / 1.8

        def connect(self, fn) -> None:
            self._subs.append(fn)

        def _emit(self) -> None:
            # Snapshot subscribers: paint callbacks must never mutate the list.
            for fn in tuple(self._subs):
                try: fn()
                except Exception: pass


    _CLOCK: _Clock | None = None
    ANIMATIONS = True


    def _clock() -> _Clock:
        """Get or create the shared clock instance."""
        global _CLOCK
        if _CLOCK is None:
            _CLOCK = _Clock()
            if not ANIMATIONS:
                _CLOCK._timer.stop()
        return _CLOCK


    def set_animations(on: bool) -> None:
        """Run or pause the shared 30 fps clock (idle windows cost no repaints)."""
        global ANIMATIONS
        ANIMATIONS = bool(on)
        timer = _clock()._timer
        timer.start() if on else timer.stop()


    class _Bus(QObject):
        """Worker → UI hand-off: workers emit, the main thread receives."""
        snap = Signal(object)
        toast = Signal(str, str)
        poke = Signal()
except ImportError:
    # Provide stubs for non-Qt environments
    class _Clock:
        def __init__(self) -> None:
            self._t0 = time.monotonic()
            self._subs: list = []

        @property
        def phase(self) -> float:
            return ((time.monotonic() - self._t0) % 1.8) / 1.8

        def connect(self, fn) -> None:
            self._subs.append(fn)

        def _emit(self) -> None:
            for fn in tuple(self._subs):
                try: fn()
                except Exception: pass

    _CLOCK: _Clock | None = None

    def _clock() -> _Clock:
        global _CLOCK
        if _CLOCK is None:
            _CLOCK = _Clock()
        return _CLOCK

    class _Bus:
        snap = None
        toast = None
        poke = None
