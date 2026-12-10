"""Motion tokens and an animated hover mixin.

Motion: named durations/easings for micro-interactions.
SmoothHoverMixin: hover/press/focus progress tweened 0->1 via QVariantAnimation;
subclasses read self._hv/_pr/_fr in paintEvent. Snaps (no animation) while the
widget is not yet visible, so initial states never flash.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, Qt, QVariantAnimation


class Motion:
    HOVER_MS, PRESS_MS = 120, 90           # tactile micro-interactions
    ENTER_MS, EXIT_MS, SHIFT_MS = 220, 160, 260
    ENTER = QEasingCurve.Type.OutCubic      # entrances / reveals
    EXIT = QEasingCurve.Type.InCubic        # exits / collapses
    TACTILE = QEasingCurve.Type.OutQuad     # hover / press
    SHIFT = QEasingCurve.Type.InOutCubic    # layout & geometry shifts


def _ms(v: int) -> int:
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        return Motion.HOVER_MS


class SmoothHoverMixin:
    """Mix in *before* the Qt widget class. Reads self._hv/_pr/_ck/_fr in
    paintEvent; each tween calls self.update()."""

    _hv = 0.0   # hover
    _pr = 0.0   # press
    _ck = 0.0   # checked
    _fr = 0.0   # keyboard focus ring

    def _tween(self, name: str, target: float, ms: int,
               curve=Motion.TACTILE) -> None:
        anims = self.__dict__.setdefault("_anims", {})
        anim = anims.get(name)
        if anim is None:
            anim = anims[name] = QVariantAnimation(self)
            anim.valueChanged.connect(lambda v, n=name: self._set_prog(n, float(v)))
        anim.stop()
        ui = getattr(self, "ui", None)
        if ui is not None:
            if ui.reduce_motion:
                ms = 0
            else:
                ms = ui.ms("press_ms" if name == "_pr" else "hover_ms")
        ms = _ms(ms)
        if ms == 0 or not self.isVisible():
            self._set_prog(name, float(target))
            return
        anim.setStartValue(float(getattr(self, name)))
        anim.setEndValue(float(target))
        anim.setDuration(ms)
        anim.setEasingCurve(QEasingCurve(curve))
        anim.start()

    def _set_prog(self, name: str, v: float) -> None:
        setattr(self, name, v)
        self.update()

    def enterEvent(self, e):
        self._tween("_hv", 1.0, Motion.HOVER_MS)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._tween("_hv", 0.0, Motion.HOVER_MS)
        self._tween("_pr", 0.0, Motion.HOVER_MS)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._tween("_pr", 1.0, Motion.PRESS_MS)
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._tween("_pr", 0.0, Motion.PRESS_MS)
        super().mouseReleaseEvent(e)

    def hideEvent(self, e):
        for n in ("_hv", "_pr", "_fr"):
            self._set_prog(n, 0.0)
        super().hideEvent(e)
