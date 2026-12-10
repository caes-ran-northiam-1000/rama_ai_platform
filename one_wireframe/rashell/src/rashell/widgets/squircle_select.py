"""
squircle_select.py - theme-aware squircle dropdown / popup option selector (PySide6)

Drop-in component:

    from squircle_select import SquircleSelect, ThemeManager

    box = SquircleSelect(["Small", "Medium", "Large"], current=1)
    box.currentIndexChanged.connect(print)

    ThemeManager.instance().set_mode("auto" | "light" | "dark")

Features
  * True squircle (superellipse) corners, not plain rounded rects
  * Theme aware: follows the OS light/dark scheme live, or force a mode
  * Hand-painted popup panel with soft layered shadow, fade + slide in
  * Smooth gliding hover highlight, selected row check mark + accent colour
  * Keyboard: Space/Enter/Down open, arrows move, Enter picks, Esc closes
  * Options can carry a right-aligned hint and can be disabled
  * Flips above the field when there is no room below
Run this file directly for a demo.
"""
from __future__ import annotations

import math
import sys
import time
from dataclasses import dataclass
from typing import Any, Iterable

from PySide6.QtCore import (
    QEasingCurve, QObject, QParallelAnimationGroup, QPoint, QPropertyAnimation,
    QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QPainter,
    QPainterPath, QPen,
)
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QVBoxLayout, QWidget

from rashell.diagnostics import debug_exception

# ============================================================================
# Squircle geometry
# ============================================================================
def squircle_path(rect: QRectF, radius: float, n: float = 4.5, steps: int = 18) -> QPainterPath:
    """Rounded rect whose corners are superellipse arcs (|x|^n + |y|^n = r^n).
    Higher n = squarer, 2 = ordinary circle corners. ~4-5 gives the 'iOS' feel."""
    r = max(0.0, min(radius, rect.width() / 2, rect.height() / 2))
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    e = 2.0 / n

    def arc(cx, cy, sx, sy, t0, t1):
        pts = []
        for i in range(steps + 1):
            t = t0 + (t1 - t0) * i / steps
            c = max(0.0, math.cos(t)) ** e
            s = max(0.0, math.sin(t)) ** e
            pts.append((cx + sx * r * c, cy + sy * r * s))
        return pts

    half = math.pi / 2
    pts = (
        arc(x + r, y + r, -1, -1, 0, half)             # top-left     (left  -> top)
        + arc(x + w - r, y + r, +1, -1, half, 0)       # top-right    (top   -> right)
        + arc(x + w - r, y + h - r, +1, +1, 0, half)   # bottom-right (right -> bottom)
        + arc(x + r, y + h - r, -1, +1, half, 0)       # bottom-left  (bottom-> left)
    )
    path = QPainterPath()
    path.moveTo(*pts[0])
    for px, py in pts[1:]:
        path.lineTo(px, py)
    path.closeSubpath()
    return path


# ============================================================================
# Theme
# ============================================================================
@dataclass(frozen=True)
class Theme:
    name: str
    window: QColor
    surface: QColor      # popup panel
    field: QColor        # the closed selector
    border: QColor
    text: QColor
    muted: QColor
    accent: QColor
    hover: QColor
    shadow: int          # peak shadow alpha per layer


LIGHT = Theme("light", QColor("#f3f3f6"), QColor("#ffffff"), QColor("#ffffff"),
              QColor("#d9d9e0"), QColor("#1c1c21"), QColor("#7a7a85"),
              QColor("#4c6ef5"), QColor("#eef0fb"), 14)
DARK = Theme("dark", QColor("#141417"), QColor("#232328"), QColor("#2a2a30"),
             QColor("#3b3b44"), QColor("#ececf2"), QColor("#9a9aa7"),
             QColor("#8097ff"), QColor("#33333d"), 40)


