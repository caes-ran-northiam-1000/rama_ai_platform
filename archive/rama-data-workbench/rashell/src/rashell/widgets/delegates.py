"""Shared item delegates."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QStyledItemDelegate


class WrapDelegate(QStyledItemDelegate):
    """Word-wrap item text and auto-size each row."""

    def sizeHint(self, option, index):
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        width = max(80, option.rect.width() - 20)
        metrics = option.fontMetrics
        rect = metrics.boundingRect(
            QRect(0, 0, width, 10000),
            int(Qt.TextFlag.TextWordWrap),
            text,
        )
        return QSize(width + 20, rect.height() + 14)
