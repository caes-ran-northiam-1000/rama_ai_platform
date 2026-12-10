"""TFCC Studio card look for drawers and side panels.

Ported from TFCC Studio (``studio/widgets.py`` and ``studio/window.py``):

* :class:`CardDelegate` paints every row as a neutral grey card with a
  two-line title and subtitle; section headers stay plain text.
* :class:`CardList` is the list that hosts those rows, with animated hover and
  press states and the floating edge-jump button.
* :class:`RecentsPanel` is the "Recents" side panel: a heading, a search box
  and the card list.
* :class:`RecentBar` is the "Recent:" picker bar above a viewer.
* :class:`SquircleCombo` is a ``QComboBox``-style dropdown drawn as a squircle.

Rows carry a role in ``Qt.UserRole``. Section headers use the tuple ``("h",)``.
"""

from __future__ import annotations

from typing import Any, Iterable

from PySide6.QtCore import QEvent, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from rashell.widgets.rounded_list import (
    SUBTITLE_ROLE,
    RoundedItemDelegate,
    colors_for,
    install_edge_jump,
)
from rashell.widgets.squircle_select import Option, SquircleSelect

HEADER_ROLE = ("h",)


class CardDelegate(RoundedItemDelegate):
    """Rounded row with a permanent neutral card behind every enabled row."""

    # Dark-grey label colours for card rows.
    _TITLE = QColor("#3f3f46")
    _SUB = QColor("#6b6b74")

    def __init__(self, parent=None, card_bg: bool = True):
        super().__init__(parent)
        self._card_bg = card_bg

    def paint(self, painter, option, index):
        c = colors_for(option.widget)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(
            self.INSET_X, self.INSET_Y, -self.INSET_X, -self.INSET_Y)
        card = QPainterPath()
        card.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        if self._card_bg:
            painter.fillPath(card, QColor(140, 140, 140, 30))
        view = option.widget
        h = view.hover_strength(index.row()) if hasattr(view, "hover_strength") else 0.0
        if h > 0.001 and enabled:
            hc = QColor(c.hover)
            hc.setAlphaF(min(1.0, hc.alphaF() * h))
            painter.fillPath(card, hc)
        if selected and self._card_bg:
            fill = QColor(c.accent)
            fill.setAlphaF(0.16)
            painter.fillPath(card, fill)

        x = rect.left() + 14
        right = rect.right() - 14
        title = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        sub = index.data(SUBTITLE_ROLE)
        title_col = self._TITLE if enabled else self._SUB
        font = QFont(view.font())
        if selected:
            font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = QFontMetrics(font)
        if sub:
            sfont = QFont(view.font())
            sfont.setPointSizeF(max(7.0, sfont.pointSizeF() - 1.5))
            sfm = QFontMetrics(sfont)
            gap = 2
            block = fm.height() + gap + sfm.height()
            top = rect.center().y() - block / 2
            painter.setPen(title_col)
            painter.drawText(QRectF(x, top, right - x, fm.height()),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             fm.elidedText(title, Qt.TextElideMode.ElideRight, int(right - x)))
            painter.setFont(sfont)
            painter.setPen(self._SUB)
            painter.drawText(QRectF(x, top + fm.height() + gap, right - x, sfm.height()),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             sfm.elidedText(str(sub), Qt.TextElideMode.ElideRight, int(right - x)))
        else:
            painter.setPen(title_col)
            painter.drawText(QRectF(x, rect.top(), right - x, rect.height()),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             fm.elidedText(title, Qt.TextElideMode.ElideRight, int(right - x)))
        painter.restore()


