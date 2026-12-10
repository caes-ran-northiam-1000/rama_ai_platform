"""Tiny vector icon set drawn with QPainter (no resource files needed).

All glyphs are authored on a 24x24 grid and scaled to the requested size.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Callable, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QGuiApplication, QIcon, QPainter,
                           QPainterPath, QPen, QPixmap, QPolygonF)


def _poly(p: QPainter, *xy: float, closed: bool = False) -> None:
    pts = QPolygonF([QPointF(xy[i], xy[i + 1]) for i in range(0, len(xy), 2)])
    p.drawPolygon(pts) if closed else p.drawPolyline(pts)


def _line(p: QPainter, x1, y1, x2, y2) -> None:
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _plus(p, c):
    _line(p, 12, 5, 12, 19)
    _line(p, 5, 12, 19, 12)


def _slash(p, c):
    p.drawRoundedRect(QRectF(4, 4, 16, 16), 4, 4)
    _line(p, 14, 8, 10, 16)


def _shield_x(p, c):
    path = QPainterPath(QPointF(12, 3))
    path.lineTo(19, 6)
    path.lineTo(19, 11)
    path.cubicTo(19, 15.5, 16, 19, 12, 21)
    path.cubicTo(8, 19, 5, 15.5, 5, 11)
    path.lineTo(5, 6)
    path.closeSubpath()
    p.drawPath(path)
    _line(p, 9.5, 9.5, 14.5, 14.5)
    _line(p, 14.5, 9.5, 9.5, 14.5)


def _pencil(p, c):
    _poly(p, 5, 19, 6, 15, 16, 5, 19, 8, 9, 18, closed=True)
    _line(p, 14, 7, 17, 10)


def _review(p, c):
    path = QPainterPath(QPointF(11, 4))
    path.lineTo(7, 4)
    path.quadTo(4, 4, 4, 7)
    path.lineTo(4, 17)
    path.quadTo(4, 20, 7, 20)
    path.lineTo(15, 20)
    path.quadTo(18, 20, 18, 17)
    path.lineTo(18, 13)
    p.drawPath(path)
    p.drawEllipse(QPointF(15, 9), 3.6, 3.6)
    _line(p, 17.8, 11.8, 20.5, 14.5)


def _close(p, c):
    _line(p, 6, 6, 18, 18)
    _line(p, 18, 6, 6, 18)


def _arrow_up(p, c):
    _line(p, 12, 19, 12, 5)
    _poly(p, 6, 11, 12, 5, 18, 11)


def _stop(p, c):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(c))
    p.drawRoundedRect(QRectF(7, 7, 10, 10), 2.5, 2.5)


def _chevron_down(p, c):
    _poly(p, 6, 9, 12, 15, 18, 9)


def _file(p, c):
    _poly(p, 7, 3, 14, 3, 19, 8, 19, 21, 7, 21, closed=True)
    _poly(p, 14, 3, 14, 8, 19, 8)


def _image(p, c):
    p.drawRoundedRect(QRectF(4, 5, 16, 14), 3, 3)
    p.drawEllipse(QPointF(9, 10), 1.6, 1.6)
    _poly(p, 4.5, 17, 9.5, 13, 13, 16, 15.5, 14, 19.5, 18)


def _check(p, c):
    _poly(p, 5, 12.5, 10, 17, 19, 7)


_DRAW: dict[str, Callable] = {
    "plus": _plus, "slash": _slash, "shield_x": _shield_x, "pencil": _pencil,
    "review": _review, "close": _close, "arrow_up": _arrow_up, "stop": _stop,
    "chevron_down": _chevron_down, "file": _file, "image": _image,
    "check": _check,
}


def _pixmap(name: str, color: str, size: int, stroke: float) -> QPixmap:
    screen = QGuiApplication.primaryScreen()
    dpr = screen.devicePixelRatio() if screen else 1.0
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 24.0, size / 24.0)
    pen = QPen(QColor(color), stroke, Qt.PenStyle.SolidLine,
               Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    _DRAW.get(name, _plus)(p, color)
    p.end()
    return pm


@lru_cache(maxsize=512)
def icon(name: str, color: str = "#6e6e73", size: int = 18,
         stroke: float = 1.8, disabled_color: Optional[str] = None) -> QIcon:
    """Return a QIcon for ``name`` tinted ``color``."""
    ic = QIcon()
    pm = _pixmap(name, color, size, stroke)
    ic.addPixmap(pm, QIcon.Mode.Normal)
    ic.addPixmap(_pixmap(name, disabled_color, size, stroke) if disabled_color else pm,
                 QIcon.Mode.Disabled)
    return ic


def pixmap(name: str, color: str = "#6e6e73", size: int = 18,
           stroke: float = 1.8) -> QPixmap:
    return _pixmap(name, color, size, stroke)
