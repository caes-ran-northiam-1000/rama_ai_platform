"""Design tokens, colors, and UI constants for Rama Launchpad."""
from __future__ import annotations
import sys
from pathlib import Path

# ── design tokens ─────────────────────────────────────────────────────────────
C = dict(bg0="#ffffff", bg1="#f8f9fa", card="#ffffff", card_hi="#e9ecef",
         line="#dee2e6", text="#212529", muted="#6c757d", dim="#adb5bd",
         up="#28a745", warn="#ffc107", err="#dc3545")

THEMES = {
    "light": dict(bg0="#ffffff", bg1="#f8f9fa", card="#ffffff", card_hi="#e9ecef",
                  line="#dee2e6", text="#212529", muted="#6c757d", dim="#adb5bd",
                  up="#28a745", warn="#ffc107", err="#dc3545"),
    "dark": dict(bg0="#0d1117", bg1="#151b26", card="#1a2130", card_hi="#232c3f",
                 line="#2c3750", text="#e6ebf5", muted="#98a3bb", dim="#5b6680",
                 up="#2fbf71", warn="#f2b53d", err="#ff6b7d"),
}


def apply_theme(name: str) -> None:
    """Swap the shared palette in place so painted widgets pick it up."""
    C.update(THEMES.get(name, THEMES["light"]))
    STATE_COLORS.update(up=C["up"], warn=C["warn"], err=C["err"])


ACCENT = {"Pinned": "#f0ad4e", "Core Runtime": "#0d6efd",
          "Applications": "#6f42c1", "Tools": "#d63384",
          "Desktop": "#0dcaf0", "Monitoring": "#20c997",
          "Old Frontends": "#6c757d"}

KIND_LABEL = {"app": "GUI app", "web": "web + browser", "service": "background",
              "terminal": "terminal", "daemonload": "model", "link": "open only"}

# Core-stack strip order: Daemon → Model → Backend → Web app.
STRIP = [("daemon", "Daemon"), ("loadmodel", "Model"),
         ("platform", "Backend"), ("frontend", "Web app")]

MOD = "⌘" if sys.platform == "darwin" else "Ctrl+"

STATE_COLORS = {"up": C["up"], "warn": C["warn"], "err": C["err"]}

# ── URLs ─────────────────────────────────────────────────────────────────────
BACKEND_URL = "http://127.0.0.1:8798"
V5_FRONTEND_URL = "http://localhost:5173"
V4_LEGACY_URL = "http://127.0.0.1:8798"

# ── paths ─────────────────────────────────────────────────────────────────────
LOG_DIR = Path.home() / ".rama_launchpad" / "logs"
