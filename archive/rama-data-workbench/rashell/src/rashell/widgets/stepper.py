"""Stepper: zoom-aware +/- wrapper around a spin box."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.runtime import current_ui, px

if TYPE_CHECKING:
    from ..style.ui_style import UIStyle


class Stepper(QWidget):
    """Rounded value box + separate round shell holding up/down arrows."""

    def __init__(self, field, parent: QWidget | None = None, ui: UIStyle | None = None):
        super().__init__(parent)
        self.field = field
        self.ui = ui or current_ui()
        field.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.addWidget(field, 1)
        self._shell = QWidget()
        self._shell.setObjectName("stepperShell")
        self._col = QVBoxLayout(self._shell)
        self._col.setSpacing(0)
        up = QPushButton("\u25b2")
        up.setObjectName("stepperUp")
        down = QPushButton("\u25bc")
        down.setObjectName("stepperDown")
        up.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        down.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        up.clicked.connect(field.stepUp)
        down.clicked.connect(field.stepDown)
        self._col.addWidget(up, 1)
        self._col.addWidget(down, 1)
        self._row.addWidget(self._shell)
        if self.ui is not None:
            self.ui.watch(self, self.rescale)
        else:
            self.rescale()

    def rescale(self) -> None:
        """ sizes follow the interface zoom (was hard-coded 30 px)."""
        ui = self.ui
        h = px(ui, 30)
        self.field.setFixedHeight(h)
        self._shell.setFixedSize(h, h)
        self._row.setSpacing(px(ui, 5))
        self._col.setContentsMargins(px(ui, 1), px(ui, 2), px(ui, 1), px(ui, 2))

    def __getattr__(self, name):
        # guard: during construction `field` may not exist yet, and
        # looking it up here would recurse forever.
        if name == "field" or name.startswith("__"):
            raise AttributeError(name)
        return getattr(self.field, name)
