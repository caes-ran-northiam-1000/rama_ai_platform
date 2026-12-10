"""Utility functions for Rama Launchpad UI."""
from __future__ import annotations
import os
import shutil
import time
from pathlib import Path


def _find_executable(name: str) -> str:
    """Find an executable on the system PATH or common locations."""
    found = shutil.which(name)
    if found:
        return found
    for candidate in (Path("/opt/homebrew/bin") / name, Path("/usr/local/bin") / name):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return name


def _fmt_dur(s: float) -> str:
    """Format a duration in seconds to a human-readable string."""
    s = int(s)
    if s < 60: return f"{s}s"
    if s < 3600: return f"{s // 60}m {s % 60:02d}s"
    return f"{s // 3600}h {s % 3600 // 60:02d}m"


from rama_launchpad_core.core.probes import probe_http as _probe_http  # noqa: E402


# Qt-dependent functions (only import when Qt is available)
try:
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QWidget

    def _mix(a: str, b: str, t: float) -> QColor:
        """Mix two colors by a factor t (0.0 to 1.0)."""
        a, b = QColor(a), QColor(b)
        return QColor(*(round(x + (y - x) * t) for x, y in (
            (a.red(), b.red()), (a.green(), b.green()),
            (a.blue(), b.blue()), (a.alpha(), b.alpha()))))

    def _alpha(c, a: int) -> QColor:
        """Set alpha channel of a color."""
        c = QColor(c); c.setAlpha(a); return c

    def _restyle(w: QWidget) -> None:
        """Force a widget to reapply its stylesheet."""
        w.style().unpolish(w); w.style().polish(w)
except ImportError:
    # Provide stubs for non-Qt environments (e.g., testing without PySide6)
    def _mix(a: str, b: str, t: float):
        raise RuntimeError("Qt-dependent function called without PySide6 installed")

    def _alpha(c, a: int):
        raise RuntimeError("Qt-dependent function called without PySide6 installed")

    def _restyle(w):
        raise RuntimeError("Qt-dependent function called without PySide6 installed")

