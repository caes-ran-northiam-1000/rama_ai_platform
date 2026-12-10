"""DropDown: trigger + independent floating option popup."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core.runtime import current_ui, px

if TYPE_CHECKING:
    from ..style.ui_style import UIStyle


class OptionRow(QWidget):
    """Single selectable row: top-aligned check + wrapped label."""

    def __init__(self, index: int, text: str, selected: bool, popup: OptionPopup):
        super().__init__(popup.list_widget)
        self.index = index
        self._popup = popup
        self.setObjectName("optRow")
        self.setAccessibleName(text)
        # a Python QWidget subclass only paints QSS backgrounds with this.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setProperty("selected", "true" if selected else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        ui = popup.ui
        row = QHBoxLayout(self)
        row.setContentsMargins(px(ui, 12), px(ui, 9), px(ui, 12), px(ui, 9))
        row.setSpacing(px(ui, 8))
        check = QLabel("\u2713" if selected else "")
        check.setObjectName("optCheck")
        check.setFixedWidth(px(ui, 16))
        check.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        row.addWidget(check, 0, Qt.AlignmentFlag.AlignTop)
        label = QLabel(text)
        label.setObjectName("optText")
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(label, 1)

    def mousePressEvent(self, _event) -> None:
        self._popup.choose(self.index)

    def enterEvent(self, _event) -> None:
        self._popup.set_hover(self.index)

    def leaveEvent(self, _event) -> None:
        self._popup.set_hover(-1)


class OptionPopup(QWidget):
    """Independent floating popup: scrollable options, click/Escape to close.

    Emits `closed` exactly once when it hides, then deletes itself.
    """

    chosen = Signal(int)
    closed = Signal()

    def __init__(
        self, items: list[str], current: int, width: int, parent=None,
        ui: UIStyle | None = None,
    ):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.ui = ui or current_ui()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._items = items
        self._current = current
        self._hover = -1
        self._focus = max(current, 0)
        self._closed = False

        box = QFrame()
        box.setObjectName("dropPopup")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)   # no phantom 8 px offset
        outer.addWidget(box)
        layout = QVBoxLayout(box)
        m = px(self.ui, 6)
        layout.setContentsMargins(m, m, m, m)
        layout.setSpacing(0)

        self.scroll = QScrollArea()            # kept so we can scroll to rows
        self.scroll.setObjectName("dropScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setMaximumHeight(px(self.ui, 260))
        self.list_widget = QWidget()
        self.rows_layout = QVBoxLayout(self.list_widget)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(px(self.ui, 3))
        self.scroll.setWidget(self.list_widget)
        layout.addWidget(self.scroll, 1)

        for index, text in enumerate(items):
            self.rows_layout.addWidget(OptionRow(index, text, index == current, self))
        self.setFixedWidth(width)
        self._repolish()                        # paint the initial focus row now

    # -- interaction ---------------------------------------------------------
    def choose(self, index: int) -> None:
        self.chosen.emit(index)
        self.hide()

    def set_hover(self, index: int) -> None:
        if index == self._hover:
            return
        self._hover = index
        self._repolish()

    def _repolish(self) -> None:
        for i in range(self.rows_layout.count()):
            row = self.rows_layout.itemAt(i).widget()
            state = "true" if i == self._current else "false"
            focus = "true" if i == self._focus else "false"
            hover = "true" if i == self._hover else "false"
            row.setProperty("selected", state)
            row.setProperty("focused", focus)
            row.setProperty("hovered", hover)
            row.style().unpolish(row)
            row.style().polish(row)

    def _reveal_focus(self) -> None:
        """ scroll the focused row into view (works for long lists)."""
        if 0 <= self._focus < self.rows_layout.count():
            row = self.rows_layout.itemAt(self._focus).widget()
            if row is not None:
                self.scroll.ensureWidgetVisible(row)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._reveal_focus)  # after layout has real geometry

    def hideEvent(self, event) -> None:
        """ always report closing (click-outside, Esc, choice) and clean up."""
        super().hideEvent(event)
        if not self._closed:
            self._closed = True
            self.closed.emit()
            self.deleteLater()

    def keyPressEvent(self, event) -> None:
        count = self.rows_layout.count()
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
        elif event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and count:
            step = 1 if event.key() == Qt.Key.Key_Down else -1
            self._focus = (self._focus + step) % count
            self._repolish()
            self._reveal_focus()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and count:
            self.choose(self._focus)
        else:
            super().keyPressEvent(event)


class SelectTrigger(QWidget):
    """Value box + right chevron that flips when the popup is open."""

    clicked = Signal()

    def __init__(self, parent=None, ui: UIStyle | None = None):
        super().__init__(parent)
        self.ui = ui or current_ui()
        self.setObjectName("selectTrigger")
        # required for QSS border/background on a Python QWidget subclass.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)   # keyboard reachable
        self._row = QHBoxLayout(self)
        self.text_label = QLabel("")
        self.text_label.setObjectName("selectText")
        self.text_label.setTextFormat(Qt.TextFormat.PlainText)
        self._row.addWidget(self.text_label, 1)
        self.chevron = QLabel("\u25be")
        self.chevron.setObjectName("selectChevron")
        self._row.addWidget(self.chevron, 0)
        if self.ui is not None:
            self.ui.watch(self, self.rescale)
        else:
            self.rescale()

    def rescale(self) -> None:
        """ zoom-aware height and margins (was fixed 30 px / 10,0,8,0)."""
        ui = self.ui
        self.setFixedHeight(px(ui, 30))
        self._row.setContentsMargins(px(ui, 10), 0, px(ui, 8), 0)
        self._row.setSpacing(px(ui, 6))

    def set_value(self, text: str) -> None:
        self.text_label.setText(text)
        self.setToolTip(text)

    def set_open(self, open_: bool) -> None:
        self.chevron.setText("\u25b4" if open_ else "\u25be")
        self.setProperty("open", "true" if open_ else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, _event) -> None:
        self.clicked.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() in (
            Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space, Qt.Key.Key_Down,
        ):
            self.clicked.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class DropDown(QWidget):
    """Custom select: trigger button + independent floating option popup."""

    def __init__(self, combo: QComboBox, parent: QWidget | None = None,
                 ui: UIStyle | None = None):
        super().__init__(parent)
        self.field = combo
        self.ui = ui or current_ui()
        combo.setParent(self)
        combo.hide()
        self.trigger = SelectTrigger(self, self.ui)
        self.setFocusProxy(self.trigger)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.trigger, 1)
        self._popup_win: OptionPopup | None = None
        combo.currentIndexChanged.connect(self._sync_trigger)
        combo.model().rowsInserted.connect(lambda *_a: self._sync_trigger())
        combo.model().rowsRemoved.connect(lambda *_a: self._sync_trigger())
        self._sync_trigger()
        self.trigger.clicked.connect(self._popup)

    def refresh(self) -> None:
        """Re-read the combo (needed after it was changed with signals blocked)."""
        self._sync_trigger()

    def _sync_trigger(self, *_args) -> None:
        text = self.field.currentText() or ("Select\u2026" if self.field.count() == 0 else "")
        self.trigger.set_value(text)
        self.trigger.setAccessibleName(self.field.accessibleName() or text or "Select option")

    def _popup(self) -> None:
        if self.field.count() == 0:
            return
        if self._popup_win is not None:
            self._popup_win.hide()      # fires `closed` -> _popup_closed()
            self._popup_win = None
        ui = self.ui
        width = max(self.trigger.width(), px(ui, 280))
        screen = QGuiApplication.screenAt(self.mapToGlobal(QPoint(0, 0)))
        if screen is not None:
            width = min(width, screen.availableGeometry().width() - 32)
        popup = OptionPopup(
            [self.field.itemText(i) for i in range(self.field.count())],
            self.field.currentIndex(), width, self, ui,
        )
        popup.chosen.connect(self._apply_choice)
        popup.closed.connect(self._popup_closed)         # (was `destroyed`)
        gap = px(ui, 4)
        pos = self.mapToGlobal(QPoint(0, self.height() + gap))
        area = (screen.availableGeometry() if screen is not None
                else QGuiApplication.primaryScreen().availableGeometry())
        est_h = min(px(ui, 300), popup.sizeHint().height() or px(ui, 260))
        if pos.y() + est_h > area.bottom() - 14:
            pos = self.mapToGlobal(QPoint(0, -est_h - gap))
        pos.setX(min(max(pos.x(), area.left() + 14), area.right() - width - 14))
        pos.setY(min(max(pos.y(), area.top() + 14), area.bottom() - est_h - 14))
        popup.move(pos)
        self._popup_win = popup
        self.trigger.set_open(True)
        popup.show()
        popup.raise_()
        popup.setFocus()

    def _popup_closed(self) -> None:
        """ runs on every close path: resets the chevron + accent border."""
        self._popup_win = None
        try:
            self.trigger.set_open(False)
        except RuntimeError:
            pass

    def _apply_choice(self, index: int) -> None:
        if 0 <= index < self.field.count():
            self.field.setCurrentIndex(index)

    def __getattr__(self, name):
        # same recursion guard as Stepper.
        if name == "field" or name.startswith("__"):
            raise AttributeError(name)
        return getattr(self.field, name)
