"""
traffic_lights.py - macOS-style custom painted window buttons (PySide6)

    from traffic_lights import TrafficLights

    lights = TrafficLights()
    lights.bind(window)                  # close / minimise / fullscreen
    # or wire manually:
    lights.closeClicked.connect(...)
    lights.minimizeClicked.connect(...)
    lights.zoomClicked.connect(...)

Behaviour (matches macOS)
  * Hovering the group reveals the glyphs on all three buttons
  * Window inactive -> buttons go grey; hovering colours them again
  * Press: button darkens and squishes; release: springs back with overshoot
    and a soft ripple ring, then the signal fires
  * Release outside the button cancels the click
  * Green glyph shows expand arrows, or shrink arrows while fullscreen
Run this file directly for a demo.
"""
from __future__ import annotations

import sys
from functools import partial

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from rashell.core.colors import best_text_on

# name,       fill,      border,    pressed,   glyph
BUTTONS = [
    ("close",    "#ff5f57", "#e0443e", "#bf4943", "#4d0000"),
    ("minimize", "#febc2e", "#dea123", "#bf9123", "#995700"),
    ("zoom",     "#28c840", "#1aab29", "#1e9a31", "#006500"),
]
INACTIVE = {  # dark UI / light UI
    True:  ("#4d4d52", "#3c3c40", "#5b5b61"),
    False: ("#d0d0d3", "#b9b9bd", "#bdbdc1"),
}


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def mix(c1: QColor, c2: QColor, t: float) -> QColor:
    return QColor(
        int(lerp(c1.red(), c2.red(), t)),
        int(lerp(c1.green(), c2.green(), t)),
        int(lerp(c1.blue(), c2.blue(), t)),
    )


def _anim(parent, ms, curve=QEasingCurve.OutCubic) -> QVariantAnimation:
    a = QVariantAnimation(parent)
    a.setDuration(ms)
    a.setEasingCurve(curve)
    return a


