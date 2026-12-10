"""
context_panel.py - a designed right-click panel for PySide6 (standalone)

    from context_panel import (ContextPanel, Action, install_text_context,
                               build_text_menu, os_text_actions, ThemeManager)

    install_text_context(line_edit)                      # full edit + selected-text menu
    install_text_context(text_edit, top=[Action("Insert date", ...)])  # + your own actions

    ContextPanel.show_at([Action("Copy", cb, hint="Ctrl+C"), Action.sep(),
                          Action("More", submenu=[Action("A"), Action("B")])], global_pos)

Panel
  * Squircle surface, soft layered shadow, fade+slide in, gliding hover pill
  * Sections (Action.header), separators, check marks, icons, hints, danger rows
  * Submenus (one level) that open on hover/Right-arrow, flip left near screen edge
  * Keyboard: Up/Down, Right (open sub), Left (close sub), Enter, Esc
  * Theme aware: 'auto' follows the OS live, or force light/dark

Text menu (QLineEdit, QTextEdit, QPlainTextEdit, selectable QLabel)
  Undo/Redo, Cut/Copy/Paste (+ plain text), Delete, Select All, and for a selection:
  Look Up, Search the web, Translate, Speak/Stop, Transformations (case, snake/camel/
  kebab, trim, join/sort lines), Copy as (quoted/JSON/URL-encoded/Markdown),
  Open link / Compose email / Reveal in Finder|Explorer when the selection is one.
Run this file for a demo.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable, Union
from urllib.parse import quote

from PySide6.QtCore import (
    QEasingCurve, QEvent, QObject, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation,
    QRectF, Qt, QTimer, QUrl, QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QFontDatabase, QFontMetrics, QGuiApplication, QIcon,
    QKeySequence, QPainter, QPainterPath, QPen, QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QTextEdit, QVBoxLayout, QWidget,
)
from rashell.diagnostics import debug_exception


# ============================================================================
# Geometry + theme
# ============================================================================
def squircle_path(rect: QRectF, radius: float, n: float = 4.5, steps: int = 16) -> QPainterPath:
    r = max(0.0, min(radius, rect.width() / 2, rect.height() / 2))
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    e, half = 2.0 / n, math.pi / 2

    def arc(cx, cy, sx, sy, t0, t1):
        return [(cx + sx * r * max(0.0, math.cos(t0 + (t1 - t0) * i / steps)) ** e,
                 cy + sy * r * max(0.0, math.sin(t0 + (t1 - t0) * i / steps)) ** e)
                for i in range(steps + 1)]

    pts = (arc(x + r, y + r, -1, -1, 0, half) + arc(x + w - r, y + r, 1, -1, half, 0)
           + arc(x + w - r, y + h - r, 1, 1, 0, half) + arc(x + r, y + h - r, -1, 1, half, 0))
    p = QPainterPath()
    p.moveTo(*pts[0])
    for px, py in pts[1:]:
        p.lineTo(px, py)
    p.closeSubpath()
    return p


@dataclass(frozen=True)
class Theme:
    name: str
    window: QColor
    surface: QColor
    field: QColor
    border: QColor
    text: QColor
    muted: QColor
    accent: QColor
    hover: QColor
    danger: QColor
    shadow: int


LIGHT = Theme("light", QColor("#f3f3f6"), QColor("#ffffff"), QColor("#ffffff"), QColor("#d9d9e0"),
              QColor("#1c1c21"), QColor("#7a7a85"), QColor("#4c6ef5"), QColor(0, 0, 0, 20),
              QColor("#d92d36"), 14)
DARK = Theme("dark", QColor("#141417"), QColor("#232328"), QColor("#2a2a30"), QColor("#3b3b44"),
             QColor("#ececf2"), QColor("#9a9aa7"), QColor("#8097ff"), QColor(255, 255, 255, 24),
             QColor("#ff6b6b"), 40)


class ThemeManager(QObject):
    """mode: 'auto' (follow OS) | 'light' | 'dark'"""
    changed = Signal()
    _inst: "ThemeManager | None" = None

    @classmethod
    def instance(cls) -> "ThemeManager":
        if cls._inst is None:
            cls._inst = cls()
        return cls._inst

    def __init__(self):
        super().__init__()
        self._mode = "auto"
        sig = getattr(QGuiApplication.styleHints(), "colorSchemeChanged", None)
        if sig is not None:
            sig.connect(lambda *_: self.changed.emit())

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, m: str):
        if m in ("auto", "light", "dark") and m != self._mode:
            self._mode = m
            self.changed.emit()

    @property
    def theme(self) -> Theme:
        if self._mode != "auto":
            return DARK if self._mode == "dark" else LIGHT
        try:
            s = QGuiApplication.styleHints().colorScheme()
            if s != Qt.ColorScheme.Unknown:
                return DARK if s == Qt.ColorScheme.Dark else LIGHT
        except (AttributeError, RuntimeError) as exc:
            debug_exception("reading the system color scheme in context panel", exc)
        return DARK if QGuiApplication.palette().window().color().lightness() < 128 else LIGHT


def theme() -> Theme:
    return ThemeManager.instance().theme


# ============================================================================
# Action model
# ============================================================================
@dataclass
class Action:
    text: str = ""
    callback: Callable[[], None] | None = None
    hint: str = ""
    enabled: bool = True
    checked: bool = False
    danger: bool = False
    submenu: "list[Action] | None" = None
    icon: QIcon | None = None
    kind: str = "item"                 # item | sep | header

    @staticmethod
    def sep() -> "Action":
        return Action(kind="sep")

    @staticmethod
    def header(text: str) -> "Action":
        return Action(text=text, kind="header")


def tidy(items: list[Action]) -> list[Action]:
    """Drop leading/trailing/duplicate separators and headers with nothing under them."""
    out: list[Action] = []
    for it in items:
        if it.kind == "sep" and (not out or out[-1].kind == "sep"):
            continue
        out.append(it)
    while out and out[-1].kind in ("sep", "header"):
        out.pop()
    cleaned = []
    for i, it in enumerate(out):
        if it.kind == "header" and (i + 1 >= len(out) or out[i + 1].kind in ("sep", "header")):
            continue
        cleaned.append(it)
    return cleaned


# ============================================================================
# One panel level (main or submenu): geometry + hover glide
# ============================================================================
class _Level:
    PAD, ROW_H, SEP_H, HEAD_H = 6, 32, 11, 30
    RADIUS, ROW_R = 16, 10

    def __init__(self, owner: QWidget, items: list[Action], font: QFont):
        self.owner, self.items = owner, items
        self.font, self.hfont = font, QFont(font)
        self.hfont.setPointSizeF(max(7.0, font.pointSizeF() - 1.5))
        self.hdr = QFont(font)
        self.hdr.setPointSizeF(max(7.0, font.pointSizeF() - 2.5))
        self.hdr.setWeight(QFont.DemiBold)
        self.hdr.setLetterSpacing(QFont.AbsoluteSpacing, 0.7)
        self.col = any(i.checked or i.icon for i in items)

        y, self.rows = self.PAD, []
        for it in items:
            h = {"sep": self.SEP_H, "header": self.HEAD_H}.get(it.kind, self.ROW_H)
            self.rows.append((y, h))
            y += h
        self.h = y + self.PAD

        fm, sm = QFontMetrics(font), QFontMetrics(self.hfont)
        w = 200
        for it in items:
            if it.kind != "item":
                continue
            row = fm.horizontalAdvance(it.text) + 40 + (24 if self.col else 0)
            row += 18 if it.submenu else 0
            if it.hint:
                row += sm.horizontalAdvance(it.hint) + 26
            w = max(w, row)
        self.w = min(w, 420) + self.PAD * 2

        self.x = self.y = 0.0
        self.hover, self.hy, self.ha = -1, 0.0, 0.0
        self._ay = QVariantAnimation(owner, duration=150)
        self._ay.setEasingCurve(QEasingCurve.OutCubic)
        self._ay.valueChanged.connect(lambda v: self._set("hy", v))
        self._aa = QVariantAnimation(owner, duration=130)
        self._aa.valueChanged.connect(lambda v: self._set("ha", v))

    def _set(self, name, v):
        setattr(self, name, float(v))
        self.owner.update()

    def body(self) -> QRectF:
        return QRectF(self.x, self.y, self.w, self.h)

    def row_rect(self, i: int) -> QRectF:
        ry, h = self.rows[i]
        return QRectF(self.x + self.PAD, self.y + ry, self.w - 2 * self.PAD, h - 2)

    def live(self, i: int) -> bool:
        return 0 <= i < len(self.items) and self.items[i].kind == "item" and self.items[i].enabled

    def index_at(self, py: float) -> int:
        for i, (ry, h) in enumerate(self.rows):
            if self.y + ry <= py < self.y + ry + h:
                return i if self.live(i) else -1
        return -1

    def reset_hover(self):
        self._ay.stop(); self._aa.stop()
        self.hover, self.ha = -1, 0.0

    def move_hover(self, i: int):
        if i == self.hover:
            return
        prev, self.hover = self.hover, i
        if i < 0:
            self._aa.stop(); self._aa.setStartValue(self.ha); self._aa.setEndValue(0.0); self._aa.start()
            return
        top = self.y + self.rows[i][0]
        if prev < 0 or self.ha < 0.05:
            self.hy = top; self._ay.stop()
        else:
            self._ay.stop(); self._ay.setStartValue(self.hy); self._ay.setEndValue(float(top)); self._ay.start()
        self._aa.stop(); self._aa.setStartValue(self.ha); self._aa.setEndValue(1.0); self._aa.start()

    def step(self, d: int):
        n, i = len(self.items), self.hover
        for _ in range(n):
            i = (i + d) % n if i >= 0 else (0 if d > 0 else n - 1)
            if self.live(i):
                self.move_hover(i)
                return

    # ---- painting
    def paint(self, p: QPainter, t: Theme):
        b = self.body()
        layers = 14
        for i in range(layers, 0, -1):
            a = int(t.shadow * (1 - i / layers) ** 2) + 1
            r = b.adjusted(-i * .8, -i * .8 + 5, i * .8, i * .8 + 5)
            p.fillPath(squircle_path(r, self.RADIUS + i * .8), QColor(0, 0, 0, a))
        p.fillPath(squircle_path(b, self.RADIUS), t.surface)
        p.setPen(QPen(t.border, 1))
        p.drawPath(squircle_path(b.adjusted(.5, .5, -.5, -.5), self.RADIUS))

        if self.ha > 0.01:
            hc = QColor(t.hover)
            hc.setAlphaF(min(1.0, hc.alphaF() * self.ha))
            p.fillPath(squircle_path(QRectF(self.x + self.PAD, self.hy, self.w - 2 * self.PAD,
                                            self.ROW_H - 2), self.ROW_R), hc)

        fm = QFontMetrics(self.font)
        for i, it in enumerate(self.items):
            r = self.row_rect(i)
            if it.kind == "sep":
                p.setPen(QPen(t.border, 1))
                p.drawLine(QPointF(r.left() + 10, r.center().y()), QPointF(r.right() - 10, r.center().y()))
                continue
            if it.kind == "header":
                p.setFont(self.hdr); p.setPen(t.muted)
                p.drawText(QRectF(r.left() + 14, r.top() + 4, r.width() - 28, r.height() - 4),
                           Qt.AlignVCenter | Qt.AlignLeft, it.text.upper())
                continue
            col = t.danger if it.danger else t.text
            if not it.enabled:
                col = QColor(t.muted); col.setAlphaF(0.55)
            x, right = r.left() + 14, r.right() - 14
            if self.col:
                if it.icon:
                    p.save()
                    it.icon.paint(p, QRectF(x - 1, r.center().y() - 8, 16, 16).toRect(),
                                  mode=QIcon.Normal if it.enabled else QIcon.Disabled)
                    p.restore()
                elif it.checked:
                    cx, cy = x + 6, r.center().y()
                    p.setPen(QPen(t.accent, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    p.drawPolyline([QPointF(cx - 5, cy), QPointF(cx - 1.5, cy + 3.5), QPointF(cx + 5, cy - 4)])
                x += 24
            if it.submenu:                                    # chevron >
                cx, cy = right - 3, r.center().y()
                p.setPen(QPen(t.muted, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPolyline([QPointF(cx - 2.5, cy - 4.5), QPointF(cx + 2, cy), QPointF(cx - 2.5, cy + 4.5)])
                right -= 18
            if it.hint:
                p.setFont(self.hfont); p.setPen(t.muted)
                hw = QFontMetrics(self.hfont).horizontalAdvance(it.hint)
                p.drawText(QRectF(right - hw, r.top(), hw, r.height()), Qt.AlignVCenter | Qt.AlignRight, it.hint)
                right -= hw + 14
            p.setFont(self.font); p.setPen(col)
            p.drawText(QRectF(x, r.top(), right - x, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(it.text, Qt.ElideRight, int(right - x)))


# ============================================================================
# The popup window
# ============================================================================
class ContextPanel(QWidget):
    MARGIN, OVERLAP = 20, 6
    _open: "ContextPanel | None" = None

    def __init__(self, items: list[Action], font: QFont):
        super().__init__(None, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFont(font)

        self.main = _Level(self, items, font)
        self.subs = {i: _Level(self, it.submenu, font) for i, it in enumerate(items) if it.submenu}
        self.reserve = (max(s.w for s in self.subs.values()) - self.OVERLAP) if self.subs else 0
        self.sub_idx: int | None = None
        self.active = 0                                     # 0 main, 1 sub
        self._pending: tuple[str, int] | None = None
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._apply_pending)
        self._t0 = time.monotonic()
        self.side = "right"

    # ---- layout / showing -------------------------------------------------
    def _layout(self, side: str, win_y: int, scr_bottom: int):
        m, main = self.MARGIN, self.main
        off = self.reserve if side == "left" else 0
        main.x, main.y = m + off, m
        bottom = main.y + main.h
        for i, sub in self.subs.items():
            sub.x = main.x + main.w - self.OVERLAP if side == "right" else main.x - sub.w + self.OVERLAP
            want = main.y + main.rows[i][0] - main.PAD
            sub.y = max(m, min(want, scr_bottom - win_y - sub.h - 4))
            bottom = max(bottom, sub.y + sub.h)
        self.side = side
        self.resize(int(2 * m + main.w + self.reserve), int(bottom + m))

    @classmethod
    def show_at(cls, items: list[Action], global_pos: QPoint, font: QFont | None = None):
        items = tidy(items)
        if not items:
            return None
        if cls._open is not None:
            cls._open.close()
        panel = cls(items, font or QApplication.font())
        cls._open = panel
        scr = (QApplication.screenAt(global_pos) or QApplication.primaryScreen()).availableGeometry()
        m, main = cls.MARGIN, panel.main

        px, py = global_pos.x() + 2, global_pos.y() + 2
        if px + main.w > scr.right():
            px = global_pos.x() - main.w - 2
        if py + main.h > scr.bottom():
            py = max(scr.top(), global_pos.y() - main.h - 2)
        px = max(scr.left(), px)

        side = "right" if px + main.w + panel.reserve <= scr.right() else "left"
        win_y = py - m
        panel._layout(side, win_y, scr.bottom())
        win_x = px - int(main.x)
        panel.setWindowOpacity(0.0)
        start = QPoint(win_x, win_y - 5)
        panel.move(start)
        panel.show()
        panel.setFocus()
        fade = QPropertyAnimation(panel, b"windowOpacity", panel, duration=120)
        fade.setStartValue(0.0); fade.setEndValue(1.0)
        slide = QPropertyAnimation(panel, b"pos", panel, duration=170)
        slide.setStartValue(start); slide.setEndValue(QPoint(win_x, win_y))
        slide.setEasingCurve(QEasingCurve.OutCubic)
        panel._in = QParallelAnimationGroup(panel)
        panel._in.addAnimation(fade); panel._in.addAnimation(slide)
        panel._in.start()
        return panel

    def hideEvent(self, e):
        super().hideEvent(e)
        if ContextPanel._open is self:
            ContextPanel._open = None
        self.close()

    # ---- submenu state ----------------------------------------------------
    @property
    def sub(self) -> "_Level | None":
        return self.subs.get(self.sub_idx) if self.sub_idx is not None else None

    def _open_sub(self, i: int, focus: bool = False):
        if self.sub_idx == i:
            return
        if self.sub:
            self.sub.reset_hover()
        self.sub_idx = i
        self.sub.reset_hover()
        if focus:
            self.active = 1
            self.sub.step(1)
        self.update()

    def _close_sub(self):
        if self.sub:
            self.sub.reset_hover()
        self.sub_idx, self.active = None, 0
        self.update()

    def _schedule(self, kind: str, i: int, delay: int):
        if self._pending == (kind, i) and self._timer.isActive():
            return
        self._pending = (kind, i)
        self._timer.start(delay)

    def _apply_pending(self):
        if not self._pending:
            return
        kind, i = self._pending
        self._pending = None
        if kind == "open" and self.main.hover == i:
            self._open_sub(i)
        elif kind == "close" and self.sub_idx is not None and self.main.hover != self.sub_idx \
                and (self.sub is None or self.sub.hover < 0):
            self._close_sub()

    # ---- hit testing ------------------------------------------------------
    def _level_at(self, pt: QPointF) -> "_Level | None":
        sub = self.sub
        if sub is not None and sub.body().contains(pt):
            return sub
        return self.main if self.main.body().contains(pt) else None

    # ---- input ------------------------------------------------------------
    def mouseMoveEvent(self, e):
        pt = e.position()
        lvl = self._level_at(pt)
        if lvl is None:
            return
        i = lvl.index_at(pt.y())
        if lvl is self.sub:
            self._pending = None
            self.active = 1
            lvl.move_hover(i)
            return
        self.active = 0
        lvl.move_hover(i)
        if i < 0:
            return
        if self.main.items[i].submenu:
            if self.sub_idx != i:
                self._schedule("open", i, 110)
        elif self.sub_idx is not None:
            self._schedule("close", i, 220)

    def leaveEvent(self, _):
        if self.sub_idx is None:
            self.main.move_hover(-1)

    def mouseReleaseEvent(self, e):
        if time.monotonic() - self._t0 < 0.18:              # opening right-click release
            return
        pt = e.position()
        lvl = self._level_at(pt)
        if lvl is None:                                      # clicked the transparent margin
            self.hide()
            return
        i = lvl.index_at(pt.y())
        if i < 0:
            return
        it = lvl.items[i]
        if it.submenu:
            self._open_sub(i)
        else:
            self._trigger(it)

    def _trigger(self, it: Action):
        cb = it.callback
        self.hide()
        if cb:
            QTimer.singleShot(0, cb)

    def keyPressEvent(self, e):
        k = e.key()
        lvl = self.sub if (self.active == 1 and self.sub) else self.main
        if k == Qt.Key_Down:
            lvl.step(1)
        elif k == Qt.Key_Up:
            lvl.step(-1)
        elif k == Qt.Key_Right:
            i = self.main.hover
            if self.active == 0 and i >= 0 and self.main.items[i].submenu:
                self._open_sub(i, focus=True)
        elif k == Qt.Key_Left:
            if self.active == 1:
                self._close_sub()
        elif k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if lvl.hover >= 0:
                it = lvl.items[lvl.hover]
                if it.submenu:
                    self._open_sub(lvl.hover, focus=True)
                else:
                    self._trigger(it)
        elif k == Qt.Key_Escape:
            if self.sub:
                self._close_sub()
            else:
                self.hide()
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self.main.paint(p, t)
        if self.sub:
            self.sub.paint(p, t)


# ============================================================================
# Text transforms (pure functions)
# ============================================================================
# --- transforms:begin
def _words(s: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s))


def to_title(s: str) -> str:
    return re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: m.group(0).capitalize(), s)


def to_sentence(s: str) -> str:
    return re.sub(r"(^\s*|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), s.lower())


def to_snake(s: str) -> str:
    return "_".join(w.lower() for w in _words(s))


def to_kebab(s: str) -> str:
    return "-".join(w.lower() for w in _words(s))


def to_camel(s: str) -> str:
    w = _words(s)
    return (w[0].lower() + "".join(x.capitalize() for x in w[1:])) if w else s


def join_lines(s: str) -> str:
    return " ".join(s.split())


def sort_lines(s: str) -> str:
    return "\n".join(sorted(s.splitlines(), key=str.casefold))


URL_RE = re.compile(r"^(https?://|www\.)\S+$", re.I)
MAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
# --- transforms:end


# ============================================================================
# OS-level helpers
# ============================================================================
SEARCH_URL = "https://www.google.com/search?q={q}"
TRANSLATE_URL = "https://translate.google.com/?sl=auto&op=translate&text={q}"
_tts = None
_speech_proc: "subprocess.Popen | None" = None


def short(s: str, n: int = 22) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def open_url(url: str):
    QDesktopServices.openUrl(QUrl(url if "://" in url or url.startswith("mailto:") else "https://" + url))


def look_up(text: str):
    if sys.platform == "darwin":
        open_url("dict://" + quote(text))                 # opens macOS Dictionary
    else:
        open_url(SEARCH_URL.format(q=quote("define " + text)))


def reveal(path: str):
    path = os.path.abspath(os.path.expanduser(path))
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    elif sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path) or "."))


def file_manager_name() -> str:
    return "Finder" if sys.platform == "darwin" else "Explorer" if sys.platform.startswith("win") else "Files"


def speak(text: str):
    global _tts, _speech_proc
    stop_speaking()
    try:
        from PySide6.QtTextToSpeech import QTextToSpeech
        if _tts is None:
            _tts = QTextToSpeech()
        _tts.say(text)
        return
    except (ImportError, RuntimeError) as exc:
        debug_exception("starting Qt text-to-speech", exc)
        _tts = None
    try:
        if sys.platform == "darwin":
            _speech_proc = subprocess.Popen(["say", text])
        elif sys.platform.startswith("win"):
            _speech_proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-Command",
                 "Add-Type -AssemblyName System.Speech;"
                 "(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak([Console]::In.ReadToEnd())"],
                stdin=subprocess.PIPE, text=True)
            _speech_proc.stdin.write(text); _speech_proc.stdin.close()
        else:
            for exe in ("spd-say", "espeak"):
                try:
                    _speech_proc = subprocess.Popen([exe, text]); break
                except FileNotFoundError:
                    continue
    except OSError as exc:
        debug_exception("starting platform text-to-speech", exc)
        _speech_proc = None


def is_speaking() -> bool:
    if _speech_proc is not None and _speech_proc.poll() is None:
        return True
    try:
        from PySide6.QtTextToSpeech import QTextToSpeech
        return _tts is not None and _tts.state() == QTextToSpeech.State.Speaking
    except (ImportError, RuntimeError) as exc:
        debug_exception("checking Qt text-to-speech state", exc)
        return False


def stop_speaking():
    global _speech_proc
    try:
        if _tts is not None:
            _tts.stop()
    except RuntimeError as exc:
        debug_exception("stopping Qt text-to-speech", exc)
    if _speech_proc is not None and _speech_proc.poll() is None:
        try:
            _speech_proc.terminate()
        except OSError as exc:
            debug_exception("terminating platform text-to-speech", exc)
    _speech_proc = None


def std_hint(key: QKeySequence.StandardKey) -> str:
    return QKeySequence(key).toString(QKeySequence.NativeText)


def clip(text: str):
    QApplication.clipboard().setText(text)


# ============================================================================
# Text widget adapter
# ============================================================================
class TextTarget:
    def __init__(self, w: QWidget):
        self.w = w
        self.line = isinstance(w, QLineEdit)
        self.rich = isinstance(w, (QTextEdit, QPlainTextEdit))
        self.label = isinstance(w, QLabel)

    def selected(self) -> str:
        if self.line or self.label:
            return self.w.selectedText()
        if self.rich:
            return self.w.textCursor().selectedText().replace("\u2029", "\n").replace("\u2028", "\n")
        return ""

    @property
    def editable(self) -> bool:
        return (self.line or self.rich) and not self.w.isReadOnly()

    @property
    def has_text(self) -> bool:
        if self.line:
            return bool(self.w.text())
        if self.rich:
            return not self.w.document().isEmpty()
        return False

    def can_undo(self) -> bool:
        if self.line:
            return bool(getattr(self.w, "isUndoAvailable", lambda: True)())
        return self.rich and self.w.document().isUndoAvailable()

    def can_redo(self) -> bool:
        if self.line:
            return bool(getattr(self.w, "isRedoAvailable", lambda: True)())
        return self.rich and self.w.document().isRedoAvailable()

    def copy(self):
        clip(self.selected()) if self.label else self.w.copy()

    def delete(self):
        if self.line:
            self.w.del_()
        elif self.rich:
            c = self.w.textCursor(); c.removeSelectedText(); self.w.setTextCursor(c)

    def paste_plain(self):
        if self.rich:
            self.w.insertPlainText(QApplication.clipboard().text())
        else:
            self.w.paste()

    def replace_selection(self, text: str):
        """Replace the selection and keep the new text selected."""
        if self.line:
            start = self.w.selectionStart()
            self.w.insert(text)
            self.w.setSelection(max(0, start), len(text))
        elif self.rich:
            c = self.w.textCursor()
            start = c.selectionStart()
            c.insertText(text)
            c.setPosition(start)
            c.setPosition(start + len(text), QTextCursor.MoveMode.KeepAnchor)
            self.w.setTextCursor(c)


# ============================================================================
# Menu builders
# ============================================================================
def os_text_actions(sel: str, tgt: "TextTarget | None" = None) -> list[Action]:
    """The 'selected text' actions the OS offers: look up, search, translate, speak, ..."""
    s = sel.strip()
    if not s:
        return []
    q = short(s)
    items = [
        Action(f"Look Up “{q}”", lambda: look_up(s)),
        Action(f"Search the web for “{q}”", lambda: open_url(SEARCH_URL.format(q=quote(s)))),
        Action("Translate…", lambda: open_url(TRANSLATE_URL.format(q=quote(s)))),
    ]
    items.append(Action("Stop speaking", stop_speaking) if is_speaking()
                 else Action("Speak", lambda: speak(s)))

    if tgt is not None and tgt.editable:
        run = lambda fn: (lambda: (tgt.w.setFocus(), tgt.replace_selection(fn(sel))))
        items.append(Action("Transformations", submenu=[
            Action("UPPERCASE", run(str.upper)),
            Action("lowercase", run(str.lower)),
            Action("Title Case", run(to_title)),
            Action("Sentence case", run(to_sentence)),
            Action.sep(),
            Action("snake_case", run(to_snake)),
            Action("camelCase", run(to_camel)),
            Action("kebab-case", run(to_kebab)),
            Action.sep(),
            Action("Trim whitespace", run(str.strip)),
            Action("Join lines", run(join_lines), enabled="\n" in sel),
            Action("Sort lines", run(sort_lines), enabled="\n" in sel),
        ]))

    items.append(Action("Copy as", submenu=[
        Action("Quoted", lambda: clip(f'"{sel}"')),
        Action("JSON string", lambda: clip(json.dumps(sel, ensure_ascii=False))),
        Action("URL-encoded", lambda: clip(quote(sel))),
        Action("Markdown quote", lambda: clip("\n".join("> " + ln for ln in sel.splitlines()))),
        Action("Single line", lambda: clip(" ".join(sel.split()))),
    ]))

    # contextual: link / email / existing path
    if URL_RE.match(s):
        items += [Action.sep(), Action("Open link", lambda: open_url(s)),
                  Action("Copy link", lambda: clip(s))]
    elif MAIL_RE.match(s):
        items += [Action.sep(), Action("Compose email", lambda: open_url("mailto:" + s)),
                  Action("Copy email address", lambda: clip(s))]
    elif os.path.exists(os.path.expanduser(s)):
        items += [Action.sep(), Action(f"Reveal in {file_manager_name()}", lambda: reveal(s))]
    else:
        items += [Action.sep(), Action("Email selection", lambda: open_url(
            "mailto:?body=" + quote(sel)))]
    return items


def build_text_menu(widget: QWidget, top: list[Action] = (), bottom: list[Action] = ()) -> list[Action]:
    tgt = TextTarget(widget)
    w = widget
    focus = lambda fn: (lambda: (w.setFocus(), fn()))
    sel = tgt.selected()
    has_sel = bool(sel)
    clip_has = bool(QApplication.clipboard().text())

    items: list[Action] = list(top)
    if items:
        items.append(Action.sep())

    if tgt.editable:
        items += [
            Action("Undo", focus(w.undo), hint=std_hint(QKeySequence.Undo), enabled=tgt.can_undo()),
            Action("Redo", focus(w.redo), hint=std_hint(QKeySequence.Redo), enabled=tgt.can_redo()),
            Action.sep(),
            Action("Cut", focus(w.cut), hint=std_hint(QKeySequence.Cut), enabled=has_sel),
        ]
    items.append(Action("Copy", focus(tgt.copy), hint=std_hint(QKeySequence.Copy), enabled=has_sel))
    if tgt.editable:
        items.append(Action("Paste", focus(w.paste), hint=std_hint(QKeySequence.Paste), enabled=clip_has))
        if tgt.rich:
            items.append(Action("Paste without formatting", focus(tgt.paste_plain),
                                enabled=clip_has))
        items.append(Action("Delete", focus(tgt.delete), enabled=has_sel))
    if tgt.line or tgt.rich:
        items += [Action.sep(),
                  Action("Select All", focus(w.selectAll), hint=std_hint(QKeySequence.SelectAll),
                         enabled=tgt.has_text)]

    if has_sel and sel.strip():
        n_words = len(sel.split())
        items += [Action.sep(),
                  Action.header(f"Selection · {len(sel)} chars · {n_words} word{'' if n_words == 1 else 's'}")]
        items += os_text_actions(sel, tgt)

    if bottom:
        items += [Action.sep(), *bottom]
    return tidy(items)


class _ContextFilter(QObject):
    def __init__(self, widget: QWidget, top, bottom):
        super().__init__(widget)
        self.widget, self.top, self.bottom = widget, top, bottom
        widget.setContextMenuPolicy(Qt.NoContextMenu)      # disable Qt's built-in menu
        widget.installEventFilter(self)
        vp = getattr(widget, "viewport", None)
        if callable(vp):
            vp().installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.ContextMenu:
            if self.widget.property("_preserve_native_context_menu"):
                self.widget.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
                return False
            top = self.top() if callable(self.top) else list(self.top)
            bottom = self.bottom() if callable(self.bottom) else list(self.bottom)
            ContextPanel.show_at(build_text_menu(self.widget, top, bottom), ev.globalPos(),
                                 self.widget.font())
            return True
        return False


_TEXT_TYPES = (QLineEdit, QTextEdit, QPlainTextEdit)


def install_text_context(widget: QWidget, top: Union[list, Callable] = (), bottom: Union[list, Callable] = ()):
    """Replace the widget's native context menu with the panel. top/bottom may be lists or
    zero-arg callables returning lists (evaluated on every right-click)."""
    if widget.property("_preserve_native_context_menu"):
        widget.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
        return None
    if widget.property("_cp_installed"):
        return None
    widget.setProperty("_cp_installed", True)
    return _ContextFilter(widget, top, bottom)


def _maybe_install(w, top=(), bottom=()):
    if isinstance(w, _TEXT_TYPES):
        try:
            install_text_context(w, top, bottom)
        except (RuntimeError, TypeError) as exc:
            debug_exception("installing the text context menu", exc)


class _TreeFilter(QObject):
    """Cascade event filter: installs the panel on every text widget that
    exists now or is created later anywhere under the root widget."""

    def __init__(self, root: QWidget, top=(), bottom=()):
        super().__init__(root)
        self._top, self._bottom = top, bottom
        self._seen: set[int] = {id(root)}
        root.installEventFilter(self)
        self._install_tree(root)

    def _install_tree(self, w: QWidget) -> None:
        for c in w.findChildren(QWidget):
            _maybe_install(c, self._top, self._bottom)
            if isinstance(c, QWidget) and id(c) not in self._seen:
                self._seen.add(id(c))
                c.installEventFilter(self)

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.ChildAdded:
            child = event.child()
            if isinstance(child, QWidget) and id(child) not in self._seen:
                self._seen.add(id(child))
                child.installEventFilter(self)
                self._install_tree(child)   # recurse: page subtrees added later
        return False


def install_app_context(root: QWidget, top=(), bottom=()) -> None:
    """Make the context panel the default for EVERY text widget in the app —
    existing and future — by cascading an event filter from `root`.
    No native Qt menus remain on text edits."""
    _TreeFilter(root, top, bottom)


# ============================================================================
# Demo
# ============================================================================
SAMPLE = ("Right-click anywhere. Select some text first to see the selection actions.\n"
          "https://doc.qt.io/qtforpython-6/\n"
          "hello@example.com\n"
          "the quick brown fox jumps over the lazy dog\n"
          "Zebra\napple\nMango")


def demo_qss(t: Theme) -> str:
    return f"""
    QLineEdit, QPlainTextEdit, QListWidget {{
        background:{t.field.name()}; color:{t.text.name()}; border:1px solid {t.border.name()};
        border-radius:14px; padding:8px 12px; selection-background-color:{t.accent.name()};
        selection-color:#ffffff; outline:0;
    }}
    QListWidget::item {{ padding:6px 8px; border-radius:8px; }}
    QListWidget::item:selected {{ background:rgba({t.hover.red()},{t.hover.green()},{t.hover.blue()},{t.hover.alphaF():.2f}); color:{t.text.name()}; }}
    QLabel {{ color:{t.muted.name()}; }}
    """


class Demo(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Context panel")
        self.resize(640, 760)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(10)

        self.line = QLineEdit("Select part of this text and right-click")
        self.edit = QPlainTextEdit(SAMPLE)
        self.label = QLabel("A selectable label: drag over this text, then right-click.")
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.fonts = QListWidget()
        self.fonts.addItems(sorted(set(QFontDatabase.families()))[:120])
        self.fav: set[str] = set()
        self._orig_font = QFont(QApplication.font())

        install_text_context(self.line)
        install_text_context(self.edit, top=lambda: [
            Action("Insert today's date", lambda: (self.edit.setFocus(),
                   self.edit.insertPlainText(time.strftime("%Y-%m-%d"))))])
        install_text_context(self.label)

        self.fonts.setContextMenuPolicy(Qt.CustomContextMenu)
        self.fonts.customContextMenuRequested.connect(self._font_menu)

        for text, w, stretch in (("Single line", self.line, 0), ("Multi line", self.edit, 2),
                                 ("Read-only", self.label, 0), ("App options · right-click a font", self.fonts, 3)):
            cap = QLabel(text)
            lay.addWidget(cap)
            lay.addWidget(w, stretch)

        ThemeManager.instance().changed.connect(self._retheme)
        self._retheme()

    # ---- app-specific actions (the "options the app serves") --------------
    def _font_menu(self, pos: QPoint):
        item = self.fonts.itemAt(pos)
        if item is None:
            items = [Action("Show favorites first", lambda: self._sort_favs()),
                     Action("Reset application font", self._reset_font,
                            enabled=QApplication.font() != self._orig_font)]
        else:
            fam = item.text()
            mono = QFontDatabase.isFixedPitch(fam)
            generic = "monospace" if mono else "sans-serif"
            fav = fam in self.fav
            items = [
                Action.header("Font"),
                Action("Copy family name", lambda: clip(fam)),
                Action("Copy as…", submenu=[
                    Action("CSS", lambda: clip(f'font-family: "{fam}", {generic};')),
                    Action("QSS", lambda: clip(f'font-family: "{fam}";')),
                    Action("PySide6", lambda: clip(f'QFont("{fam}", 14)')),
                ]),
                Action("Remove from favorites" if fav else "Add to favorites",
                       lambda: self.fav.symmetric_difference_update({fam}), checked=fav),
                Action("Use as application font", lambda: self._use_font(fam)),
                Action("Reset application font", self._reset_font,
                       enabled=QApplication.font() != self._orig_font),
                Action.sep(),
                Action.header("Name"),
                *os_text_actions(fam),
            ]
        ContextPanel.show_at(items, self.fonts.viewport().mapToGlobal(pos), self.font())

    def _sort_favs(self):
        names = [self.fonts.item(i).text() for i in range(self.fonts.count())]
        names.sort(key=lambda n: (n not in self.fav, n.casefold()))
        self.fonts.clear()
        self.fonts.addItems(names)

    def _use_font(self, fam: str):
        QApplication.setFont(QFont(fam, self._orig_font.pointSize()))

    def _reset_font(self):
        QApplication.setFont(self._orig_font)

    # ---- window-level menu with a Theme submenu ---------------------------
    def contextMenuEvent(self, e):
        tm = ThemeManager.instance()
        theme_items = [Action(label, lambda m=mode: tm.set_mode(m), checked=tm.mode == mode)
                       for mode, label in (("auto", "Follow system"), ("light", "Light"), ("dark", "Dark"))]
        ContextPanel.show_at([Action("Theme", submenu=theme_items),
                              Action.sep(),
                              Action("Quit", QApplication.quit, danger=True)], e.globalPos(), self.font())

    def _retheme(self):
        self.setStyleSheet(demo_qss(theme()))
        self.update()

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), theme().window)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Demo()
    w.show()
    sys.exit(app.exec())
