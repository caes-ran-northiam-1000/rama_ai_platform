"""Core stack strip widget for Rama Launchpad."""
from __future__ import annotations

try:
    from PySide6.QtCore import Qt, QRectF
    from PySide6.QtGui import QColor, QPainter, QPen, QBrush
    from PySide6.QtWidgets import QWidget

    from rama_launchpad_core.ui.constants import C, STATE_COLORS, STRIP

    class _StackStrip(QWidget):
        """Core-service states in one shared, static pill."""

        def __init__(self) -> None:
            super().__init__()
            self.setFixedHeight(52); self.setMinimumWidth(420)
            self.st = {k: ("off", "") for k, _ in STRIP}

        def set_data(self, st: dict) -> None:
            if self.st != st:
                self.st = st
                self.update()

        def paintEvent(self, _e) -> None:
            p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
            bounds = QRectF(self.rect()).adjusted(1, 2, -1, -2)
            p.setPen(QPen(QColor(C["line"]), 1))
            p.setBrush(QColor(C["bg1"]))
            p.drawRoundedRect(bounds, 17, 17)

            count = max(1, len(STRIP))
            cell_w = bounds.width() / count
            title_font = p.font()
            title_font.setPointSizeF(9.5)
            title_font.setBold(True)
            state_font = p.font()
            state_font.setPointSizeF(8.5)
            align = Qt.AlignmentFlag.AlignVCenter

            for i, (key, name) in enumerate(STRIP):
                left = bounds.left() + i * cell_w
                if i:
                    p.setPen(QPen(QColor(C["line"]), 1))
                    p.drawLine(int(left), int(bounds.top() + 11),
                               int(left), int(bounds.bottom() - 11))

                state, detail = self.st.get(key, ("off", ""))
                color = QColor(STATE_COLORS.get(state, C["dim"]))
                dot_x = left + 17
                center_y = bounds.center().y()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(color))
                p.drawEllipse(QRectF(dot_x - 3, center_y - 3, 6, 6))

                text_left = left + 27
                text_width = max(0, cell_w - 34)
                p.setFont(title_font)
                p.setPen(QColor(C["text"]))
                p.drawText(QRectF(text_left, center_y - 13, text_width, 14),
                           align, name)
                p.setFont(state_font)
                p.setPen(QColor(C["muted"]))
                p.drawText(QRectF(text_left, center_y + 1, text_width, 13),
                           align, detail or state)
            p.end()
except ImportError:
    class _StackStrip:
        pass
