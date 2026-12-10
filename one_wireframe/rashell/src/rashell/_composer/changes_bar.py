"""The "2 files changed +15 -9  Quick review  View changes  x" header bar."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QToolButton, QVBoxLayout,
                               QWidget)

from .icons import icon, pixmap
from .primitives import IconButton
from .theme import Theme, css, current_theme


class ChangesBar(QWidget):
    quickReviewRequested = Signal()
    viewChangesRequested = Signal()
    dismissed = Signal()

    def __init__(self, stacked_stats: bool = False, auto_hide: bool = True,
                 parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._auto_hide = auto_hide
        self._theme = current_theme()
        self._action_buttons: list[tuple[QToolButton, Optional[str], bool]] = []

        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(12, 6, 6, 4)
        self._lay.setSpacing(14)

        self._glyph = QLabel()
        self._title = QLabel("0 files changed")
        self._added = QLabel("+0")
        self._removed = QLabel("−0")

        self._lay.addWidget(self._glyph)
        self._lay.addWidget(self._title)
        if stacked_stats:
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(self._added)
            col.addWidget(self._removed)
            self._lay.addLayout(col)
        else:
            self._lay.addWidget(self._added)
            self._lay.addWidget(self._removed)
        self._lay.addStretch(1)

        self._review = self.add_action("Quick review", self.quickReviewRequested.emit,
                                       icon_name="review")
        self._view = self.add_action("View changes", self.viewChangesRequested.emit,
                                     accent=True)
        self._close = IconButton("close", "Dismiss", size=28, icon_px=16)
        self._close.clicked.connect(self._on_dismiss)
        self._lay.addWidget(self._close)
        self.apply_theme(self._theme)

    # -- public API -----------------------------------------------------
    def set_changes(self, files: int, added: int = 0, removed: int = 0) -> None:
        self._title.setText(f"{files} file{'s' if files != 1 else ''} changed")
        self._added.setText(f"+{added}")
        self._removed.setText(f"−{removed}")
        if self._auto_hide:
            self.setVisible(files > 0)

    def add_action(self, text: str, callback: Optional[Callable[[], None]] = None,
                   icon_name: Optional[str] = None, accent: bool = False) -> QToolButton:
        """Insert an extra text button before the dismiss (x) button."""
        btn = QToolButton()
        btn.setText(text)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setIconSize(QSize(16, 16))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon
                               if icon_name else Qt.ToolButtonStyle.ToolButtonTextOnly)
        if callback:
            btn.clicked.connect(lambda _=False, cb=callback: cb())
        self._action_buttons.append((btn, icon_name, accent))
        # keep the dismiss button last
        idx = self._lay.count() - (1 if hasattr(self, "_close") else 0)
        self._lay.insertWidget(idx, btn)
        if hasattr(self, "_theme"):
            self._style_action(btn, icon_name, accent)
        return btn

    # -- internals ------------------------------------------------------
    def _on_dismiss(self) -> None:
        self.hide()
        self.dismissed.emit()

    def _style_action(self, btn: QToolButton, icon_name: Optional[str],
                      accent: bool) -> None:
        t = self._theme
        color = t.accent if accent else t.text_muted
        if icon_name:
            btn.setIcon(icon(icon_name, color, 16))
        btn.setStyleSheet(
            f"QToolButton{{border:none;border-radius:8px;padding:4px 6px;"
            f"background:transparent;color:{color};font-size:{t.small_size + 1}px;}}"
            f"QToolButton:hover{{background:{css(t.hover)};}}")

    def apply_theme(self, t: Theme) -> None:
        self._theme = t
        self._glyph.setPixmap(pixmap("pencil", t.text_muted, 18))
        base = f"font-size:{t.small_size + 1}px;background:transparent;"
        self._title.setStyleSheet(f"color:{t.text};{base}")
        self._added.setStyleSheet(f"color:{t.add};{base}")
        self._removed.setStyleSheet(f"color:{t.remove};{base}")
        for btn, name, accent in self._action_buttons:
            self._style_action(btn, name, accent)
        self._close.apply_theme(t)
