"""Workspace tab rail: one shared pill that slides to the selected tab."""
from __future__ import annotations

from collections.abc import Callable, Iterable

from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QMimeData, QPropertyAnimation, QSize, Qt, QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QDrag, QLinearGradient, QPainter
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QPushButton, QScrollArea, QSizePolicy, QToolButton, QWidget,
)

from rashell.i18n import tr


class WorkspacePillRail(QFrame):
    """Pill tabs with a single highlight that animates between them.

    The tab buttons paint no background of their own. A separate pill widget
    sits behind them and is animated to the selected button's geometry, so the
    highlight glides from one workspace to the next instead of jumping.
    """

    selectionChanged = Signal(object)  # the selected key, or None
    closeRequested = Signal(str)
    orderChanged = Signal(object)

    def __init__(
        self,
        items: Iterable[tuple[str, str]],
        callback: Callable[[str], None],
        *,
        duration_ms: int = 220,
        closable: Iterable[str] = (),
        reorderable: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("rashellWorkspaceRail")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.buttons: dict[str, QPushButton] = {}
        self._selected: str | None = None
        self._callback = callback
        self._reorderable = reorderable
        self._labels: dict[str, str] = {}
        self._close_buttons: dict[str, QToolButton] = {}
        self._drag_start = None
        closable_keys = set(closable)

        self._pill = QFrame(self)
        self._pill.setObjectName("rashellWorkspacePill")
        self._pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._pill.hide()

        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(4)
        for key, label in items:
            translated = tr(label)
            self._labels[key] = translated
            button = QPushButton(translated, self)
            button.setObjectName("rashellWorkspaceTab")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setAccessibleName(translated)
            button.setProperty("workspaceLabel", translated)
            button.setToolTip(translated)
            button.setAcceptDrops(reorderable)
            button.installEventFilter(self)
            button.clicked.connect(lambda _=False, route=key: callback(route))
            row.addWidget(button)
            self.buttons[key] = button
            if key in closable_keys:
                close_button = QToolButton(button)
                close_button.setText("\u00d7")
                close_button.setAccessibleName(tr(f"Close {translated}"))
                close_button.setToolTip(tr(f"Close {translated}"))
                close_button.setAutoRaise(True)
                close_button.clicked.connect(
                    lambda _checked=False, route=key: self.closeRequested.emit(route)
                )
                self._close_buttons[key] = close_button

        self._anim = QPropertyAnimation(self._pill, b"geometry", self)
        self._anim.setDuration(max(0, int(duration_ms)))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pill.lower()  # keep the pill behind the buttons

    def eventFilter(self, watched, event) -> bool:
        key = next((route for route, button in self.buttons.items() if button is watched), None)
        if key is not None and self._reorderable:
            if event.type() == QEvent.Type.MouseButtonPress:
                self._drag_start = event.position().toPoint()
            elif event.type() == QEvent.Type.MouseMove and self._drag_start is not None:
                if event.buttons() & Qt.MouseButton.LeftButton:
                    distance = (event.position().toPoint() - self._drag_start).manhattanLength()
                    if distance >= 8:
                        drag = QDrag(watched)
                        mime = QMimeData()
                        mime.setText(key)
                        drag.setMimeData(mime)
                        drag.exec(Qt.DropAction.MoveAction)
                        self._drag_start = None
                        return True
            elif event.type() == QEvent.Type.DragEnter:
                if event.mimeData().text() in self.buttons:
                    event.acceptProposedAction()
                    return True
            elif event.type() == QEvent.Type.Drop:
                source = event.mimeData().text()
                if source in self.buttons:
                    self.reorder(source, key)
                    event.acceptProposedAction()
                    return True
        if event.type() == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Left, Qt.Key.Key_Right,
        ):
            keys = tuple(self.buttons)
            try:
                index = keys.index(next(k for k, button in self.buttons.items() if button is watched))
            except StopIteration:
                return super().eventFilter(watched, event)
            delta = -1 if event.key() == Qt.Key.Key_Left else 1
            key = keys[(index + delta) % len(keys)]
            button = self.buttons[key]
            self._callback(key)
            button.setFocus(Qt.FocusReason.TabFocusReason)
            return True
        return super().eventFilter(watched, event)

    def reorder(self, source: str, target: str) -> None:
        """Move one tab before another while preserving its route and selection."""
        keys = list(self.buttons)
        if source not in self.buttons or target not in self.buttons or source == target:
            return
        source_index, target_index = keys.index(source), keys.index(target)
        keys.insert(target_index, keys.pop(source_index))
        self.buttons = {key: self.buttons[key] for key in keys}
        self._labels = {key: self._labels[key] for key in keys}
        self._close_buttons = {
            key: self._close_buttons[key]
            for key in keys if key in self._close_buttons
        }
        layout = self.layout()
        for index, key in enumerate(keys):
            layout.removeWidget(self.buttons[key])
            layout.insertWidget(index, self.buttons[key])
        self.sync()
        self._position_closes()
        self.orderChanged.emit(tuple(keys))

    def remove_tab(self, key: str) -> None:
        """Remove a tab button and its optional close control."""
        button = self.buttons.pop(key, None)
        if button is None:
            return
        self.layout().removeWidget(button)
        close_button = self._close_buttons.pop(key, None)
        if close_button is not None:
            close_button.deleteLater()
        self._labels.pop(key, None)
        button.deleteLater()
        if self._selected == key:
            self._selected = None
            self.select(next(iter(self.buttons), None), animate=False)
        self.orderChanged.emit(tuple(self.buttons))

    @property
    def selected(self) -> str | None:
        return self._selected

    def select(self, key: str | None, *, animate: bool = True) -> None:
        """Mark ``key`` selected and slide the shared pill to its tab."""
        self._selected = key if key in self.buttons else None
        for route, button in self.buttons.items():
            button.setChecked(route == self._selected)
        self.selectionChanged.emit(self._selected)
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
        # The rail is transparent; the container around it draws the track.
        self.setStyleSheet(
            f"QFrame#rashellWorkspaceRail {{ background: transparent; "
            f"border: 0; border-radius: {scale(20)}px; }}")
        self._pill.setStyleSheet(
            f"QFrame#rashellWorkspacePill {{ background: {colors['card']}; "
            f"border: 0; "
            f"border-radius: {scale(16)}px; "
            f"margin: 0; }}")
        for key, button in self.buttons.items():
            button.setFixedHeight(scale(32))
            right_padding = scale(34 if key in self._close_buttons else 18)
            button.setStyleSheet(
                "QPushButton#rashellWorkspaceTab { background: transparent; border: 0; "
                f"color: {colors['muted']}; border-radius: {scale(16)}px; "
                f"padding: 0 {right_padding}px 0 {scale(18)}px; "
                f"font-size: {scale(13)}px; font-weight: 600; "
                "margin: 0; } "
                "QPushButton#rashellWorkspaceTab:hover { "
                f"color: {colors['text']}; }} "
                "QPushButton#rashellWorkspaceTab:checked { "
                f"color: {colors['text']}; }} "
                "QPushButton#rashellWorkspaceTab:focus { "
                f"border: 2px solid {colors['accent']}; }}")
        for close_button in self._close_buttons.values():
            close_button.setStyleSheet(
                f"QToolButton {{ border: 0; color: {colors['muted']}; padding: 0; }}"
                f"QToolButton:hover {{ color: {colors['text']}; background: {colors['hover']}; }}"
            )
        self.sync()
        self._position_closes()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.sync()
        self._position_closes()

    def _target_rect(self):
        if self._selected is None:
            return None
        self.layout().activate()  # make button geometry current before reading it
        rect = self.buttons[self._selected].geometry()
        return rect if rect.isValid() and not rect.isEmpty() else None

    def _position_closes(self) -> None:
        for key, close_button in self._close_buttons.items():
            button = self.buttons.get(key)
            if button is None:
                continue
            size = max(16, min(22, button.height() - 8))
            close_button.setFixedSize(size, size)
            close_button.move(button.width() - size - 5, (button.height() - size) // 2)


class WorkspaceRailScroller(QScrollArea):
    """Hosts a :class:`WorkspacePillRail` and scrolls sideways when the window is
    too narrow, instead of clipping tab labels.

    It asks for exactly the rail's natural width, so on a wide window the tabs
    sit centred at full size; on a narrow one it shrinks, the mouse wheel (or a
    trackpad swipe) scrolls the tabs, and the selected tab is kept in view.
    """

    MIN_WIDTH = 120

    def __init__(self, rail: WorkspacePillRail, parent=None) -> None:
        super().__init__(parent)
        self.rail = rail
        self.setObjectName("rashellWorkspaceScroller")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidgetResizable(True)
        self.setWidget(rail)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(
            "QScrollArea#rashellWorkspaceScroller { background: transparent; border: 0; }")
        self.viewport().setAutoFillBackground(False)
        rail.selectionChanged.connect(self._reveal)
        self._left_fade = _EdgeFade(self.viewport(), left=True)
        self._right_fade = _EdgeFade(self.viewport(), left=False)
        self._left_fade.hide()
        self._right_fade.hide()
        self.horizontalScrollBar().valueChanged.connect(lambda _value: self._update_fades())
        self.horizontalScrollBar().rangeChanged.connect(
            lambda _minimum, _maximum: self._update_fades()
        )

    def sizeHint(self) -> QSize:
        hint = self.rail.sizeHint()
        return QSize(hint.width() + 2 * self.frameWidth(), hint.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(self.MIN_WIDTH, self.rail.sizeHint().height())

    def refit(self) -> None:
        """Match the height to the (zoom-dependent) rail height."""
        self.setFixedHeight(self.rail.sizeHint().height())
        self.updateGeometry()
        self._update_fades()

    def set_fade_color(self, color: str) -> None:
        self._left_fade.color = QColor(color)
        self._right_fade.color = QColor(color)
        self._left_fade.update()
        self._right_fade.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_fades()

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta()
        step = delta.x() or delta.y()
        bar = self.horizontalScrollBar()
        if bar.maximum() > 0 and step:
            bar.setValue(bar.value() - step)
            event.accept()
        else:
            super().wheelEvent(event)

    def _reveal(self, key) -> None:
        button = self.rail.buttons.get(key) if key else None
        if button is not None:
            QTimer.singleShot(0, lambda b=button: self._ensure(b))

    def _ensure(self, button) -> None:
        try:
            self.ensureWidgetVisible(button, 24, 0)
        except RuntimeError:  # window closed before the timer fired
            pass

    def _update_fades(self) -> None:
        if not hasattr(self, "_left_fade"):
            return
        bar = self.horizontalScrollBar()
        width = 14
        height = self.viewport().height()
        self._left_fade.setGeometry(0, 0, width, height)
        self._right_fade.setGeometry(max(0, self.viewport().width() - width), 0, width, height)
        self._left_fade.setVisible(bar.value() > bar.minimum())
        self._right_fade.setVisible(bar.value() < bar.maximum())
        self._left_fade.raise_()
        self._right_fade.raise_()


class _EdgeFade(QWidget):
    def __init__(self, parent: QWidget, *, left: bool):
        super().__init__(parent)
        self.left = left
        self.color = QColor("#ffffff")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        gradient = QLinearGradient(0, 0, self.width(), 0)
        transparent = QColor(self.color)
        transparent.setAlpha(0)
        if self.left:
            gradient.setColorAt(0, self.color)
            gradient.setColorAt(1, transparent)
        else:
            gradient.setColorAt(0, transparent)
            gradient.setColorAt(1, self.color)
        painter.fillRect(self.rect(), gradient)
        painter.end()
