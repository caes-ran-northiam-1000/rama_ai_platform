"""
font_browser.py - render every font the OS makes available, with a themed
right-click context menu panel (PySide6)

    from font_browser import FontBrowser, RoundedMenu, MenuItem, ThemeManager

    browser = FontBrowser()          # a QWidget; drop it anywhere
    browser.show()

Reusable pieces
  * FontBrowser     - search, filter chips (All / Monospace / Proportional /
                      Favorites / Script), live preview text + size slider,
                      every row rendered in its own typeface, per-family
                      style chips (Regular, Bold Italic...) in their own style
  * RoundedMenu     - hand-painted squircle context menu: soft shadow, gliding
                      hover pill, check marks, hints, separators, danger rows,
                      keyboard nav, flips at screen edges
  * ThemeManager    - 'auto' (follows OS live) / 'light' / 'dark'

Right-click on: a font row (copy name / CSS / QSS / PySide6 snippet, favorite,
use as app font), empty list space, or the preview text field (edit menu).
Run this file directly for the demo.
"""
from __future__ import annotations

import math
import sys
import time
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import (
    QAbstractListModel, QEasingCurve, QEvent, QModelIndex, QObject, QParallelAnimationGroup,
    QPoint, QPropertyAnimation, QRectF, QSettings, QSize, Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetrics, QGuiApplication, QKeySequence, QPainter,
    QPainterPath, QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListView, QPushButton, QSlider, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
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
        out = []
        for i in range(steps + 1):
            t = t0 + (t1 - t0) * i / steps
            out.append((cx + sx * r * max(0.0, math.cos(t)) ** e,
                        cy + sy * r * max(0.0, math.sin(t)) ** e))
        return out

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
            debug_exception("reading the system color scheme in font browser", exc)
        return DARK if QGuiApplication.palette().window().color().lightness() < 128 else LIGHT


def theme() -> Theme:
    return ThemeManager.instance().theme


def rgba(c: QColor, a: float | None = None) -> str:
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alphaF() if a is None else a:.3f})"


# ============================================================================
# RoundedMenu - the themed right-click panel
# ============================================================================
@dataclass
class MenuItem:
    text: str = ""
    callback: Callable[[], None] | None = None
    hint: str = ""
    enabled: bool = True
    checked: bool = False
    danger: bool = False
    separator: bool = False

    @staticmethod
    def sep() -> "MenuItem":
        return MenuItem(separator=True)


