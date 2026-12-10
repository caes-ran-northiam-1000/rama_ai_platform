"""Design tokens + stylesheet. One calm surface scale, one accent, muted semantic colours."""

from __future__ import annotations

import zlib
from dataclasses import dataclass

ACCENTS = {
    "Indigo": "#7c83ff",
    "Cyan": "#38bdf8",
    "Emerald": "#34d399",
    "Amber": "#f5b84a",
    "Rose": "#fb7185",
}
SANS = '"Inter", "SF Pro Text", "Segoe UI", "Helvetica Neue", Arial, sans-serif'
MONO_FAMILIES = ["JetBrains Mono", "SF Mono", "Menlo", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", "monospace"]
MONO = ", ".join(f'"{f}"' if " " in f else f for f in MONO_FAMILIES)


@dataclass(frozen=True)
class Theme:
    name: str
    dark: bool
    accent: str
    bg: str
    surface: str
    surface2: str
    border: str
    border_hi: str
    text: str
    muted: str
    faint: str
    err: str
    warn: str
    ok: str
    info: str


def make_theme(name: str = "midnight", accent: str = "Indigo") -> Theme:
    acc = ACCENTS.get(accent, ACCENTS["Indigo"])
    if name == "daylight":
        return Theme("daylight", False, acc, bg="#f4f6fa", surface="#ffffff", surface2="#f8f9fc",
                     border="#e4e8f0", border_hi="#cbd3e1", text="#20283a", muted="#69758b",
                     faint="#929db0", err="#d94355", warn="#b77a16", ok="#16845e", info="#3568ce")
    return Theme("midnight", True, acc, bg="#0c1017", surface="#121823", surface2="#181f2b",
                 border="#252e3d", border_hi="#364357", text="#e2e8f2", muted="#9ba8ba",
                 faint="#69778a", err="#ff7786", warn="#f4bd6b", ok="#4bd8a0", info="#78adff")


ACCENT_AUTO = "Auto"  # follow the shell theme's own accent


def _mix(a: str, b: str, t: float) -> str:
    """Linear blend of two #rrggbb colours (t=0 → a, t=1 → b)."""
    ha, hb = a.lstrip("#"), b.lstrip("#")
    ca = [int(ha[i:i + 2], 16) for i in (0, 2, 4)]
    cb = [int(hb[i:i + 2], 16) for i in (0, 2, 4)]
    return "#{:02x}{:02x}{:02x}".format(*(round(x + (y - x) * t) for x, y in zip(ca, cb)))


def theme_from_ui_colors(name: str, dark: bool, c, accent: str | None = None) -> Theme:
    """Build a Theme from rama_shell_v5 UIStyle colours (any of the 18 themes)."""
    muted = c["muted"]
    return Theme(
        name=name, dark=dark, accent=accent or c["accent"],
        bg=c["window"], surface=c["card"], surface2=c["input"],
        border=c["border"], border_hi=c.get("hover", c["border"]),
        text=c["text"], muted=muted,
        faint=_mix(muted, c["window"], 0.45),
        err=c["danger"], warn=c["warning"], ok=c["success"], info=c["info"],
    )


def rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha:.2f})"


def qc(color, alpha: int | None = None):
    """hex string -> QColor (alpha 0..255)."""
    from PySide6.QtGui import QColor
    c = QColor(color)
    if alpha is not None:
        c.setAlpha(alpha)
    return c


_CAT = {"chat": "#a78bfa", "knowledge": "#34d399", "api": "#60a5fa", "auth": "#fbbf24", "ui": "#f472b6"}
_CAT_EXTRA = ["#22d3ee", "#fb923c", "#a3e635", "#e879f9", "#94a3b8", "#f87171"]


def cat_color(cat: str, t: Theme) -> str:
    base = _CAT.get(cat) or _CAT_EXTRA[zlib.crc32((cat or "-").encode()) % len(_CAT_EXTRA)]
    if t.dark:
        return base
    from PySide6.QtGui import QColor
    return QColor(base).darker(135).name()


def cat_label(cat: str) -> str:
    return "knowledge · RAG" if cat == "knowledge" else (cat or "—")


def method_color(method: str, t: Theme) -> str:
    return {"GET": t.info, "POST": t.ok, "PUT": t.warn, "PATCH": t.warn, "DELETE": t.err}.get(method, t.muted)


def status_color(status, t: Theme) -> str:
    if status is None:
        return t.faint
    if status >= 500:
        return t.err
    if status >= 400:
        return t.warn
    if status >= 300:
        return t.info
    return t.ok


def level_color(level: str, t: Theme) -> str:
    return {"error": t.err, "warning": t.warn}.get(level, t.faint)