class ThemeManager(QObject):
    """Singleton. mode: 'auto' (follow OS), 'light' or 'dark'."""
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
        hints = QGuiApplication.styleHints()
        sig = getattr(hints, "colorSchemeChanged", None)
        if sig is not None:                                  # Qt >= 6.5
            sig.connect(lambda *_: self.changed.emit())

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        if mode in ("auto", "light", "dark") and mode != self._mode:
            self._mode = mode
            self.changed.emit()

    @staticmethod
    def _system_dark() -> bool:
        try:
            scheme = QGuiApplication.styleHints().colorScheme()
            if scheme != Qt.ColorScheme.Unknown:
                return scheme == Qt.ColorScheme.Dark
        except (AttributeError, RuntimeError) as exc:
            debug_exception("reading the system color scheme in selection popup", exc)
        return QGuiApplication.palette().window().color().lightness() < 128

    @property
    def theme(self) -> Theme:
        if self._mode == "light":
            return LIGHT
        if self._mode == "dark":
            return DARK
        return DARK if self._system_dark() else LIGHT


def theme() -> Theme:
    return ThemeManager.instance().theme


# ============================================================================
# Option model
# ============================================================================
@dataclass
class Option:
    text: str
    value: Any = None
    hint: str = ""
    enabled: bool = True

    @staticmethod
    def of(x) -> "Option":
        if isinstance(x, Option):
            return x
        if isinstance(x, (tuple, list)):
            return Option(*x)
        return Option(str(x), x)


