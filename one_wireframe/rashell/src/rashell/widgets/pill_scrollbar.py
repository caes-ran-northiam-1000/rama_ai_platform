"""A compact, pill-shaped drop-in replacement for ``QScrollBar``."""

from __future__ import annotations

from PySide6.QtCore import Property, QRectF, QSize, Qt, QPropertyAnimation
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractSlider, QScrollBar, QSizePolicy


class PillScrollBar(QScrollBar):
    """Draw a rounded track and thumb while retaining native scrollbar behavior."""

    def __init__(
        self,
        orientation: Qt.Orientation = Qt.Orientation.Horizontal,
        parent=None,
    ) -> None:
        super().__init__(orientation, parent)
        self._track_color = QColor(230, 230, 235)
        self._handle_color = QColor(90, 120, 255)
        self._handle_hover_color = QColor(60, 95, 235)
        self._thickness = 10
        self._hover_progress = 0.0
        self._dragging = False
        self._drag_offset = 0.0

        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Scroll bar")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._apply_orientation_size()

        self._hover_animation = QPropertyAnimation(self, b"hoverProgress", self)
        self._hover_animation.setDuration(150)

    def get_hover_progress(self) -> float:
        return self._hover_progress

    def set_hover_progress(self, value: float) -> None:
        self._hover_progress = min(1.0, max(0.0, float(value)))
        self.update()

    hoverProgress = Property(float, get_hover_progress, set_hover_progress)

    def setTrackColor(self, color: QColor) -> None:
        self._track_color = QColor(color)
        self.update()

    def setHandleColor(self, color: QColor) -> None:
        self._handle_color = QColor(color)
        self.update()

    def setHandleHoverColor(self, color: QColor) -> None:
        self._handle_hover_color = QColor(color)
        self.update()

    def setThickness(self, pixels: int) -> None:
        if pixels < 1:
            raise ValueError("scrollbar thickness must be at least 1 pixel")
        self._thickness = pixels
        self._apply_orientation_size()
        self.update()

    def sizeHint(self) -> QSize:
        cross = self._thickness + 8
        if self.orientation() == Qt.Orientation.Horizontal:
            return QSize(120, cross)
        return QSize(cross, 120)

    def sliderChange(self, change) -> None:
        super().sliderChange(change)
        if change == QAbstractSlider.SliderChange.SliderOrientationChange and hasattr(
            self, "_thickness"
        ):
            self._apply_orientation_size()
        self.update()

    def _apply_orientation_size(self) -> None:
        if self.orientation() == Qt.Orientation.Horizontal:
            self.setMaximumWidth(16777215)
            self.setMinimumWidth(0)
            self.setFixedHeight(self._thickness + 8)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            self.setMaximumHeight(16777215)
            self.setMinimumHeight(0)
            self.setFixedWidth(self._thickness + 8)
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

    def _track_rect(self) -> QRectF:
        margin = 4
        if self.orientation() == Qt.Orientation.Horizontal:
            return QRectF(
                margin,
                (self.height() - self._thickness) / 2,
                max(0, self.width() - 2 * margin),
                self._thickness,
            )
        return QRectF(
            (self.width() - self._thickness) / 2,
            margin,
            self._thickness,
            max(0, self.height() - 2 * margin),
        )

    def _handle_rect(self) -> QRectF:
        track = self._track_rect()
        span = self.maximum() - self.minimum()
        visible = max(0, self.pageStep())
        total = span + visible
        ratio = visible / total if total > 0 else 1.0

        if self.orientation() == Qt.Orientation.Horizontal:
            length = min(track.width(), max(track.width() * ratio, self._thickness * 2))
            available = track.width() - length
            position = (self.sliderPosition() - self.minimum()) / span if span > 0 else 0.0
            if self.invertedAppearance():
                position = 1.0 - position
            return QRectF(track.x() + available * position, track.y(), length, track.height())

        length = min(track.height(), max(track.height() * ratio, self._thickness * 2))
        available = track.height() - length
        position = (self.sliderPosition() - self.minimum()) / span if span > 0 else 0.0
        if self.invertedAppearance():
            position = 1.0 - position
        return QRectF(track.x(), track.y() + available * position, track.width(), length)

    def _value_from_position(self, coordinate: float) -> int:
        track = self._track_rect()
        handle = self._handle_rect()
        if self.orientation() == Qt.Orientation.Horizontal:
            start = track.x()
            available = track.width() - handle.width()
            ratio = (coordinate - start - self._drag_offset) / available if available > 0 else 0.0
        else:
            start = track.y()
            available = track.height() - handle.height()
            ratio = (coordinate - start - self._drag_offset) / available if available > 0 else 0.0

        ratio = min(1.0, max(0.0, ratio))
        if self.invertedAppearance():
            ratio = 1.0 - ratio
        return round(self.minimum() + ratio * (self.maximum() - self.minimum()))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = self._track_rect()
        radius = self._thickness / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._track_color)
        painter.drawRoundedRect(track, radius, radius)

        if self.maximum() > self.minimum():
            handle = self._handle_rect()
            color = QColor(self._handle_color)
            progress = self._hover_progress
            if progress > 0:
                base = self._handle_color
                hover = self._handle_hover_color
                color = QColor(
                    round(base.red() + (hover.red() - base.red()) * progress),
                    round(base.green() + (hover.green() - base.green()) * progress),
                    round(base.blue() + (hover.blue() - base.blue()) * progress),
                )
            painter.setBrush(color)
            painter.drawRoundedRect(handle, radius, radius)
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        position = event.position()
        coordinate = (
            position.x() if self.orientation() == Qt.Orientation.Horizontal else position.y()
        )
        handle = self._handle_rect()
        self._dragging = True
        self.setSliderDown(True)
        if handle.contains(position):
            self._drag_offset = coordinate - (
                handle.x() if self.orientation() == Qt.Orientation.Horizontal else handle.y()
            )
        else:
            self._drag_offset = (
                handle.width() / 2
                if self.orientation() == Qt.Orientation.Horizontal
                else handle.height() / 2
            )
            self.setSliderPosition(self._value_from_position(coordinate))

        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            position = event.position()
            coordinate = (
                position.x() if self.orientation() == Qt.Orientation.Horizontal else position.y()
            )
            self.setSliderPosition(self._value_from_position(coordinate))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self.setSliderDown(False)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:
        self._animate_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._animate_hover(False)
        super().leaveEvent(event)

    def _animate_hover(self, hovered: bool) -> None:
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(1.0 if hovered else 0.0)
        self._hover_animation.start()