class TrafficLights(QWidget):
    closeClicked = Signal()
    minimizeClicked = Signal()
    zoomClicked = Signal()

    D = 12          # diameter
    GAP = 8         # space between buttons
    PAD = 8

    def __init__(self, parent: QWidget | None = None, *, ui=None):
        super().__init__(parent)
        w = self.PAD * 2 + self.D * 3 + self.GAP * 2
        self.setFixedSize(w, 28)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.ArrowCursor)

        self.fullscreen = False        # switches the green glyph
        self._hover_group = 0.0        # 0..1 glyph/colour reveal
        self._hover_idx = -1
        self._pressed = -1
        self._scale = [1.0, 1.0, 1.0]
        self._ripple = [0.0, 0.0, 0.0]  # 0 = none, 0..1 expanding ring
        self._active_t = 1.0           # 1 = window active, 0 = inactive
        self._button_colors = BUTTONS
        self._inactive_colors = INACTIVE
        if ui is not None:
            ui.watch(self, lambda: self.set_theme_colors(ui.colors))

        self._group_anim = _anim(self, 150)
        self._group_anim.valueChanged.connect(self._set_group)
        self._active_anim = _anim(self, 180)
        self._active_anim.valueChanged.connect(self._set_active)
        self._scale_anims = []
        self._ripple_anims = []
        for i in range(3):
            s = _anim(self, 110)
            s.valueChanged.connect(partial(self._set_scale, i))
            self._scale_anims.append(s)
            r = _anim(self, 420, QEasingCurve.OutQuad)
            r.valueChanged.connect(partial(self._set_ripple, i))
            self._ripple_anims.append(r)

    def set_theme_colors(self, colors) -> None:
        """Use semantic theme roles instead of fixed traffic-light colours."""
        self._button_colors = [
            ("close", colors["danger"], colors["border"], colors["danger"], best_text_on(colors["danger"])),
            ("minimize", colors["warning"], colors["border"], colors["warning"], best_text_on(colors["warning"])),
            ("zoom", colors["success"], colors["border"], colors["success"], best_text_on(colors["success"])),
        ]
        inactive = (colors["card"], colors["border"], colors["hover"])
        self._inactive_colors = {True: inactive, False: inactive}
        self.update()

    # ---- convenience ------------------------------------------------------
    def bind(self, window: QWidget, zoom: str = "fullscreen") -> None:
        """Wire the buttons to a top-level window. zoom: 'fullscreen' | 'maximize'."""
        self.closeClicked.connect(window.close)
        self.minimizeClicked.connect(window.showMinimized)

        def toggle():
            if zoom == "maximize":
                window.showNormal() if window.isMaximized() else window.showMaximized()
            else:
                window.showNormal() if window.isFullScreen() else window.showFullScreen()

        self.zoomClicked.connect(toggle)
        window.installEventFilter(self)
        self._tracked = window

    def eventFilter(self, obj, ev):
        if obj is getattr(self, "_tracked", None) and ev.type() == QEvent.WindowStateChange:
            w = self._tracked
            self.fullscreen = w.isFullScreen() or w.isMaximized()
            self.update()
        return False

    def sizeHint(self) -> QSize:
        return self.size()

    # ---- animation plumbing ----------------------------------------------
    def _set_group(self, v):
        self._hover_group = float(v)
        self.update()

    def _set_active(self, v):
        self._active_t = float(v)
        self.update()

    def _set_scale(self, i, v):
        self._scale[i] = float(v)
        self.update()

    def _set_ripple(self, i, v):
        self._ripple[i] = float(v)
        self.update()

    def _go(self, anim: QVariantAnimation, to: float, cur: float):
        anim.stop()
        anim.setStartValue(float(cur))
        anim.setEndValue(float(to))
        anim.start()

    # ---- geometry ----------------------------------------------------------
    def _center(self, i: int) -> QPointF:
        return QPointF(self.PAD + self.D / 2 + i * (self.D + self.GAP), self.height() / 2)

    def _index_at(self, pos: QPointF) -> int:
        for i in range(3):
            c = self._center(i)
            r = self.D / 2 + self.GAP / 2          # generous hit area, no dead gaps
            if (pos.x() - c.x()) ** 2 + (pos.y() - c.y()) ** 2 <= r * r:
                return i
        return -1

    # ---- events ------------------------------------------------------------
    def enterEvent(self, _):
        self._go(self._group_anim, 1.0, self._hover_group)

    def leaveEvent(self, _):
        self._hover_idx = -1
        if self._pressed < 0:
            self._go(self._group_anim, 0.0, self._hover_group)
        self.update()

    def mouseMoveEvent(self, e):
        idx = self._index_at(e.position())
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.update()
        if self._pressed >= 0:                      # squish only while pointer is on it
            on = idx == self._pressed
            target = 0.84 if on else 1.0
            if abs(self._scale[self._pressed] - target) > 0.01:
                self._go(self._scale_anims[self._pressed], target, self._scale[self._pressed])

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        i = self._index_at(e.position())
        if i < 0:
            return
        self._pressed = i
        self._scale_anims[i].setEasingCurve(QEasingCurve.OutCubic)
        self._scale_anims[i].setDuration(90)
        self._go(self._scale_anims[i], 0.84, self._scale[i])

    def mouseReleaseEvent(self, e):
        i, self._pressed = self._pressed, -1
        if i < 0:
            return
        inside = self._index_at(e.position()) == i
        a = self._scale_anims[i]
        a.setEasingCurve(QEasingCurve.OutBack)       # springy overshoot
        a.setDuration(320)
        self._go(a, 1.0, self._scale[i])
        if inside:
            self._go(self._ripple_anims[i], 1.0, 0.0)
            (self.closeClicked, self.minimizeClicked, self.zoomClicked)[i].emit()
        if not self.underMouse():
            self._go(self._group_anim, 0.0, self._hover_group)

    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange:
            self._go(self._active_anim, 1.0 if self.isActiveWindow() else 0.0, self._active_t)
        super().changeEvent(e)

    # ---- painting ----------------------------------------------------------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        dark = self.palette().window().color().lightness() < 128
        g_fill, g_border, g_press = (QColor(c) for c in self._inactive_colors[dark])

        # colour reveal: active window = full colour; otherwise only while hovered
        color_t = max(self._active_t, self._hover_group)
        glyph_t = self._hover_group

        for i, (name, fill, border, pressed, glyph) in enumerate(self._button_colors):
            c = self._center(i)
            r = self.D / 2

            is_pressed = self._pressed == i and self._hover_idx == i
            f = mix(g_fill, QColor(pressed if is_pressed else fill), color_t)
            b = mix(g_border, QColor(border), color_t)

            # ripple ring
            if 0.0 < self._ripple[i] < 1.0:
                t = self._ripple[i]
                ring = QColor(fill)
                ring.setAlphaF(0.45 * (1 - t))
                p.setPen(QPen(ring, 1.6))
                p.setBrush(Qt.NoBrush)
                rr = r + 1 + 7 * t
                p.drawEllipse(c, rr, rr)

            p.save()
            p.translate(c)
            p.scale(self._scale[i], self._scale[i])
            p.setPen(QPen(b, 0.8))
            p.setBrush(f)
            p.drawEllipse(QPointF(0, 0), r - 0.4, r - 0.4)

            if glyph_t > 0.01:
                gc = QColor(glyph)
                gc.setAlphaF(min(1.0, glyph_t) * (0.92 if is_pressed else 0.8))
                p.setPen(Qt.NoPen)
                self._draw_glyph(p, name, gc)
            p.restore()

    def _draw_glyph(self, p: QPainter, name: str, col: QColor):
        pen = QPen(col, 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        if name == "close":
            p.setPen(pen)
            p.drawLine(QPointF(-2.4, -2.4), QPointF(2.4, 2.4))
            p.drawLine(QPointF(-2.4, 2.4), QPointF(2.4, -2.4))
        elif name == "minimize":
            p.setPen(pen)
            p.drawLine(QPointF(-3.0, 0), QPointF(3.0, 0))
        else:
            p.setBrush(col)
            p.setPen(Qt.NoPen)
            if not self.fullscreen:       # expand: triangles in the outer corners
                a = [(-0.6, -3.0), (3.0, -3.0), (3.0, 0.6)]
                b = [(0.6, 3.0), (-3.0, 3.0), (-3.0, -0.6)]
            else:                         # shrink: triangles pointing at the centre
                a = [(0.9, -3.0), (0.9, -0.9), (3.0, -0.9)]
                b = [(-0.9, 3.0), (-0.9, 0.9), (-3.0, 0.9)]
            for pts in (a, b):
                p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))


# ============================================================================
# Demo: frameless rounded window you can drag, with working lights
# ============================================================================
class Demo(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(560, 340)

        self.lights = TrafficLights(self)
        self.lights.bind(self)
        self.lights.move(12, 8)

        lab = QLabel("Hover the lights, press and drag off to cancel,\nclick the green one for fullscreen.", self)
        lab.setAlignment(Qt.AlignCenter)
        lab.setStyleSheet("color:#9a9aa6; font-size:14px;")
        lay = QVBoxLayout(self)
        lay.addWidget(lab)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        p.fillPath(path, QColor("#1e1e22"))
        p.setPen(QPen(QColor("#38383f"), 1))
        p.drawPath(path)

    def mousePressEvent(self, e):
        if e.position().y() < 44 and self.windowHandle():
            self.windowHandle().startSystemMove()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Demo()
    w.show()
    sys.exit(app.exec())
