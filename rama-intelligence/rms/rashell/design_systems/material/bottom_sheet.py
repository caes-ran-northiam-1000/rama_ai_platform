"""Material Design 3 bottom sheet with a proper parent overlay and Qt animations."""
from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QEvent, QEasingCurve, QPoint, QPropertyAnimation, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class SheetType(Enum):
    STANDARD = "standard"
    MODAL = "modal"
    NAVIGATION = "navigation"


class MaterialBottomSheet(QWidget):
    """A sheet anchored to the bottom of a parent widget.

    The modal backdrop and sheet are sibling overlays. The sheet animates from
    below the parent into its final bottom-aligned position.
    """

    dismissed = Signal()

    def __init__(
        self,
        ui: UIStyle,
        sheet_type: SheetType = SheetType.STANDARD,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self.sheet_type = sheet_type
        self._visible = False
        self._parent_widget: QWidget | None = parent
        self.anim: QPropertyAnimation | None = None
        self._backdrop_anim: QPropertyAnimation | None = None
        self._backdrop_opacity: QGraphicsOpacityEffect | None = None

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setObjectName("materialBottomSheet")

        if sheet_type == SheetType.MODAL:
            self.backdrop = QFrame(self)
            self.backdrop.setObjectName("backdrop")
            self.backdrop.installEventFilter(self)
            self._backdrop_opacity = QGraphicsOpacityEffect(self.backdrop)
            self.backdrop.setGraphicsEffect(self._backdrop_opacity)
        else:
            self.backdrop = None

        self.sheet_container = QFrame(self)
        self.sheet_container.setObjectName("sheetContainer")
        sheet_layout = QVBoxLayout(self.sheet_container)
        self._sheet_layout = sheet_layout
        sheet_layout.setContentsMargins(*(self.ui.s(v) for v in (16, 16, 16, 16)))
        sheet_layout.setSpacing(self.ui.s(12))

        self.drag_handle = QFrame(self.sheet_container)
        self.drag_handle.setObjectName("dragHandle")
        self.drag_handle.setFixedSize(self.ui.s(32), self.ui.s(4))
        sheet_layout.addWidget(self.drag_handle, 0, Qt.AlignmentFlag.AlignCenter)

        self.header = QLabel(self.sheet_container)
        self.header.setObjectName("sheetHeader")
        self.header.hide()
        sheet_layout.addWidget(self.header)

        self.content_area = QWidget(self.sheet_container)
        self.content_layout = QVBoxLayout(self.content_area)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(self.ui.s(12))
        sheet_layout.addWidget(self.content_area, 1)

        self.actions_area = QWidget(self.sheet_container)
        self.actions_layout = QHBoxLayout(self.actions_area)
        self.actions_layout.setContentsMargins(0, 0, 0, 0)
        self.actions_layout.setSpacing(self.ui.s(8))
        sheet_layout.addWidget(self.actions_area)

        self.hide()
        self._apply_style()
        self.ui.watch(self, self._apply_style)
        if parent is not None:
            parent.installEventFilter(self)

    def _apply_style(self) -> None:
        s = self.ui.s
        colors = self.ui.colors
        self._sheet_layout.setContentsMargins(*(s(v) for v in (16, 16, 16, 16)))
        self._sheet_layout.setSpacing(s(12))
        self.drag_handle.setFixedSize(s(32), s(4))
        self.content_layout.setSpacing(s(12))
        self.actions_layout.setSpacing(s(8))
        if self.backdrop is not None:
            self.backdrop.setStyleSheet("#backdrop { background-color: rgba(0, 0, 0, 128); }")
        corner_radius = s(28) if self.sheet_type == SheetType.MODAL else s(16)
        self.sheet_container.setStyleSheet(f"""
            #sheetContainer {{
                background-color: {colors.get('card', colors['sidebar'])};
                border-top-left-radius: {corner_radius}px;
                border-top-right-radius: {corner_radius}px;
                border-bottom-left-radius: 0px;
                border-bottom-right-radius: 0px;
            }}
            #dragHandle {{
                background-color: {colors.get('muted', '#8a92a6')};
                border-radius: {s(2)}px;
            }}
            #sheetHeader {{
                font-size: {s(16)}px;
                font-weight: 600;
                color: {colors['text']};
                padding: {s(8)}px 0;
            }}
        """)
        for button in self.actions_area.findChildren(QPushButton):
            self._style_action(button)

    def _style_action(self, button: QPushButton) -> None:
        colors = self.ui.colors
        button.setStyleSheet(f"""
            QPushButton#sheetAction {{
                background-color: {colors.get('accent', '#6c8cff')};
                color: {colors.get('accent_text', '#ffffff')};
                border: none;
                border-radius: {self.ui.s(20)}px;
                padding: {self.ui.s(12)}px {self.ui.s(24)}px;
                font-size: {self.ui.s(14)}px;
                font-weight: 500;
            }}
            QPushButton#sheetAction:hover {{
                background-color: {self._adjust_color(colors.get('accent', '#6c8cff'), 0.1)};
            }}
        """)

    def set_header(self, text: str) -> None:
        self.header.setText(text)
        self.header.show()
        if self._visible:
            self._layout_sheet()

    def add_widget(self, widget: QWidget) -> None:
        self.content_layout.addWidget(widget)
        if self._visible:
            self._layout_sheet()

    def add_action(self, text: str, callback: Callable[[], None]) -> QPushButton:
        button = QPushButton(text, self.actions_area)
        button.setObjectName("sheetAction")
        button.setAccessibleName(text)
        button.clicked.connect(lambda _=False: callback())
        self._style_action(button)
        self.ui.watch(button, lambda b=button: self._style_action(b))
        self.actions_layout.addWidget(button)
        if self._visible:
            self._layout_sheet()
        return button

    def show_sheet(self, parent_widget: QWidget | None = None) -> None:
        for animation in (self.anim, self._backdrop_anim):
            if animation is not None:
                animation.stop()
        if parent_widget is not None and parent_widget is not self._parent_widget:
            if self._parent_widget is not None:
                self._parent_widget.removeEventFilter(self)
            self._parent_widget = parent_widget
            self.setParent(parent_widget)
            parent_widget.installEventFilter(self)
        if self._parent_widget is not None:
            self.setGeometry(self._parent_widget.rect())
        self._layout_sheet()
        self._visible = True
        self.show()
        self.raise_()
        if self.backdrop is not None:
            self.backdrop.setGeometry(self.rect())
            self.backdrop.raise_()
            self.sheet_container.raise_()
            if self._backdrop_opacity is not None:
                self._backdrop_opacity.setOpacity(0.0 if not self.ui.reduce_motion else 1.0)
                if not self.ui.reduce_motion:
                    self._backdrop_anim = QPropertyAnimation(self._backdrop_opacity, b"opacity", self)
                    self._backdrop_anim.setDuration(self.ui.ms("reveal_ms"))
                    self._backdrop_anim.setStartValue(0.0)
                    self._backdrop_anim.setEndValue(1.0)
                    self._backdrop_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                    self._backdrop_anim.start()
        self._animate_in()

    def dismiss(self) -> None:
        if self._visible:
            if self.anim is not None:
                self.anim.stop()
            if self._backdrop_anim is not None:
                self._backdrop_anim.stop()
            self._animate_out()

    def _layout_sheet(self) -> None:
        if self.backdrop is not None:
            self.backdrop.setGeometry(self.rect())
        available_height = max(1, self.height())
        preferred = max(self.ui.s(120), self.sheet_container.sizeHint().height())
        sheet_height = min(preferred, max(1, round(available_height * 0.9)))
        self.sheet_container.setGeometry(0, available_height - sheet_height, self.width(), sheet_height)

    def _animate_in(self) -> None:
        end = self.sheet_container.pos()
        start = QPoint(0, self.height())
        if self.ui.reduce_motion:
            self.sheet_container.move(end)
            return
        self.sheet_container.move(start)
        self.anim = QPropertyAnimation(self.sheet_container, b"pos", self)
        self.anim.setDuration(self.ui.ms("reveal_ms"))
        self.anim.setStartValue(start)
        self.anim.setEndValue(end)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.start()

    def _animate_out(self) -> None:
        if self.ui.reduce_motion:
            self._on_animation_finished()
            return
        start = self.sheet_container.pos()
        end = QPoint(0, self.height())
        self.anim = QPropertyAnimation(self.sheet_container, b"pos", self)
        self.anim.setDuration(self.ui.ms("transition_ms"))
        self.anim.setStartValue(start)
        self.anim.setEndValue(end)
        self.anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self.anim.finished.connect(self._on_animation_finished)
        self.anim.start()
        if self._backdrop_opacity is not None:
            self._backdrop_anim = QPropertyAnimation(self._backdrop_opacity, b"opacity", self)
            self._backdrop_anim.setDuration(self.ui.ms("transition_ms"))
            self._backdrop_anim.setStartValue(1.0)
            self._backdrop_anim.setEndValue(0.0)
            self._backdrop_anim.setEasingCurve(QEasingCurve.Type.InCubic)
            self._backdrop_anim.start()

    def _on_animation_finished(self) -> None:
        self.hide()
        self._visible = False
        self.dismissed.emit()

    def _on_backdrop_click(self, event) -> None:
        if self.sheet_type == SheetType.MODAL and event.button() == Qt.MouseButton.LeftButton:
            self.dismiss()

    def _adjust_color(self, color: str, factor: float) -> str:
        from PySide6.QtGui import QColor
        parsed = QColor(color)
        return parsed.lighter(int(100 + factor * 100)).name() if parsed.lightness() > 128 else parsed.darker(int(100 + factor * 100)).name()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._visible:
            self._layout_sheet()
            self.sheet_container.raise_()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.backdrop and event.type() == QEvent.Type.MouseButtonPress:
            self._on_backdrop_click(event)
            return True
        if watched is self._parent_widget and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._parent_widget.rect())
            if self._visible:
                self._layout_sheet()
        return super().eventFilter(watched, event)
