"""HoverButton — self-painting animated button.

variant: ghost | outline | card | float | accent
Reads self._hv/_pr/_ck progress from SmoothHoverMixin in paintEvent.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette
from PySide6.QtWidgets import QPushButton

from rashell.theming.motion import Motion, SmoothHoverMixin
from ..style.tokens import Radius


def _css_rgb(c, alpha=255):
    col = QColor(c) if isinstance(c, str) else c
    col.setAlpha(alpha)
    return col


class HoverButton(SmoothHoverMixin, QPushButton):
    def __init__(self, text: str = "", variant: str = "ghost",
                 radius: int = Radius.MD, parent=None, *, ui=None):
        super().__init__(text, parent)
        self.ui = ui
        if ui is not None:
            ui.watch(self, self.update)
        self._variant, self._radius = variant, radius
        self._style = {}
        self.toggled.connect(lambda on: self._tween("_ck", 1.0 if on else 0.0, Motion.HOVER_MS))
        self._ck = 1.0 if self.isChecked() else 0.0

    def set_style(self, style: dict) -> None:
        """Theme token map: fill, fill_hover, fill_press, line, accent, muted, text."""
        self._style = dict(style or {})
        self.update()

    def paintEvent(self, ev):
        if self.width() <= 0 or self.height() <= 0:
            return
        st = self._style
        def col(key, default="#888888"):
            return QColor(st.get(key, default))
        h, pr, ck, v = self._hv, self._pr, self._ck, self._variant

        def lerp(a, b, t):
            return QColor(int(a.red() + (b.red() - a.red()) * t),
                          int(a.green() + (b.green() - a.green()) * t),
                          int(a.blue() + (b.blue() - a.blue()) * t),
                          int(a.alpha() + (b.alpha() - a.alpha()) * t))

        clear = col("fill_hover"); clear.setAlpha(0)
        fill_hover, fill_press = col("fill_hover"), col("fill_press")
        line, accent, muted = col("line"), col("accent"), col("muted")
        border = None
        if v == "accent":
            base = accent
            fill = lerp(base, base.lighter(112), h)
            fill = lerp(fill, base.darker(108), pr)
        elif v == "card":
            fill = lerp(col("fill"), fill_hover, h)
            fill = lerp(fill, fill_press, pr)
            border = lerp(line, muted, h * 0.6)
        elif v == "float":
            win = self.palette().color(QPalette.ColorRole.Window)
            fill = lerp(win, fill_press, h)
            fill = lerp(fill, fill_hover, pr)
            border = lerp(line, muted, h * 0.5)
        elif v == "outline":
            fill = lerp(clear, fill_hover, h)
            fill = lerp(fill, fill_press, pr)
            border = lerp(line, accent, ck)
        else:  # ghost
            fill = lerp(clear, fill_hover, h)
            fill = lerp(fill, fill_press, pr)
        if not self.isEnabled():
            fill.setAlphaF(fill.alphaF() * 0.5)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if v == "accent":
            r = r.adjusted(pr * 0.75, pr * 0.75, -pr * 0.75, -pr * 0.75)
        rad = r.height() / 2 if self._radius == Radius.PILL else min(float(self._radius), r.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillPath(path, fill)
        if border is not None:
            p.strokePath(path, __import__("PySide6.QtGui", fromlist=["QPen"]).QPen(border, 1))
        # text
        p.setPen(self.palette().color(QPalette.ColorRole.ButtonText)
                 if v != "accent" else self.palette().color(QPalette.ColorRole.HighlightedText))
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), self.text())
        p.end()
