"""Auto-growing multi-line prompt input."""
from __future__ import annotations

import math
import os
from typing import Optional

from PySide6.QtCore import QMimeData, Signal
from PySide6.QtGui import QImage, QKeyEvent, QPalette, QTextCursor
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QPlainTextEdit, QWidget

from .theme import Theme, current_theme, qcolor


class PromptEdit(QPlainTextEdit):
    """Plain-text input that grows with its content.

    * Enter submits, Shift+Enter inserts a newline (switchable).
    * Up / Down on the first / last line walks through submitted history.
    * Pasting or dropping files / images emits ``filesPasted`` / ``imagePasted``.
    """

    submitRequested = Signal()
    filesPasted = Signal(list)       # list[str] local paths
    imagePasted = Signal(QImage)

    def __init__(self, min_lines: int = 1, max_lines: int = 10,
                 parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._min_lines = min_lines
        self._max_lines = max_lines
        self._enter_sends = True
        self._history: list[str] = []
        self._hist_idx = 0
        self._draft = ""
        self._theme = current_theme()

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setTabChangesFocus(True)
        self.setAcceptDrops(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.apply_theme(self._theme)
        self._fit()

    # -- config ---------------------------------------------------------
    def set_enter_sends(self, enabled: bool) -> None:
        self._enter_sends = enabled

    def set_line_limits(self, min_lines: int, max_lines: int) -> None:
        self._min_lines, self._max_lines = min_lines, max_lines
        self._fit()

    def remember(self, text: str) -> None:
        """Record a submitted prompt for Up/Down history recall."""
        if text and (not self._history or self._history[-1] != text):
            self._history.append(text)
        self._hist_idx = len(self._history)
        self._draft = ""

    # -- sizing ---------------------------------------------------------
    def _fit(self, *_args) -> None:
        doc = self.document()
        lines = int(math.ceil(doc.size().height())) or 1
        lines = max(self._min_lines, min(self._max_lines, lines))
        h = (lines * self.fontMetrics().lineSpacing()
             + int(doc.documentMargin() * 2) + self.frameWidth() * 2)
        if self.height() != h:
            self.setFixedHeight(h)

    # -- keyboard -------------------------------------------------------
    def keyPressEvent(self, e: QKeyEvent) -> None:
        key = e.key()
        mods = e.modifiers()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            force = bool(mods & (Qt.KeyboardModifier.ControlModifier
                                 | Qt.KeyboardModifier.MetaModifier))
            if force or (self._enter_sends and not shift):
                self.submitRequested.emit()
                return
        elif key == Qt.Key.Key_Up and self._on_first_line() and self._recall(-1):
            return
        elif key == Qt.Key.Key_Down and self._on_last_line() and self._recall(1):
            return
        super().keyPressEvent(e)

    def _on_first_line(self) -> bool:
        c = self.textCursor()
        return not c.hasSelection() and c.blockNumber() == 0 \
            and self.cursorRect().top() < self.fontMetrics().lineSpacing()

    def _on_last_line(self) -> bool:
        c = self.textCursor()
        return not c.hasSelection() and c.blockNumber() == self.blockCount() - 1

    def _recall(self, step: int) -> bool:
        if not self._history:
            return False
        if self._hist_idx == len(self._history):
            if step > 0:
                return False
            self._draft = self.toPlainText()
        new = self._hist_idx + step
        if new < 0 or new > len(self._history):
            return False
        self._hist_idx = new
        self.setPlainText(self._history[new] if new < len(self._history)
                          else self._draft)
        self.moveCursor(QTextCursor.MoveOperation.End)
        return True

    # -- paste / drop ---------------------------------------------------
    def canInsertFromMimeData(self, src: QMimeData) -> bool:
        return src.hasUrls() or src.hasImage() or super().canInsertFromMimeData(src)

    def insertFromMimeData(self, src: QMimeData) -> None:
        if src.hasUrls():
            paths = [u.toLocalFile() for u in src.urls()
                     if u.isLocalFile() and os.path.exists(u.toLocalFile())]
            if paths:
                self.filesPasted.emit(paths)
                return
        if src.hasImage():
            img = src.imageData()
            if isinstance(img, QImage) and not img.isNull():
                self.imagePasted.emit(img)
                return
        if src.hasText():
            super().insertFromMimeData(src)

    # -- style ----------------------------------------------------------
    def apply_theme(self, t: Theme) -> None:
        self._theme = t
        self.setStyleSheet(
            f"QPlainTextEdit{{background:transparent;border:none;color:{t.text};"
            f"font-size:{t.font_size}px;selection-background-color:{t.accent};"
            f"selection-color:#ffffff;}}")
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.PlaceholderText, qcolor(t.text_faint))
        self.setPalette(pal)
        self._fit()
