"""macOS LaunchAgent helpers (no-ops elsewhere)."""
from __future__ import annotations
import os
import subprocess
import sys
from pathlib import Path


def domain() -> str:
    # LaunchAgents use the real per-user UID on macOS. The fallback keeps the
    # helper testable when a Windows runner simulates the Darwin code path.
    getuid = getattr(os, "getuid", None)
    uid = getuid() if callable(getuid) else os.environ.get("UID", str(os.getpid()))
    return f"gui/{uid}"


def _run(args, timeout=5, text=False):
    return subprocess.run(args, capture_output=True, text=text, timeout=timeout)


def loaded(label: str) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        return _run(["launchctl", "print", f"{domain()}/{label}"]).returncode == 0
    except Exception:
        return False


def bootout(label: str) -> bool:
    try:
        return _run(["launchctl", "bootout", f"{domain()}/{label}"], 10, True).returncode == 0
    except Exception:
        return False


def start(label: str) -> bool:
    """Bootstrap + kickstart; False when no plist exists or bootstrap fails."""
    if sys.platform != "darwin":
        return False
    d = domain()
    try:
        if not loaded(label):
            plist = Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
            if not plist.exists():
                return False
            _run(["launchctl", "enable", f"{d}/{label}"])
            r = _run(["launchctl", "bootstrap", d, str(plist)], 15, True)
            if r.returncode != 0 and not loaded(label):
                return False
        _run(["launchctl", "enable", f"{d}/{label}"])
        r = _run(["launchctl", "kickstart", f"{d}/{label}"], 15)
        return r.returncode == 0
    except Exception:
        return False