def build_qss(t: Theme) -> str:
    a = t.accent
    return f"""
* {{ font-family: {SANS}; font-size: 13px; color: {t.text}; }}
QWidget#root {{ background: {t.bg}; }}
QToolTip {{ background: {t.surface2}; color: {t.text}; border: 1px solid {t.border_hi}; padding: 5px 8px; border-radius: 6px; }}

QFrame#topbar, QFrame#filterPanel {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 16px; }}
QFrame#topbar {{ background: {t.surface}; }}
QFrame#pane, QFrame#dock {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 16px; }}
QFrame#pane[active="true"] {{ border: 1px solid {rgba(a, 0.55)}; }}
QFrame#hairline {{ background: {t.border}; max-height: 1px; min-height: 1px; border: none; }}
QFrame#card {{ background: {t.surface2}; border: 1px solid {t.border}; border-radius: 12px; }}

QLabel {{ background: transparent; }}
QLabel#brand {{ font-size: 18px; font-weight: 700; letter-spacing: 0.2px; }}
QLabel#subtitle {{ color: {t.muted}; font-size: 10px; font-weight: 650; letter-spacing: 1.1px; }}
QLabel#title {{ font-size: 15px; font-weight: 650; }}
QLabel#muted {{ color: {t.muted}; }}
QLabel#faint {{ color: {t.faint}; font-size: 11px; }}
QLabel#mono {{ font-family: {MONO}; font-size: 11px; color: {t.muted}; }}
QLabel#cardvalue {{ font-size: 17px; font-weight: 700; }}
QLabel#cardcap {{ color: {t.faint}; font-size: 10px; font-weight: 600; }}

QLineEdit {{ background: {t.surface2}; border: 1px solid {t.border}; border-radius: 10px; padding: 9px 13px;
            selection-background-color: {rgba(a, 0.45)}; }}
QLineEdit:hover {{ border-color: {t.border_hi}; }}
QLineEdit:focus {{ border-color: {a}; }}
QLineEdit[invalid="true"] {{ border-color: {t.err}; }}

QPushButton, QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 9px;
                           padding: 8px 13px; color: {t.muted}; }}
QPushButton:hover, QToolButton:hover {{ background: {t.surface2}; color: {t.text}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {t.border}; }}
QPushButton:checked, QToolButton:checked {{ background: {rgba(a, 0.16)}; color: {a}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {t.faint}; }}
QPushButton[variant="primary"] {{ background: {a}; color: {"#0a0c11" if t.dark else "#ffffff"}; font-weight: 600; }}
QPushButton[variant="primary"]:hover {{ background: {a}; }}
QPushButton[chip="true"] {{ border: 1px solid {t.border}; border-radius: 12px; padding: 5px 11px; }}
QPushButton[chip="true"]:checked {{ border-color: {rgba(a, 0.6)}; }}
QToolButton::menu-indicator {{ image: none; width: 0px; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 12px; }}
QSplitter::handle:vertical {{ height: 12px; }}
QSplitter::handle:hover {{ background: {rgba(a, 0.16)}; border-radius: 5px; }}
QScrollArea#pageScroll, QScrollArea {{ background: transparent; border: none; }}

QTableView {{ background: transparent; border: none; outline: 0; gridline-color: transparent;
             selection-background-color: transparent; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: transparent; color: {t.faint}; border: none; border-bottom: 1px solid {t.border};
                       padding: 10px 12px; font-size: 10px; font-weight: 700; }}
QTableCornerButton::section {{ background: transparent; border: none; }}

QTableWidget {{ background: transparent; border: none; outline: 0; gridline-color: transparent;
               alternate-background-color: transparent; selection-background-color: {rgba(a, 0.18)}; }}
QTableWidget::item {{ padding: 7px 10px; border-bottom: 1px solid {t.border}; }}
QTableWidget::item:selected {{ color: {t.text}; }}

QTextBrowser {{ background: {t.surface2}; border: 1px solid {t.border}; border-radius: 10px; padding: 8px;
               font-family: {MONO}; font-size: 11px; selection-background-color: {rgba(a, 0.45)}; }}

QScrollBar:vertical {{ background: transparent; width: 11px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t.border_hi}; border-radius: 4px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: {t.faint}; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t.border_hi}; border-radius: 4px; min-width: 28px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QMenu {{ background: {t.surface}; border: 1px solid {t.border_hi}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 6px; color: {t.text}; }}
QMenu::item:selected {{ background: {rgba(a, 0.18)}; color: {t.text}; }}
QMenu::item:disabled {{ color: {t.faint}; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: 5px 8px; }}

QDialog {{ background: {t.surface}; }}
QListWidget {{ background: transparent; border: none; outline: 0; }}
QListWidget::item {{ padding: 7px 10px; border-radius: 8px; }}
QListWidget::item:selected {{ background: {rgba(a, 0.18)}; color: {t.text}; }}
QLabel#toast {{ background: {t.surface2}; border: 1px solid {t.border_hi}; border-radius: 10px; padding: 9px 16px; }}
"""
