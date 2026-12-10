"""Common UI widgets for Rama Launchpad."""
from __future__ import annotations

try:
    from PySide6.QtCore import QPoint, QPointF, QRectF, QTimer, Signal, Qt
    from PySide6.QtGui import (
        QColor, QLinearGradient, QPainter, QPainterPath, QPen,
        QRadialGradient, QBrush,
    )
    from PySide6.QtWidgets import QLabel, QWidget
    from PySide6.QtWidgets import QGraphicsOpacityEffect
    from PySide6.QtCore import QPropertyAnimation, QEasingCurve

    from rama_launchpad_core.ui.constants import C, STATE_COLORS
    from rama_launchpad_core.ui.signals import _clock
    from rama_launchpad_core.ui.utils import _alpha, _restyle

    class _Page(QWidget):
        resized = Signal()

        def paintEvent(self, _e) -> None:
            p = QPainter(self)
            g = QLinearGradient(0, 0, 0, self.height())
            g.setColorAt(0, QColor(C["bg1"])); g.setColorAt(1, QColor(C["bg0"]))
            p.fillRect(self.rect(), g)
            for fx, fy, col, a in ((.12, -.02, "#6cc7ff", 30), (.92, .08, "#a78bfa", 22)):
                r = QRadialGradient(QPointF(self.width() * fx, self.height() * fy),
                                    self.width() * .5)
                r.setColorAt(0, _alpha(col, a)); r.setColorAt(1, _alpha(col, 0))
                p.fillRect(self.rect(), r)

        def resizeEvent(self, e) -> None:
            super().resizeEvent(e); self.resized.emit()


    class _Dot(QWidget):
        """Status dot; running/launching states emit a soft pulsing ring."""

        def __init__(self) -> None:
            super().__init__()
            self.setFixedSize(16, 16); self.state = "off"
            _clock().connect(self._tick)

        def set_state(self, s: str) -> None:
            self.state = s; self.update()

        def _tick(self) -> None:
            if self.state in ("up", "warn") and self.isVisible():
                self.update()

        def paintEvent(self, _e) -> None:
            p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
            col = QColor(STATE_COLORS.get(self.state, C["dim"]))
            c = QPointF(8, 8); p.setPen(Qt.PenStyle.NoPen)
            if self.state in ("up", "warn"):
                ph = _clock().phase
                p.setBrush(_alpha(col, int(130 * (1 - ph))))
                p.drawEllipse(c, 3.5 + 4.5 * ph, 3.5 + 4.5 * ph)
            p.setBrush(col); p.drawEllipse(c, 3.5, 3.5)


    class _Toast(QLabel):
        def __init__(self, parent: QWidget) -> None:
            super().__init__(parent)
            self.setObjectName("lpToast"); self.hide()
            self._fx = QGraphicsOpacityEffect(self); self._fx.setOpacity(0)
            self.setGraphicsEffect(self._fx)
            self._fade = QPropertyAnimation(self._fx, b"opacity", self); self._fade.setDuration(200)
            self._slide = QPropertyAnimation(self, b"pos", self); self._slide.setDuration(260)
            self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._out_t = QTimer(self); self._out_t.setSingleShot(True); self._out_t.timeout.connect(self._out)
            self._hide_t = QTimer(self); self._hide_t.setSingleShot(True); self._hide_t.timeout.connect(self.hide)

        def _home(self) -> QPoint:
            p = self.parentWidget()
            return QPoint((p.width() - self.width()) // 2, p.height() - self.height() - 40)

        def lp_say(self, text: str, tone: str = "info") -> None:
            self._hide_t.stop(); self.setProperty("tone", tone); _restyle(self)
            self.setText(text); self.adjustSize()
            end = self._home(); self.move(end + QPoint(0, 16)); self.show(); self.raise_()
            self._fade.stop(); self._fade.setStartValue(self._fx.opacity()); self._fade.setEndValue(1.0); self._fade.start()
            self._slide.stop(); self._slide.setStartValue(end + QPoint(0, 16)); self._slide.setEndValue(end); self._slide.start()
            self._out_t.start(2800)

        def _out(self) -> None:
            self._fade.stop(); self._fade.setStartValue(self._fx.opacity()); self._fade.setEndValue(0.0); self._fade.start()
            self._hide_t.start(240)

        def reposition(self) -> None:
            if self.isVisible():
                self.move(self._home())
except ImportError:
    # Provide stubs for non-Qt environments
    class _Page:
        pass

    class _Dot:
        pass

    class _Toast:
        pass