class RoundedMenu(QWidget):
    MARGIN, PAD, ROW_H, SEP_H = 20, 6, 32, 11
    RADIUS, ROW_R = 16, 10
    _open: "RoundedMenu | None" = None          # keeps the popup alive

    def __init__(self, items: list[MenuItem], font: QFont):
        super().__init__(None, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFont(font)
        self.items = items
        self.checks = any(i.checked for i in items)

        m, y, self.rows = self.MARGIN, self.MARGIN + self.PAD, []
        for it in items:
            h = self.SEP_H if it.separator else self.ROW_H
            self.rows.append((y, h))
            y += h
        fm, small = QFontMetrics(font), QFontMetrics(self._hint_font())
        w = 190
        for it in items:
            if it.separator:
                continue
            row = fm.horizontalAdvance(it.text) + 36 + (24 if self.checks else 0)
            if it.hint:
                row += small.horizontalAdvance(it.hint) + 28
            w = max(w, row)
        self.resize(w + self.PAD * 2 + m * 2, y + self.PAD + m)

        self.hover, self.hy, self.ha = -1, 0.0, 0.0
        self._hy = QVariantAnimation(self, duration=150)
        self._hy.setEasingCurve(QEasingCurve.OutCubic)
        self._hy.valueChanged.connect(lambda v: self._set("hy", v))
        self._ha = QVariantAnimation(self, duration=130)
        self._ha.valueChanged.connect(lambda v: self._set("ha", v))
        self._t0 = time.monotonic()

    # ---- helpers ----------------------------------------------------------
    def _hint_font(self) -> QFont:
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
        return f

    def _set(self, name, v):
        setattr(self, name, float(v))
        self.update()

    def _rect(self, i: int, y: float | None = None) -> QRectF:
        ry, h = self.rows[i]
        return QRectF(self.MARGIN + self.PAD, ry if y is None else y,
                      self.width() - 2 * (self.MARGIN + self.PAD), h - 2)

    def _live(self, i: int) -> bool:
        return 0 <= i < len(self.items) and not self.items[i].separator and self.items[i].enabled

    def _index_at(self, y: float) -> int:
        for i, (ry, h) in enumerate(self.rows):
            if ry <= y < ry + h:
                return i if self._live(i) else -1
        return -1

    def _move_hover(self, i: int):
        if i == self.hover:
            return
        prev, self.hover = self.hover, i
        if i < 0:
            self._ha.stop(); self._ha.setStartValue(self.ha); self._ha.setEndValue(0.0); self._ha.start()
            return
        if prev < 0 or self.ha < 0.05:
            self.hy = self.rows[i][0]; self._hy.stop()
        else:
            self._hy.stop(); self._hy.setStartValue(self.hy)
            self._hy.setEndValue(float(self.rows[i][0])); self._hy.start()
        self._ha.stop(); self._ha.setStartValue(self.ha); self._ha.setEndValue(1.0); self._ha.start()

    # ---- showing ----------------------------------------------------------
    @classmethod
    def show_at(cls, items: list[MenuItem], global_pos: QPoint, font: QFont | None = None):
        if cls._open is not None:
            cls._open.close()
        menu = cls(items, font or QApplication.font())
        cls._open = menu
        scr = (QApplication.screenAt(global_pos) or QApplication.primaryScreen()).availableGeometry()
        m = cls.MARGIN
        x, y = global_pos.x() - m + 2, global_pos.y() - m + 2
        if x + menu.width() - m > scr.right():
            x = global_pos.x() - menu.width() + m - 2
        if y + menu.height() - m > scr.bottom():
            y = global_pos.y() - menu.height() + m - 2
        x, y = max(scr.left() - m, x), max(scr.top() - m, y)
        menu.setWindowOpacity(0.0)
        start = QPoint(x, y - 5)
        menu.move(start)
        menu.show()
        menu.setFocus()
        fade = QPropertyAnimation(menu, b"windowOpacity", menu, duration=120)
        fade.setStartValue(0.0); fade.setEndValue(1.0)
        slide = QPropertyAnimation(menu, b"pos", menu, duration=170)
        slide.setStartValue(start); slide.setEndValue(QPoint(x, y))
        slide.setEasingCurve(QEasingCurve.OutCubic)
        menu._in = QParallelAnimationGroup(menu)
        menu._in.addAnimation(fade); menu._in.addAnimation(slide)
        menu._in.start()
        return menu

    def hideEvent(self, e):
        super().hideEvent(e)
        if RoundedMenu._open is self:
            RoundedMenu._open = None
        self.close()

    # ---- input ------------------------------------------------------------
    def mouseMoveEvent(self, e):
        self._move_hover(self._index_at(e.position().y()))

    def leaveEvent(self, _):
        self._move_hover(-1)

    def mouseReleaseEvent(self, e):
        if time.monotonic() - self._t0 < 0.18:        # ignore the opening right-click release
            return
        i = self._index_at(e.position().y())
        if i >= 0:
            self._trigger(i)

    def _trigger(self, i: int):
        cb = self.items[i].callback
        self.hide()
        if cb:
            QTimer.singleShot(0, cb)

    def _step(self, d: int):
        n, i = len(self.items), self.hover
        for _ in range(n):
            i = (i + d) % n if i >= 0 else (0 if d > 0 else n - 1)
            if self._live(i):
                self._move_hover(i)
                return

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Down: self._step(1)
        elif k == Qt.Key_Up: self._step(-1)
        elif k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.hover >= 0: self._trigger(self.hover)
        elif k == Qt.Key_Escape: self.hide()
        else: super().keyPressEvent(e)

    # ---- painting ---------------------------------------------------------
    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        m = self.MARGIN
        body = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
        layers = 14
        for i in range(layers, 0, -1):
            a = int(t.shadow * (1 - i / layers) ** 2) + 1
            r = body.adjusted(-i * .8, -i * .8 + 5, i * .8, i * .8 + 5)
            p.fillPath(squircle_path(r, self.RADIUS + i * .8), QColor(0, 0, 0, a))
        p.fillPath(squircle_path(body, self.RADIUS), t.surface)
        p.setPen(QPen(t.border, 1))
        p.drawPath(squircle_path(body.adjusted(.5, .5, -.5, -.5), self.RADIUS))

        if self.ha > 0.01:
            hc = QColor(t.hover)
            hc.setAlphaF(min(1.0, hc.alphaF() * self.ha))
            h_rect = QRectF(self.MARGIN + self.PAD, self.hy, body.width() - 2 * self.PAD, self.ROW_H - 2)
            p.fillPath(squircle_path(h_rect, self.ROW_R), hc)

        font, hfont = self.font(), self._hint_font()
        for i, it in enumerate(self.items):
            r = self._rect(i)
            if it.separator:
                p.setPen(QPen(t.border, 1))
                p.drawLine(r.left() + 10, r.center().y(), r.right() - 10, r.center().y())
                continue
            col = t.danger if it.danger else t.text
            if not it.enabled:
                col = QColor(t.muted); col.setAlphaF(0.55)
            x = r.left() + 14
            if self.checks:
                if it.checked:
                    cx, cy = x + 6, r.center().y()
                    p.setPen(QPen(t.accent, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    p.drawPolyline([QRectF(cx - 5, cy, 0, 0).topLeft(), QRectF(cx - 1.5, cy + 3.5, 0, 0).topLeft(),
                                    QRectF(cx + 5, cy - 4, 0, 0).topLeft()])
                x += 24
            right = r.right() - 14
            if it.hint:
                p.setFont(hfont); p.setPen(t.muted)
                hw = QFontMetrics(hfont).horizontalAdvance(it.hint)
                p.drawText(QRectF(right - hw, r.top(), hw, r.height()), Qt.AlignVCenter | Qt.AlignRight, it.hint)
                right -= hw + 14
            p.setFont(font); p.setPen(col)
            p.drawText(QRectF(x, r.top(), right - x, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetrics(font).elidedText(it.text, Qt.ElideRight, int(right - x)))


# ============================================================================
# Font list: model + delegate + view
# ============================================================================
class FontModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[str] = []

    def set_rows(self, rows: list[str]):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if index.isValid() and role in (Qt.DisplayRole, Qt.UserRole):
            return self.rows[index.row()]
        return None


class FontDelegate(QStyledItemDelegate):
    RADIUS = 12

    def sizeHint(self, option, index):
        return QSize(0, option.widget.row_height())

    def paint(self, p: QPainter, option, index):
        view: FontListView = option.widget
        t = theme()
        family = index.data()
        selected = bool(option.state & QStyle.State_Selected)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(option.rect).adjusted(6, 2, -6, -2)
        pill = QPainterPath()
        pill.addRoundedRect(rect, self.RADIUS, self.RADIUS)

        h = view.hover_strength(index.row())
        if h > 0.001:
            hc = QColor(t.hover)
            hc.setAlphaF(min(1.0, hc.alphaF() * h * (1.6 if view.is_pressed(index.row()) else 1.0)))
            p.fillPath(pill, hc)
        if selected:
            f = QColor(t.accent); f.setAlphaF(0.16); p.fillPath(pill, f)
            e = QColor(t.accent); e.setAlphaF(0.4); p.setPen(QPen(e, 1)); p.drawPath(pill)

        x, right = rect.left() + 16, rect.right() - 14
        # right-hand badges
        if family in view.favorites:
            p.setPen(t.accent); p.setFont(QFont(view.font()))
            p.drawText(QRectF(right - 16, rect.top() + 6, 16, 18), Qt.AlignCenter, "★")
            right -= 24
        if view.is_mono(family):
            bf = QFont(view.font()); bf.setPointSizeF(max(7.0, bf.pointSizeF() - 3)); bf.setWeight(QFont.DemiBold)
            p.setFont(bf)
            bw = QFontMetrics(bf).horizontalAdvance("MONO") + 14
            br = QRectF(right - bw, rect.top() + 8, bw, 16)
            bc = QColor(t.muted); bc.setAlphaF(0.18)
            p.setPen(Qt.NoPen); p.setBrush(bc); p.drawRoundedRect(br, 8, 8)
            p.setPen(t.muted); p.drawText(br, Qt.AlignCenter, "MONO")
            right -= bw + 8

        # family name (UI font, small) + sample line in the family's own typeface
        nf = QFont(view.font()); nf.setPointSizeF(max(8.0, nf.pointSizeF() - 1.5))
        p.setFont(nf); p.setPen(t.accent if selected else t.muted)
        p.drawText(QRectF(x, rect.top() + 6, right - x, 18), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(nf).elidedText(family, Qt.ElideRight, int(right - x)))

        sf = QFont(family)
        sf.setPointSizeF(view.sample_size)
        p.setFont(sf); p.setPen(t.text)
        txt = view.sample_text or family
        p.drawText(QRectF(x, rect.top() + 24, rect.right() - 14 - x, rect.height() - 28),
                   Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(sf).elidedText(txt, Qt.ElideRight, int(rect.right() - 14 - x)))
        p.restore()


class FontListView(QListView):
    contextRequested = Signal(int, QPoint)     # row (-1 = empty space), global pos
    copyRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.font_model = FontModel(self)
        self.setModel(self.font_model)
        self.setItemDelegate(FontDelegate(self))
        self.setFrameShape(QFrame.NoFrame)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setUniformItemSizes(True)               # keeps 1000+ fonts fast
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.viewport().setAutoFillBackground(False)
        self.setStyleSheet("QListView{background:transparent;outline:0;}")

        self.sample_text = "The quick brown fox jumps over the lazy dog 0123456789"
        self.sample_size = 18.0
        self.favorites: set[str] = set()
        self._mono: dict[str, bool] = {}
        self._hover = self._pressed = -1
        self._alpha: dict[int, float] = {}
        self._anims: dict[int, QVariantAnimation] = {}

    def row_height(self) -> int:
        return 40 + int(self.sample_size * 1.55)

    def is_mono(self, family: str) -> bool:
        if family not in self._mono:
            self._mono[family] = QFontDatabase.isFixedPitch(family)
        return self._mono[family]

    def refresh_layout(self):
        self.scheduleDelayedItemsLayout()
        self.viewport().update()

    def reset_rows(self, rows: list[str]):
        for a in self._anims.values():
            a.stop()
        self._alpha.clear(); self._anims.clear(); self._hover = -1
        self.font_model.set_rows(rows)

    # hover animation state
    def hover_strength(self, row: int) -> float:
        return self._alpha.get(row, 0.0)

    def is_pressed(self, row: int) -> bool:
        return row == self._pressed and row == self._hover

    def _fade(self, row: int, to: float):
        if row < 0:
            return
        a = self._anims.get(row)
        if a is None:
            a = QVariantAnimation(self)
            a.valueChanged.connect(lambda v, r=row: self._set_alpha(r, float(v)))
            self._anims[row] = a
        a.stop(); a.setDuration(140 if to else 220)
        a.setStartValue(self._alpha.get(row, 0.0)); a.setEndValue(float(to)); a.start()

    def _set_alpha(self, row, v):
        self._alpha[row] = v
        idx = self.font_model.index(row, 0)
        if idx.isValid():
            self.viewport().update(self.visualRect(idx))

    def _set_hover(self, row: int):
        if row != self._hover:
            self._fade(self._hover, 0.0)
            self._hover = row
            self._fade(row, 1.0)

    def mouseMoveEvent(self, e):
        idx = self.indexAt(e.position().toPoint())
        self._set_hover(idx.row() if idx.isValid() else -1)
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._set_hover(-1)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        idx = self.indexAt(e.position().toPoint())
        self._pressed = idx.row() if idx.isValid() else -1
        self.viewport().update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._pressed = -1
        self.viewport().update()
        super().mouseReleaseEvent(e)

    def wheelEvent(self, e):
        super().wheelEvent(e)
        idx = self.indexAt(self.viewport().mapFromGlobal(self.cursor().pos()))
        self._set_hover(idx.row() if idx.isValid() else -1)

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.Copy):
            self.copyRequested.emit()
        else:
            super().keyPressEvent(e)

    def contextMenuEvent(self, e):
        idx = self.indexAt(e.pos())
        if idx.isValid():
            self.setCurrentIndex(idx)
        self.contextRequested.emit(idx.row() if idx.isValid() else -1, e.globalPos())
        e.accept()

    def current_family(self) -> str | None:
        i = self.currentIndex()
        return i.data() if i.isValid() else None


# ============================================================================
# Style chips for the selected family (each chip drawn in its own style)
# ============================================================================
class StylesPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(128)
        self.family = ""
        self.mono = False

    def set_family(self, family: str | None, mono: bool = False):
        self.family, self.mono = family or "", mono
        self.update()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.fillPath(squircle_path(r, 18), t.surface)
        p.setPen(QPen(t.border, 1)); p.drawPath(squircle_path(r, 18))
        if not self.family:
            p.setPen(t.muted)
            p.drawText(r, Qt.AlignCenter, "Select a font to see its styles")
            return
        styles = QFontDatabase.styles(self.family)
        scripts = [QFontDatabase.writingSystemName(w) for w in QFontDatabase.writingSystems(self.family)]
        info = (f"{'Monospace' if self.mono else 'Proportional'}  ·  {len(styles)} style"
                f"{'' if len(styles) == 1 else 's'}  ·  " + ", ".join(scripts[:6]) + ("…" if len(scripts) > 6 else ""))
        hf = QFont(self.family); hf.setPointSizeF(15); hf.setWeight(QFont.DemiBold)
        p.setFont(hf); p.setPen(t.text)
        p.drawText(QRectF(18, 10, r.width() - 24, 26), Qt.AlignVCenter | Qt.AlignLeft, self.family)
        sf = QFont(self.font()); sf.setPointSizeF(max(8.0, sf.pointSizeF() - 1.5))
        p.setFont(sf); p.setPen(t.muted)
        p.drawText(QRectF(18, 36, r.width() - 24, 18), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(sf).elidedText(info, Qt.ElideRight, int(r.width() - 36)))

        x, y, h = 18.0, 64.0, 30.0
        for s in styles:
            f = QFontDatabase.font(self.family, s, 12)
            f.setPointSizeF(12)
            fm = QFontMetrics(f)
            w = fm.horizontalAdvance(s) + 28
            if x + w > r.width() - 14:
                x, y = 18.0, y + h + 8
            if y + h > r.height():
                break
            chip = QRectF(x, y, w, h)
            c = QColor(t.accent); c.setAlphaF(0.12)
            p.setPen(QPen(t.border, 1)); p.setBrush(c)
            p.drawRoundedRect(chip, h / 2, h / 2)
            p.setFont(f); p.setPen(t.text)
            p.drawText(chip, Qt.AlignCenter, s)
            x += w + 8


# ============================================================================
# The browser widget
# ============================================================================
def build_qss(t: Theme) -> str:
    return f"""
    QLineEdit {{
        background:{t.field.name()}; color:{t.text.name()}; border:1px solid {t.border.name()};
        border-radius:16px; padding:0 16px; min-height:36px; selection-background-color:{rgba(t.accent, .35)};
    }}
    QLineEdit:focus {{ border:1.5px solid {t.accent.name()}; }}
    QPushButton[chip="true"] {{
        background:{t.field.name()}; color:{t.muted.name()}; border:1px solid {t.border.name()};
        border-radius:16px; padding:0 15px; min-height:32px; font-weight:500;
    }}
    QPushButton[chip="true"]:hover {{ color:{t.text.name()}; }}
    QPushButton[chip="true"]:checked {{
        background:{rgba(t.accent, .16)}; color:{t.accent.name()}; border:1px solid {rgba(t.accent, .5)};
    }}
    QLabel#count {{ color:{t.muted.name()}; }}
    QSlider::groove:horizontal {{ height:6px; border-radius:3px; background:{t.border.name()}; }}
    QSlider::sub-page:horizontal {{ background:{t.accent.name()}; border-radius:3px; }}
    QSlider::handle:horizontal {{
        background:#ffffff; width:16px; height:16px; margin:-5px 0; border-radius:9px;
        border:1px solid {t.border.name()};
    }}
    """


class FontBrowser(QWidget):
    SAMPLE = "The quick brown fox jumps over the lazy dog 0123456789"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("System fonts")
        self.resize(820, 780)
        self._settings = QSettings("PySideDemo", "FontBrowser")
        self._original_app_font = QFont(QApplication.font())
        self._mode = "all"
        self._ws = QFontDatabase.WritingSystem.Any

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # search + preview text
        row = QHBoxLayout(); row.setSpacing(10)
        self.search = QLineEdit(); self.search.setPlaceholderText("Search fonts")
        self.search.setClearButtonEnabled(True)
        self.preview = QLineEdit(self.SAMPLE); self.preview.setPlaceholderText("Preview text")
        self.preview.setContextMenuPolicy(Qt.CustomContextMenu)
        self.preview.customContextMenuRequested.connect(self._preview_menu)
        row.addWidget(self.search, 2); row.addWidget(self.preview, 3)
        root.addLayout(row)

        # chips + size
        chips = QHBoxLayout(); chips.setSpacing(8)
        self.group = QButtonGroup(self); self.group.setExclusive(True)
        for key, label in (("all", "All"), ("mono", "Monospace"), ("prop", "Proportional"), ("fav", "Favorites")):
            b = QPushButton(label); b.setProperty("chip", True); b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor); b.setFocusPolicy(Qt.NoFocus)
            b.setChecked(key == "all")
            b.clicked.connect(lambda _=False, k=key: self._set_mode(k))
            self.group.addButton(b); chips.addWidget(b)
        self.script_btn = QPushButton("Script: Any"); self.script_btn.setProperty("chip", True)
        self.script_btn.setCursor(Qt.PointingHandCursor); self.script_btn.setFocusPolicy(Qt.NoFocus)
        self.script_btn.clicked.connect(self._script_menu)
        chips.addWidget(self.script_btn)
        self.theme_btn = QPushButton("Theme"); self.theme_btn.setProperty("chip", True)
        self.theme_btn.setCursor(Qt.PointingHandCursor); self.theme_btn.setFocusPolicy(Qt.NoFocus)
        self.theme_btn.clicked.connect(self._theme_menu)
        chips.addWidget(self.theme_btn)
        chips.addStretch(1)
        self.size_label = QLabel("18 pt"); self.size_label.setObjectName("count")
        self.slider = QSlider(Qt.Horizontal); self.slider.setRange(8, 72); self.slider.setValue(18)
        self.slider.setFixedWidth(150)
        chips.addWidget(self.slider); chips.addWidget(self.size_label)
        root.addLayout(chips)

        self.count = QLabel(""); self.count.setObjectName("count")
        root.addWidget(self.count)

        self.view = FontListView()
        self.view.favorites = set(self._fav_list())
        root.addWidget(self.view, 1)
        self.styles = StylesPanel()
        root.addWidget(self.styles)

        self.search.textChanged.connect(self.refresh)
        self.preview.textChanged.connect(self._preview_changed)
        self.slider.valueChanged.connect(self._size_changed)
        self.view.selectionModel().currentChanged.connect(self._selection_changed)
        self.view.contextRequested.connect(self._list_menu)
        self.view.copyRequested.connect(lambda: self._copy(self.view.current_family() or ""))

        ThemeManager.instance().changed.connect(self._retheme)
        self._retheme()
        self.refresh()

    # ---- persistence ------------------------------------------------------
    def _fav_list(self) -> list[str]:
        v = self._settings.value("favorites", [])
        return [v] if isinstance(v, str) else list(v or [])

    def _save_favs(self):
        self._settings.setValue("favorites", sorted(self.view.favorites))

    # ---- filtering --------------------------------------------------------
    def _set_mode(self, mode: str):
        self._mode = mode
        self.refresh()

    def refresh(self):
        q = self.search.text().strip().lower()
        out = []
        for f in QFontDatabase.families(self._ws):
            if f.startswith("@") or (q and q not in f.lower()):
                continue
            if self._mode == "mono" and not self.view.is_mono(f): continue
            if self._mode == "prop" and self.view.is_mono(f): continue
            if self._mode == "fav" and f not in self.view.favorites: continue
            out.append(f)
        keep = self.view.current_family()
        self.view.reset_rows(out)
        self.count.setText(f"{len(out)} font{'' if len(out) == 1 else 's'}")
        if keep in out:
            self.view.setCurrentIndex(self.view.font_model.index(out.index(keep), 0))
        else:
            self.styles.set_family(None)

    def _preview_changed(self, text: str):
        self.view.sample_text = text
        self.view.viewport().update()

    def _size_changed(self, v: int):
        self.view.sample_size = float(v)
        self.size_label.setText(f"{v} pt")
        self.view.refresh_layout()

    def _selection_changed(self, cur, _):
        fam = cur.data() if cur.isValid() else None
        self.styles.set_family(fam, self.view.is_mono(fam) if fam else False)

    # ---- theme ------------------------------------------------------------
    def _retheme(self):
        self.setStyleSheet(build_qss(theme()))
        self.update()
        self.view.viewport().update()
        self.styles.update()

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), theme().window)

    # ---- clipboard helpers ------------------------------------------------
    @staticmethod
    def _copy(text: str):
        if text:
            QApplication.clipboard().setText(text)

    # ---- context menus ----------------------------------------------------
    def _list_menu(self, row: int, gpos: QPoint):
        copy_hint = QKeySequence(QKeySequence.Copy).toString(QKeySequence.NativeText)
        changed = QApplication.font() != self._original_app_font
        reset = MenuItem("Reset application font", self._reset_app_font, enabled=changed)
        if row < 0:
            items = [
                MenuItem("Show all fonts", lambda: self._press_chip(0)),
                MenuItem("Show favorites only", lambda: self._press_chip(3), enabled=bool(self.view.favorites)),
                MenuItem("Clear search", lambda: self.search.clear(), enabled=bool(self.search.text())),
                MenuItem.sep(), reset,
            ]
        else:
            fam = self.view.font_model.rows[row]
            generic = "monospace" if self.view.is_mono(fam) else "sans-serif"
            is_fav = fam in self.view.favorites
            items = [
                MenuItem("Copy family name", lambda: self._copy(fam), hint=copy_hint),
                MenuItem("Copy as CSS", lambda: self._copy(f'font-family: "{fam}", {generic};')),
                MenuItem("Copy as QSS", lambda: self._copy(f'font-family: "{fam}";')),
                MenuItem("Copy as PySide6", lambda: self._copy(f'QFont("{fam}", {int(self.view.sample_size)})')),
                MenuItem.sep(),
                MenuItem("Remove from favorites" if is_fav else "Add to favorites",
                         lambda: self._toggle_fav(fam)),
                MenuItem("Use as application font", lambda: self._use_app_font(fam)),
                reset,
            ]
        RoundedMenu.show_at(items, gpos, self.font())

    def _preview_menu(self, pos: QPoint):
        e = self.preview
        has_sel = e.hasSelectedText()
        items = [
            MenuItem("Cut", e.cut, enabled=has_sel),
            MenuItem("Copy", e.copy, enabled=has_sel),
            MenuItem("Paste", e.paste, enabled=bool(QApplication.clipboard().text())),
            MenuItem.sep(),
            MenuItem("Select all", e.selectAll, enabled=bool(e.text())),
            MenuItem("Reset sample text", lambda: e.setText(self.SAMPLE), enabled=e.text() != self.SAMPLE),
            MenuItem("Clear", e.clear, enabled=bool(e.text()), danger=True),
        ]
        RoundedMenu.show_at(items, e.mapToGlobal(pos), self.font())

    def _script_menu(self):
        items = [MenuItem("Any script", lambda: self._set_ws(QFontDatabase.WritingSystem.Any, "Any"),
                          checked=self._ws == QFontDatabase.WritingSystem.Any), MenuItem.sep()]
        for ws in QFontDatabase.writingSystems():
            name = QFontDatabase.writingSystemName(ws)
            items.append(MenuItem(name, lambda w=ws, n=name: self._set_ws(w, n), checked=self._ws == ws))
        b = self.script_btn
        RoundedMenu.show_at(items, b.mapToGlobal(QPoint(0, b.height() + 6)), self.font())

    def _theme_menu(self):
        tm = ThemeManager.instance()
        items = [MenuItem(label, lambda m=mode: tm.set_mode(m), checked=tm.mode == mode)
                 for mode, label in (("auto", "Follow system"), ("light", "Light"), ("dark", "Dark"))]
        b = self.theme_btn
        RoundedMenu.show_at(items, b.mapToGlobal(QPoint(0, b.height() + 6)), self.font())

    # ---- menu actions -----------------------------------------------------
    def _press_chip(self, i: int):
        self.group.buttons()[i].click()

    def _set_ws(self, ws, name: str):
        self._ws = ws
        self.script_btn.setText(f"Script: {name}")
        self.refresh()

    def _toggle_fav(self, fam: str):
        self.view.favorites.symmetric_difference_update({fam})
        self._save_favs()
        if self._mode == "fav":
            self.refresh()
        else:
            self.view.viewport().update()

    def _use_app_font(self, fam: str):
        QApplication.setFont(QFont(fam, self._original_app_font.pointSize()))
        self._retheme()

    def _reset_app_font(self):
        QApplication.setFont(self._original_app_font)
        self._retheme()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = FontBrowser()
    w.show()
    sys.exit(app.exec())