# ============================================================================
# Popup panel (painted by hand: one widget, no child widgets)
# ============================================================================
class SquirclePopup(QWidget):
    chosen = Signal(int)
    closed = Signal()

    MARGIN = 20        # room for the shadow
    PAD = 6
    ROW_H = 38
    RADIUS = 20
    ROW_RADIUS = 13

    def __init__(self, options: list[Option], current: int, font: QFont):
        super().__init__(None, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFont(font)

        self.options = options
        self.current = current
        self.hover = current if 0 <= current < len(options) else -1
        self.hy = self._row_top(self.hover) if self.hover >= 0 else 0.0
        self.ha = 1.0 if self.hover >= 0 else 0.0

        self._hy_anim = QVariantAnimation(self, duration=170)
        self._hy_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hy_anim.valueChanged.connect(self._set_hy)
        self._ha_anim = QVariantAnimation(self, duration=140)
        self._ha_anim.valueChanged.connect(self._set_ha)

    # ---- sizing -----------------------------------------------------------
    def content_width(self) -> int:
        fm = QFontMetrics(self.font())
        small = QFontMetrics(self._hint_font())
        w = 0
        for o in self.options:
            row = fm.horizontalAdvance(o.text) + 14 + 40
            if o.hint:
                row += small.horizontalAdvance(o.hint) + 18
            w = max(w, row)
        return w + self.PAD * 2

    def fit(self, min_inner_width: int) -> None:
        inner_w = max(min_inner_width, self.content_width())
        inner_h = len(self.options) * self.ROW_H + self.PAD * 2
        self.resize(inner_w + self.MARGIN * 2, inner_h + self.MARGIN * 2)

    def _hint_font(self) -> QFont:
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
        return f

    def _row_top(self, i: int) -> float:
        return self.MARGIN + self.PAD + i * self.ROW_H

    def _row_rect(self, i: int, y: float | None = None) -> QRectF:
        return QRectF(self.MARGIN + self.PAD, self._row_top(i) if y is None else y,
                      self.width() - 2 * (self.MARGIN + self.PAD), self.ROW_H - 2)

    def _index_at(self, y: float) -> int:
        i = int((y - self.MARGIN - self.PAD) // self.ROW_H)
        return i if 0 <= i < len(self.options) else -1

    # ---- animation plumbing ------------------------------------------------
    def _set_hy(self, v):
        if v is None:
            return
        self.hy = float(v)
        self.update()

    def _set_ha(self, v):
        if v is None:
            return
        self.ha = float(v)
        self.update()

    def _move_hover(self, idx: int):
        if idx == self.hover:
            return
        prev, self.hover = self.hover, idx
        if idx < 0:
            self._ha_anim.stop()
            self._ha_anim.setStartValue(self.ha)
            self._ha_anim.setEndValue(0.0)
            self._ha_anim.start()
            return
        target = self._row_top(idx)
        if prev < 0 or self.ha < 0.05:
            self.hy = target
            self._hy_anim.stop()
        else:
            self._hy_anim.stop()
            self._hy_anim.setStartValue(self.hy)
            self._hy_anim.setEndValue(target)
            self._hy_anim.start()
        self._ha_anim.stop()
        self._ha_anim.setStartValue(self.ha)
        self._ha_anim.setEndValue(1.0)
        self._ha_anim.start()

    # ---- show / hide -------------------------------------------------------
    def popup_at(self, pos: QPoint):
        self.setWindowOpacity(0.0)
        start = QPoint(pos.x(), pos.y() - 6)
        self.move(start)
        self.show()
        self.setFocus()
        fade = QPropertyAnimation(self, b"windowOpacity", self, duration=140)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        slide = QPropertyAnimation(self, b"pos", self, duration=190)
        slide.setStartValue(start)
        slide.setEndValue(pos)
        slide.setEasingCurve(QEasingCurve.OutCubic)
        self._in = QParallelAnimationGroup(self)
        self._in.addAnimation(fade)
        self._in.addAnimation(slide)
        self._in.start()
        # seed the hover highlight under the pointer right away
        QTimer.singleShot(0, self._seed_hover)

    def _seed_hover(self) -> None:
        try:
            local = self.mapFromGlobal(QCursor.pos())
            i = self._index_at(local.y())
            if i >= 0 and self.options[i].enabled:
                self._move_hover(i)
        except RuntimeError as exc:
            debug_exception("seeding the selection popup hover target", exc)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.closed.emit()
        # Defer the close: calling close() re-entrantly inside hideEvent on a
        # WA_DeleteOnClose popup crashes Qt's hideChildren on macOS.
        QTimer.singleShot(0, self.close)

    # ---- input -------------------------------------------------------------
    def mouseMoveEvent(self, e):
        i = self._index_at(e.position().y())
        if i >= 0 and not self.options[i].enabled:
            i = -1
        self._move_hover(i)

    def leaveEvent(self, _):
        self._move_hover(-1)

    def mouseReleaseEvent(self, e):
        i = self._index_at(e.position().y())
        if 0 <= i and self.options[i].enabled and self._row_rect(i).contains(e.position()):
            self._pick(i)

    def _pick(self, i: int):
        self.chosen.emit(i)
        self.hide()

    def _step(self, d: int):
        n = len(self.options)
        i = self.hover
        for _ in range(n):
            i = (i + d) % n if i >= 0 else (0 if d > 0 else n - 1)
            if self.options[i].enabled:
                self._move_hover(i)
                return

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Down:
            self._step(1)
        elif k == Qt.Key_Up:
            self._step(-1)
        elif k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if self.hover >= 0:
                self._pick(self.hover)
        elif k == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(e)

    # ---- painting ----------------------------------------------------------
    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        m = self.MARGIN
        body = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)

        # layered soft shadow
        layers = 14
        for i in range(layers, 0, -1):
            a = int(t.shadow * (1 - i / layers) ** 2) + 1
            r = body.adjusted(-i * 0.8, -i * 0.8 + 5, i * 0.8, i * 0.8 + 5)
            p.fillPath(squircle_path(r, self.RADIUS + i * 0.8), QColor(0, 0, 0, a))

        panel = squircle_path(body, self.RADIUS)
        p.fillPath(panel, t.surface)
        p.setPen(QPen(t.border, 1))
        p.drawPath(squircle_path(body.adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS))

        main_font, hint_font = self.font(), self._hint_font()
        for i, o in enumerate(self.options):
            r = self._row_rect(i)
            selected = i == self.current
            col = t.accent if selected else t.text
            if not o.enabled:
                col = QColor(t.muted)
                col.setAlphaF(0.55)

            right = r.right() - 14
            if selected:                                   # check mark
                cx, cy = right - 6, r.center().y()
                p.setPen(QPen(t.accent, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPolyline([QRectF(cx - 5, cy, 0, 0).topLeft(),
                                QRectF(cx - 1.5, cy + 3.5, 0, 0).topLeft(),
                                QRectF(cx + 5, cy - 4, 0, 0).topLeft()])
            right -= 22

            if o.hint:
                p.setFont(hint_font)
                p.setPen(t.muted)
                hw = QFontMetrics(hint_font).horizontalAdvance(o.hint)
                p.drawText(QRectF(right - hw, r.top(), hw, r.height()),
                           Qt.AlignVCenter | Qt.AlignRight, o.hint)
                right -= hw + 12

            p.setFont(main_font)
            p.setPen(col)
            fm = QFontMetrics(main_font)
            txt = fm.elidedText(o.text, Qt.ElideRight, int(right - (r.left() + 14)))
            p.drawText(QRectF(r.left() + 14, r.top(), right - r.left() - 14, r.height()),
                       Qt.AlignVCenter | Qt.AlignLeft, txt)


# ============================================================================
# The selector field
# ============================================================================
class SquircleSelect(QWidget):
    currentIndexChanged = Signal(int)
    currentValueChanged = Signal(object)

    H = 42
    RADIUS = 15

    def __init__(self, options: Iterable = (), current: int = -1,
                 placeholder: str = "Select…", parent: QWidget | None = None):
        super().__init__(parent)
        self._options = [Option.of(o) for o in options]
        self._index = current if 0 <= current < len(self._options) else -1
        self.placeholder = placeholder
        self._popup: SquirclePopup | None = None
        self._closed_at = 0.0
        self._hover = False

        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFixedHeight(self.H)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(160)

        self._open_t = 0.0
        self._chev = QVariantAnimation(self, duration=200)
        self._chev.setEasingCurve(QEasingCurve.OutCubic)
        self._chev.valueChanged.connect(self._set_open_t)
        ThemeManager.instance().changed.connect(self.update)

    # ---- public API --------------------------------------------------------
    def setOptions(self, options: Iterable, current: int = -1):
        self._options = [Option.of(o) for o in options]
        self._index = current if 0 <= current < len(self._options) else -1
        self.update()

    def currentIndex(self) -> int:
        return self._index

    def currentText(self) -> str:
        return self._options[self._index].text if self._index >= 0 else ""

    def currentValue(self):
        return self._options[self._index].value if self._index >= 0 else None

    def setCurrentIndex(self, i: int):
        if i == self._index or not (-1 <= i < len(self._options)):
            return
        self._index = i
        self.update()
        self.currentIndexChanged.emit(i)
        self.currentValueChanged.emit(self.currentValue())

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        w = max([fm.horizontalAdvance(o.text) for o in self._options] + [100])
        return QSize(w + 70, self.H)

    # ---- popup -------------------------------------------------------------
    def _set_open_t(self, v):
        self._open_t = float(v)
        self.update()

    def open_popup(self):
        if self._popup is not None or not self._options:
            return
        pop = SquirclePopup(self._options, self._index, self.font())
        pop.fit(self.width())
        gap = 6
        below = self.mapToGlobal(QPoint(0, self.height() + gap))
        x, y = below.x() - pop.MARGIN, below.y() - pop.MARGIN
        screen = self.screen().availableGeometry()
        if y + pop.height() - pop.MARGIN > screen.bottom():              # flip upward
            y = self.mapToGlobal(QPoint(0, 0)).y() - gap - pop.height() + pop.MARGIN
        x = max(screen.left(), min(x, screen.right() - pop.width()))
        pop.chosen.connect(self.setCurrentIndex)
        pop.closed.connect(self._on_closed)
        self._popup = pop
        self._animate_chevron(1.0)
        pop.popup_at(QPoint(x, y))

    def _on_closed(self):
        self._popup = None
        self._closed_at = time.monotonic()
        self._animate_chevron(0.0)

    def _animate_chevron(self, to: float):
        self._chev.stop()
        self._chev.setStartValue(self._open_t)
        self._chev.setEndValue(to)
        self._chev.start()

    # ---- events ------------------------------------------------------------
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and time.monotonic() - self._closed_at > 0.2:
            self.setFocus()
            self.open_popup()

    def enterEvent(self, _):
        self._hover = True
        self.update()

    def leaveEvent(self, _):
        self._hover = False
        self.update()

    def focusInEvent(self, e):
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.update()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Down, Qt.Key_Up):
            self.open_popup()
        else:
            super().keyPressEvent(e)

    # ---- painting ----------------------------------------------------------
    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)

        fill = QColor(t.field)
        if self._hover and self._popup is None:
            fill = fill.lighter(104) if t.name == "dark" else fill.darker(102)
        p.fillPath(squircle_path(r, self.RADIUS), fill)

        active = self.hasFocus() or self._popup is not None
        p.setPen(QPen(t.accent if active else t.border, 1.6 if active else 1))
        p.drawPath(squircle_path(r, self.RADIUS))

        # text
        has = self._index >= 0
        p.setPen(t.text if has else t.muted)
        fm = QFontMetrics(self.font())
        label = self.currentText() if has else self.placeholder
        tr = QRectF(18, 0, self.width() - 18 - 46, self.height())
        p.drawText(tr, Qt.AlignVCenter | Qt.AlignLeft,
                   fm.elidedText(label, Qt.ElideRight, int(tr.width())))

        # chevron (rotates 180 degrees while open)
        p.save()
        p.translate(self.width() - 26, self.height() / 2)
        p.rotate(180 * self._open_t)
        p.setPen(QPen(t.accent if active else t.muted, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QRectF(-5, -2.5, 0, 0).topLeft(), QRectF(0, 2.5, 0, 0).topLeft(),
                        QRectF(5, -2.5, 0, 0).topLeft()])
        p.restore()


# ============================================================================
# Demo
# ============================================================================
class Demo(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Squircle select")
        self.resize(460, 460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(36, 32, 36, 32)
        lay.setSpacing(8)

        self._labels: list[QLabel] = []
        def row(title, widget):
            lab = QLabel(title)
            self._labels.append(lab)
            lay.addSpacing(8)
            lay.addWidget(lab)
            lay.addWidget(widget)

        self.mode = SquircleSelect([("Follow system", "auto"), ("Light", "light"), ("Dark", "dark")], 0)
        self.mode.currentValueChanged.connect(ThemeManager.instance().set_mode)
        row("Theme", self.mode)

        row("Model", SquircleSelect([
            Option("Fast", "fast", "low latency"),
            Option("Balanced", "bal", "default"),
            Option("Thorough", "deep", "slow"),
            Option("Experimental", "x", "unavailable", enabled=False),
        ], 1))

        row("Sort notes by", SquircleSelect(
            ["Last edited", "Date created", "Title A–Z", "Pinned first", "Word count"], placeholder="Choose order"))

        row("Empty example", SquircleSelect([], placeholder="No options yet"))
        lay.addStretch(1)

        ThemeManager.instance().changed.connect(self._retheme)
        self._retheme()

    def _retheme(self):
        t = theme()
        for lab in self._labels:
            lab.setStyleSheet(f"color:{t.muted.name()}; font-size:12px; font-weight:600;")
        self.update()

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), theme().window)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Demo()
    w.show()
    sys.exit(app.exec())
