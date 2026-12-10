"""Workspace tab rail: one shared pill that slides to the selected tab."""
from __future__ import annotations

from collections.abc import Callable, Iterable

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton


class WorkspacePillRail(QFrame):
    """Pill tabs with a single highlight that animates between them.

    The tab buttons paint no background of their own. A separate pill widget
    sits behind them and is animated to the selected button's geometry, so the
    highlight glides from one workspace to the next instead of jumping.
    """

    def __init__(
        self,
        items: Iterable[tuple[str, str]],
        callback: Callable[[str], None],
        *,
        duration_ms: int = 220,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("rashellWorkspaceRail")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.buttons: dict[str, QPushButton] = {}
        self._selected: str | None = None

        self._pill = QFrame(self)
        self._pill.setObjectName("rashellWorkspacePill")
        self._pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._pill.hide()

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(4)
        for key, label in items:
            button = QPushButton(label, self)
            button.setObjectName("rashellWorkspaceTab")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _=False, route=key: callback(route))
            row.addWidget(button)
            self.buttons[key] = button

        self._anim = QPropertyAnimation(self._pill, b"geometry", self)
        self._anim.setDuration(max(0, int(duration_ms)))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pill.lower()  # keep the pill behind the buttons

    @property
    def selected(self) -> str | None:
        return self._selected

    def select(self, key: str | None, *, animate: bool = True) -> None:
        """Mark ``key`` selected and slide the shared pill to its tab."""
        self._selected = key if key in self.buttons else None
        for route, button in self.buttons.items():
            button.setChecked(route == self._selected)
        target = self._target_rect()
        self._anim.stop()
        if target is None:
            self._pill.hide()
            return
        self._pill.show()
        start = self._pill.geometry()
        if animate and self.isVisible() and self._anim.duration() > 0 and not start.isEmpty():
            self._anim.setStartValue(start)  # retargets smoothly if already moving
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._pill.setGeometry(target)

    def sync(self) -> None:
        """Snap the pill onto the selected tab (after resize or restyle)."""
        target = self._target_rect()
        if target is None:
            self._pill.hide()
            return
        self._pill.show()
        if self._anim.state() != QAbstractAnimation.State.Running:
            self._pill.setGeometry(target)

    def restyle(self, scale: Callable[[int], int], colors: dict) -> None:
        # Make the rail background transparent to blend with the pill container
        self.setStyleSheet(
            f"QFrame#rashellWorkspaceRail {{ background: transparent; "
            f"border: 0; border-radius: {scale(20)}px; }}")
        # Make the pill more prominent with a stronger background and clean edges
        self._pill.setStyleSheet(
            f"QFrame#rashellWorkspacePill {{ background: {colors['card']}; "
            f"border: 0; "
            f"border-radius: {scale(18)}px; "
            f"margin: 0; }}")
        for button in self.buttons.values():
            button.setFixedHeight(scale(36))
            button.setStyleSheet(
                "QPushButton#rashellWorkspaceTab { background: transparent; border: 0; "
                f"color: {colors['muted']}; border-radius: {scale(18)}px; "
                f"padding: 0 {scale(18)}px; font-size: {scale(13)}px; font-weight: 600; "
                "margin: 0; } "
                "QPushButton#rashellWorkspaceTab:hover { "
                f"color: {colors['text']}; }} "
                "QPushButton#rashellWorkspaceTab:checked { "
                f"color: {colors['text']}; }}")
        self.sync()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.sync()

    def _target_rect(self):
        if self._selected is None:
            return None
        self.layout().activate()  # make button geometry current before reading it
        rect = self.buttons[self._selected].geometry()
        return rect if rect.isValid() and not rect.isEmpty() else None