class CardList(QListWidget):
    """QListWidget with animated hover and press state for :class:`CardDelegate`."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keyboard_nav = False
        self._hover_row = -1
        self._pressed_row = -1
        self._alpha: dict[int, float] = {}
        self._anims: dict[int, QVariantAnimation] = {}
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setItemDelegate(CardDelegate(self))
        self.setStyleSheet("QListWidget { background: transparent; outline: 0; }")
        self.viewport().setAutoFillBackground(False)
        install_edge_jump(self)

    # -- state read by the delegate ------------------------------------------
    def hover_strength(self, row: int) -> float:
        return self._alpha.get(row, 0.0)

    def is_pressed(self, row: int) -> bool:
        return row == self._pressed_row and row == self._hover_row

    def _fade(self, row: int, to: float) -> None:
        if row < 0:
            return
        anim = self._anims.get(row)
        if anim is None:
            anim = QVariantAnimation(self)
            anim.valueChanged.connect(lambda v, r=row: self._set_alpha(r, float(v)))
            self._anims[row] = anim
        anim.stop()
        anim.setDuration(140 if to > 0 else 220)
        anim.setStartValue(self._alpha.get(row, 0.0))
        anim.setEndValue(float(to))
        anim.start()

    def _set_alpha(self, row: int, v: float) -> None:
        self._alpha[row] = v
        idx = self.model().index(row, 0)
        if idx.isValid():
            self.viewport().update(self.visualRect(idx))

    def _set_hover(self, row: int) -> None:
        if row == self._hover_row:
            return
        self._fade(self._hover_row, 0.0)
        self._hover_row = row
        self._fade(row, 1.0)

    # -- events ----------------------------------------------------------------
    def mouseMoveEvent(self, e) -> None:
        self.keyboard_nav = False
        pos = e.position().toPoint()
        item = self.itemAt(pos)
        enabled = item is not None and bool(item.flags() & Qt.ItemFlag.ItemIsEnabled)
        idx = self.indexAt(pos)
        self._set_hover(idx.row() if enabled and idx.isValid() else -1)
        self.setCursor(Qt.CursorShape.PointingHandCursor if enabled
                       else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(e)

    def leaveEvent(self, e) -> None:
        self._set_hover(-1)
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        self.keyboard_nav = False
        idx = self.indexAt(e.position().toPoint())
        self._pressed_row = idx.row() if idx.isValid() else -1
        self.viewport().update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._pressed_row = -1
        self.viewport().update()
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e) -> None:
        self.keyboard_nav = True
        super().keyPressEvent(e)
        self.viewport().update()

    def wheelEvent(self, e) -> None:
        super().wheelEvent(e)
        idx = self.indexAt(self.viewport().mapFromGlobal(self.cursor().pos()))
        self._set_hover(idx.row() if idx.isValid() else -1)

    def changeEvent(self, e) -> None:
        if e.type() == QEvent.Type.PaletteChange:
            self.viewport().update()
        super().changeEvent(e)


def section_header(text: str) -> QListWidgetItem:
    """A non-selectable heading row ("Workspaces", "Folders")."""
    item = QListWidgetItem(text)
    item.setData(Qt.ItemDataRole.UserRole, HEADER_ROLE)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled
                  & ~Qt.ItemFlag.ItemIsSelectable)
    return item


def card_row(text: str, role: Any, subtitle: str = "", tip: str = "") -> QListWidgetItem:
    """A card row. ``role`` is returned through ``Qt.UserRole``."""
    item = QListWidgetItem(text)
    item.setData(Qt.ItemDataRole.UserRole, role)
    if subtitle:
        item.setData(SUBTITLE_ROLE, subtitle)
    if tip:
        item.setToolTip(tip)
    return item


class RecentsPanel(QWidget):
    """Side-panel "Recents": heading, search box and a searchable card list.

    ``set_items`` takes ``(title, doc_id, subtitle)`` tuples, newest first.
    ``activated`` emits the ``doc_id`` of the row the user opens.
    """

    activated = Signal(object)

    def __init__(self, parent: QWidget | None = None, empty_text: str = "Nothing opened yet"):
        super().__init__(parent)
        self._items: list[tuple[str, Any, str]] = []
        self._empty_text = empty_text
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        self.title = QLabel("Recents")
        self.title.setObjectName("recentsTitle")
        lay.addWidget(self.title)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search recents\u2026")
        self.search.textChanged.connect(lambda _t: self._populate())
        lay.addWidget(self.search)

        self.list = CardList()
        self.list.setObjectName("recentsList")
        self.list.itemClicked.connect(self._emit)
        self.list.itemActivated.connect(self._emit)
        lay.addWidget(self.list, 1)

    def set_items(self, items: Iterable[tuple[str, Any, str]]) -> None:
        self._items = list(items)
        self._populate()

    def _populate(self) -> None:
        query = self.search.text().strip().lower()
        self.list.clear()
        shown = 0
        for title, doc_id, subtitle in self._items:
            if query and query not in title.lower():
                continue
            self.list.addItem(card_row(title, doc_id, subtitle))
            shown += 1
        if shown == 0:
            empty = QListWidgetItem("No matches" if query else self._empty_text)
            empty.setFlags(empty.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.list.addItem(empty)

    def _emit(self, item: QListWidgetItem) -> None:
        doc_id = item.data(Qt.ItemDataRole.UserRole)
        if doc_id is not None and item.flags() & Qt.ItemFlag.ItemIsEnabled:
            self.activated.emit(doc_id)


class SquircleCombo(QWidget):
    """QComboBox-compatible dropdown drawn with :class:`SquircleSelect`.

    Keeps ``addItem``, ``currentData``, ``findData`` and ``blockSignals``
    semantics, so existing combo code works unchanged.
    """

    currentIndexChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._items: list[tuple[str, object]] = []
        self._sel = SquircleSelect(parent=self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._sel)
        self._sel.currentIndexChanged.connect(
            lambda i: self.currentIndexChanged.emit(i))
        self.setSizePolicy(self._sel.sizePolicy())
        self.setMinimumHeight(self._sel.minimumHeight())

    def _push(self) -> None:
        opts = [Option(t, v) for t, v in self._items]
        cur = self._sel.currentIndex()
        self._sel.setOptions(opts, current=cur if 0 <= cur < len(opts) else -1)

    def addItem(self, text: str, data: object = None) -> None:
        self._items.append((text, data))
        first = len(self._items) == 1
        self._push()
        if first:
            self.setCurrentIndex(0)

    def insertItem(self, index: int, text: str, data: object = None) -> None:
        self._items.insert(max(0, min(index, len(self._items))), (text, data))
        self._push()

    def removeItem(self, index: int) -> None:
        if 0 <= index < len(self._items):
            self._items.pop(index)
            self._push()

    def clear(self) -> None:
        self._items.clear()
        self._sel.setOptions([], current=-1)

    def count(self) -> int:
        return len(self._items)

    def findData(self, data: object) -> int:
        for i, (_t, v) in enumerate(self._items):
            if v == data:
                return i
        return -1

    def currentIndex(self) -> int:
        return self._sel.currentIndex()

    def currentText(self) -> str:
        return self._sel.currentText()

    def currentData(self):
        return self._sel.currentValue()

    def setCurrentIndex(self, i: int) -> None:
        self._sel.setCurrentIndex(i)

    def setCurrentText(self, text: str) -> None:
        for i, (t, _v) in enumerate(self._items):
            if t == text:
                self.setCurrentIndex(i)
                return

    def sizeHint(self):
        return self._sel.sizeHint()

    def minimumSizeHint(self):
        return self._sel.minimumSizeHint()


class RecentBar(QWidget):
    """The "Recent:" picker above a viewer: a label and a :class:`SquircleCombo`.

    The combo's first entry is the current document. ``changed`` emits the
    chosen entry's data (``None`` for the current document).
    """

    changed = Signal(object)

    def __init__(self, parent: QWidget | None = None, first_label: str = "Current output"):
        super().__init__(parent)
        self._first_label = first_label
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(8)
        row.addWidget(QLabel("Recent:"))
        self.combo = SquircleCombo()
        self.combo.setMinimumWidth(280)
        self.combo.addItem(first_label, None)
        self.combo.currentIndexChanged.connect(
            lambda _i: self.changed.emit(self.combo.currentData()))
        row.addWidget(self.combo, 1)

    def set_documents(self, docs: Iterable[tuple[str, Any]]) -> None:
        """Replace the list. Each entry is ``(title, doc_id)``."""
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(self._first_label, None)
        for title, doc_id in docs:
            self.combo.addItem(title, doc_id)
        self.combo.blockSignals(False)
