"""Animation and motion framework for design systems.

Provides easing functions, transitions, and animation management
for smooth, modern UI animations.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Callable
import re

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QParallelAnimationGroup,
    QPropertyAnimation,
    QSequentialAnimationGroup,
    QVariantAnimation,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

if TYPE_CHECKING:
    from collections.abc import Sequence


class Easing(Enum):
    """Easing functions for animations."""

    LINEAR = QEasingCurve.Linear
    IN_QUAD = QEasingCurve.InQuad
    OUT_QUAD = QEasingCurve.OutQuad
    IN_OUT_QUAD = QEasingCurve.InOutQuad
    IN_CUBIC = QEasingCurve.InCubic
    OUT_CUBIC = QEasingCurve.OutCubic
    IN_OUT_CUBIC = QEasingCurve.InOutCubic
    IN_QUART = QEasingCurve.InQuart
    OUT_QUART = QEasingCurve.OutQuart
    IN_OUT_QUART = QEasingCurve.InOutQuart
    IN_QUINT = QEasingCurve.InQuint
    OUT_QUINT = QEasingCurve.OutQuint
    IN_OUT_QUINT = QEasingCurve.InOutQuint
    IN_SINE = QEasingCurve.InSine
    OUT_SINE = QEasingCurve.OutSine
    IN_OUT_SINE = QEasingCurve.InOutSine
    IN_EXPO = QEasingCurve.InExpo
    OUT_EXPO = QEasingCurve.OutExpo
    IN_OUT_EXPO = QEasingCurve.InOutExpo
    IN_CIRC = QEasingCurve.InCirc
    OUT_CIRC = QEasingCurve.OutCirc
    IN_OUT_CIRC = QEasingCurve.InOutCirc
    IN_BACK = QEasingCurve.InBack
    OUT_BACK = QEasingCurve.OutBack
    IN_OUT_BACK = QEasingCurve.InOutBack
    IN_BOUNCE = QEasingCurve.InBounce
    OUT_BOUNCE = QEasingCurve.OutBounce
    IN_OUT_BOUNCE = QEasingCurve.InOutBounce
    IN_ELASTIC = QEasingCurve.InElastic
    OUT_ELASTIC = QEasingCurve.OutElastic
    IN_OUT_ELASTIC = QEasingCurve.InOutElastic
    OUT_CUBIC_SPLINE = getattr(QEasingCurve, "OutCubicSpline", QEasingCurve.OutCubic)  # Material Design standard
    BEZIER_CURVE = QEasingCurve.BezierSpline  # Custom bezier


@dataclass
class Transition:
    """Configuration for a UI transition."""

    duration_ms: int = 300
    easing: Easing = Easing.OUT_CUBIC
    delay_ms: int = 0


class AnimationManager:
    """Manages animations for widgets with a clean API."""

    def __init__(self, ui=None) -> None:
        self.ui = ui
        self._active_animations: dict[QWidget, list[QAbstractAnimation]] = {}

    def _duration(self, duration_ms: int) -> int:
        return 0 if self.ui is not None and getattr(self.ui, "reduce_motion", False) else max(0, int(duration_ms))

    def _track(self, widget: QWidget, animation: QAbstractAnimation) -> None:
        self._active_animations.setdefault(widget, []).append(animation)
        def finished(w=widget, a=animation) -> None:
            items = self._active_animations.get(w, [])
            if a in items:
                items.remove(a)
            if not items:
                self._active_animations.pop(w, None)
        animation.finished.connect(finished)
        widget.destroyed.connect(lambda *_args, w=widget: self.cancel(w))

    def fade_in(
        self,
        widget: QWidget,
        duration_ms: int = 300,
        easing: Easing = Easing.OUT_CUBIC,
        on_finished: Callable[[], None] | None = None,
    ) -> QPropertyAnimation:
        """Fade in a widget from opacity 0 to 1."""
        animation = self._animate_opacity(
            widget, 0.0, 1.0, duration_ms, easing, on_finished
        )
        animation.start()
        return animation

    def fade_out(
        self,
        widget: QWidget,
        duration_ms: int = 300,
        easing: Easing = Easing.OUT_CUBIC,
        on_finished: Callable[[], None] | None = None,
    ) -> QPropertyAnimation:
        """Fade out a widget from opacity 1 to 0."""
        animation = self._animate_opacity(
            widget, 1.0, 0.0, duration_ms, easing, on_finished
        )
        animation.start()
        return animation

    def slide_in_from_bottom(
        self,
        widget: QWidget,
        distance: int = 50,
        duration_ms: int = 300,
        easing: Easing = Easing.OUT_CUBIC,
        on_finished: Callable[[], None] | None = None,
    ) -> QParallelAnimationGroup:
        """Slide widget in from bottom with fade."""
        group = QParallelAnimationGroup()

        # Fade animation
        fade = self._animate_opacity(widget, 0.0, 1.0, duration_ms, easing)
        group.addAnimation(fade)

        # Slide animation (using geometry)
        geom = widget.geometry()
        start_geom = geom.translated(0, distance)
        slide = self._animate_geometry(widget, start_geom, geom, duration_ms, easing)
        group.addAnimation(slide)

        if on_finished:
            group.finished.connect(on_finished)
        group.start()
        return group

    def slide_out_to_bottom(
        self,
        widget: QWidget,
        distance: int = 50,
        duration_ms: int = 300,
        easing: Easing = Easing.OUT_CUBIC,
        on_finished: Callable[[], None] | None = None,
    ) -> QParallelAnimationGroup:
        """Slide widget out to bottom with fade."""
        group = QParallelAnimationGroup()

        # Fade animation
        fade = self._animate_opacity(widget, 1.0, 0.0, duration_ms, easing)
        group.addAnimation(fade)

        # Slide animation
        geom = widget.geometry()
        end_geom = geom.translated(0, distance)
        slide = self._animate_geometry(widget, geom, end_geom, duration_ms, easing)
        group.addAnimation(slide)

        if on_finished:
            group.finished.connect(on_finished)
        group.start()
        return group

    def scale_in(
        self,
        widget: QWidget,
        from_scale: float = 0.8,
        to_scale: float = 1.0,
        duration_ms: int = 300,
        easing: Easing = Easing.OUT_BACK,
        on_finished: Callable[[], None] | None = None,
    ) -> QVariantAnimation:
        """Scale widget with elastic effect."""
        animation = QVariantAnimation()
        animation.setDuration(self._duration(duration_ms))
        animation.setStartValue(from_scale)
        animation.setEndValue(to_scale)
        animation.setEasingCurve(easing.value)

        final_geometry = widget.geometry()
        center = final_geometry.center()

        def update_scale(value: float) -> None:
            width = max(1, round(final_geometry.width() * float(value)))
            height = max(1, round(final_geometry.height() * float(value)))
            widget.setGeometry(center.x() - width // 2, center.y() - height // 2, width, height)

        animation.valueChanged.connect(update_scale)
        animation.finished.connect(lambda: widget.setGeometry(final_geometry))

        if on_finished:
            animation.finished.connect(on_finished)

        self._track(widget, animation)
        animation.start()
        return animation

    def animate_color(
        self,
        widget: QWidget,
        property_name: bytes,
        start_color: str,
        end_color: str,
        duration_ms: int = 300,
        easing: Easing = Easing.LINEAR,
        on_finished: Callable[[], None] | None = None,
    ) -> QVariantAnimation:
        """Animate a color property (stylesheet)."""
        from PySide6.QtGui import QColor

        animation = QVariantAnimation()
        animation.setDuration(self._duration(duration_ms))
        animation.setStartValue(QColor(start_color))
        animation.setEndValue(QColor(end_color))
        animation.setEasingCurve(easing.value)

        def update_color(color: QColor) -> None:
            name = property_name.decode("ascii")
            stylesheet = widget.styleSheet()
            pattern = rf"({re.escape(name)}\s*:\s*)([^;}}]+)"
            replacement, count = re.subn(pattern, rf"\g<1>{color.name()}", stylesheet)
            if count == 0:
                replacement = stylesheet + f"\nQWidget {{ {name}: {color.name()}; }}"
            widget.setStyleSheet(replacement)

        animation.valueChanged.connect(update_color)

        if on_finished:
            animation.finished.connect(on_finished)

        self._track(widget, animation)
        animation.start()
        return animation

    def animate_sequence(
        self,
        animations: Sequence[QAbstractAnimation],
    ) -> QSequentialAnimationGroup:
        """Run animations in sequence."""
        group = QSequentialAnimationGroup()
        for anim in animations:
            group.addAnimation(anim)
        group.start()
        return group

    def animate_parallel(
        self,
        animations: Sequence[QAbstractAnimation],
    ) -> QParallelAnimationGroup:
        """Run animations in parallel."""
        group = QParallelAnimationGroup()
        for anim in animations:
            group.addAnimation(anim)
        group.start()
        return group

    def cancel(self, widget: QWidget) -> None:
        """Cancel any active animation for a widget."""
        animations = self._active_animations.pop(widget, [])
        for animation in animations:
            try:
                animation.stop()
            except RuntimeError:
                pass

    def _animate_opacity(
        self,
        widget: QWidget,
        start: float,
        end: float,
        duration_ms: int,
        easing: Easing,
        on_finished: Callable[[], None] | None = None,
    ) -> QPropertyAnimation:
        """Animate top-level window opacity or a child widget opacity effect."""
        if widget.isWindow():
            target, property_name = widget, b"windowOpacity"
        else:
            effect = widget.graphicsEffect()
            if isinstance(effect, QGraphicsOpacityEffect):
                opacity_effect = effect
            elif effect is None:
                opacity_effect = QGraphicsOpacityEffect(widget)
                widget.setGraphicsEffect(opacity_effect)
            else:
                raise RuntimeError(
                    "Cannot fade a child widget that already owns a non-opacity graphics effect"
                )
            target, property_name = opacity_effect, b"opacity"
        animation = QPropertyAnimation(target, property_name)
        animation.setDuration(self._duration(duration_ms))
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setEasingCurve(easing.value)
        if on_finished:
            animation.finished.connect(on_finished)
        self._track(widget, animation)
        return animation

    def _animate_property(
        self,
        widget: QWidget,
        property_name: bytes,
        start: float,
        end: float,
        duration_ms: int,
        easing: Easing,
        on_finished: Callable[[], None] | None = None,
    ) -> QPropertyAnimation:
        """Internal helper for property animations."""
        animation = QPropertyAnimation(widget, property_name)
        animation.setDuration(self._duration(duration_ms))
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setEasingCurve(easing.value)

        if on_finished:
            animation.finished.connect(on_finished)

        self._track(widget, animation)
        return animation

    def _animate_geometry(
        self,
        widget: QWidget,
        start: object,
        end: object,
        duration_ms: int,
        easing: Easing,
    ) -> QPropertyAnimation:
        """Internal helper for geometry animations."""
        animation = QPropertyAnimation(widget, b"geometry")
        animation.setDuration(self._duration(duration_ms))
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setEasingCurve(easing.value)
        self._track(widget, animation)
        return animation
