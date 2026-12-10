"""Platform capability flags (evaluated at runtime, never frozen at import).

Every platform decision goes through :func:`capabilities`, so tests can override
them, users can opt out with environment variables, and Windows 11 gets
Mica/Acrylic backdrops.

Environment overrides (any non-empty value switches the feature off):
``RAMA_SHELL_NO_TRANSLUCENCY``, ``RAMA_SHELL_NO_BACKDROP``,
``RAMA_SHELL_NO_FRAMELESS``.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, replace
from typing import Any

from rashell.diagnostics import debug_exception

# DWM attribute ids (dwmapi.h)
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_SYSTEMBACKDROP_TYPE = 38
_BACKDROP_VALUES = {"auto": 0, "none": 1, "mica": 2, "acrylic": 3, "tabbed": 4}

WINDOWS_11_BUILD = 22000
WINDOWS_11_22H2_BUILD = 22621  # first build with DWMWA_SYSTEMBACKDROP_TYPE


@dataclass(frozen=True)
class Capabilities:
    """What the current platform can do for the shell chrome."""

    system: str                 # "macos" | "windows" | "linux" | "other"
    translucency: bool          # see-through frame/drawer via WA_TranslucentBackground
    unified_titlebar: bool      # macOS: content under the native title bar
    backdrop: bool              # Windows 11 22H2+: Mica / Acrylic system backdrop
    frameless: bool             # custom frame with system move/resize is reliable
    windows_build: int = 0


_override: Capabilities | None = None


def _detect() -> Capabilities:
    plat = sys.platform
    system = (
        "macos" if plat == "darwin"
        else "windows" if plat.startswith("win")
        else "linux" if plat.startswith("linux")
        else "other"
    )
    build = 0
    if system == "windows":
        try:
            build = int(sys.getwindowsversion().build)  # type: ignore[attr-defined]
        except (AttributeError, OSError, TypeError, ValueError) as exc:  # pragma: no cover
            debug_exception("detecting Windows build", exc)
            build = 0
    backdrop = system == "windows" and build >= WINDOWS_11_22H2_BUILD
    translucency = system == "macos"
    frameless = True  # a custom frame works on every desktop; see the env var above
    if os.environ.get("RAMA_SHELL_NO_TRANSLUCENCY"):
        translucency = False
    if os.environ.get("RAMA_SHELL_NO_BACKDROP"):
        backdrop = False
    if os.environ.get("RAMA_SHELL_NO_FRAMELESS"):
        frameless = False
    return Capabilities(system, translucency, system == "macos", backdrop, frameless, build)


def capabilities() -> Capabilities:
    """The active capability set (override-aware, cheap to call)."""
    return _override if _override is not None else _detect()


def override_capabilities(caps: Capabilities | None = None, **changes: Any) -> Capabilities | None:
    """Force capabilities (tests, screenshots). Pass ``None`` to go back to detection.

    ``override_capabilities(translucency=True)`` patches the detected set.
    """
    global _override
    if caps is None and changes:
        caps = replace(_detect(), **changes)
    _override = caps
    return _override


# -- Windows 11 backdrop ----------------------------------------------------
def apply_backdrop(window: Any, kind: str = "mica", dark: bool = True) -> bool:
    """Ask Windows 11 for a Mica/Acrylic backdrop behind *window* (best effort).

    Returns True when the DWM calls succeeded. The window must be created with
    a translucent background for the effect to show through; the shell does
    that when :attr:`Capabilities.backdrop` is on and the user did not enable
    "Reduce transparency". Does nothing (returns False) off Windows.
    """
    caps = capabilities()
    if not caps.backdrop or sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(window.winId())
        dwm = ctypes.windll.dwmapi  # type: ignore[attr-defined]

        def set_attr(attr: int, value: int) -> int:
            val = ctypes.c_int(value)
            return int(dwm.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), ctypes.c_uint(attr), ctypes.byref(val), ctypes.sizeof(val)
            ))

        class _Margins(ctypes.Structure):
            _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int),
                        ("top", ctypes.c_int), ("bottom", ctypes.c_int)]

        # -1 on every side = "sheet of glass": the backdrop fills the client area.
        glass = _Margins(-1, -1, -1, -1)
        extend_result = int(dwm.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(glass)))
        ok = extend_result == 0
        ok = set_attr(_DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0) == 0 and ok
        ok = set_attr(_DWMWA_SYSTEMBACKDROP_TYPE, _BACKDROP_VALUES.get(kind, 2)) == 0 and ok
        return ok
    except (AttributeError, OSError, TypeError, ValueError) as exc:  # pragma: no cover
        debug_exception("applying Windows backdrop", exc)
        return False
