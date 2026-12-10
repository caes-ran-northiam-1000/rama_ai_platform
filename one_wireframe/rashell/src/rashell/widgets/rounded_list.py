"""
rounded_list.py - round-cornered hover + selection effects for list options (PySide6)

    from rounded_list import RoundedListView

    view = RoundedListView()
    view.add_option("Inbox", subtitle="12 unread", icon=my_qicon)
    view.add_option("Drafts")
    view.currentRowChanged.connect(print)

Works with a normal QListView + model too: just call
    view.setItemDelegate(RoundedItemDelegate(view))
and use the RoundedListView subclass (it supplies the animated hover state).

Effects
  * Hover: rounded pill that fades in/out per row
  * Press: pill deepens while the mouse button is down
  * Selected: accent-tinted rounded pill with a thin accent border, accent text
  * Keyboard focus: soft accent outline (only when navigating by keyboard)
  * Optional icon + subtitle per row, disabled rows dimmed, theme aware (auto light/dark)
"""
from __future__ import annotations

import sys
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QModelIndex, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFrame, QLabel, QListView, QStyle, QStyledItemDelegate,
    QStyleOptionViewItem, QToolButton, QVBoxLayout, QWidget,
)
from rashell.diagnostics import debug_exception

SUBTITLE_ROLE = Qt.UserRole + 1


@dataclass(frozen=True)
class ListColors:
    text: QColor
    muted: QColor
    hover: QColor          # base colour of hover pill (alpha is animated)
    accent: QColor
    bg: QColor


LIGHT = ListColors(QColor("#1c1c21"), QColor("#7a7a85"), QColor(0, 0, 0, 20),
                   QColor("#4c6ef5"), QColor("#ffffff"))
DARK = ListColors(QColor("#ececf2"), QColor("#9a9aa7"), QColor(255, 255, 255, 22),
                  QColor("#8097ff"), QColor("#1e1e22"))


def colors_for(widget: QWidget) -> ListColors:
    return DARK if widget.palette().base().color().lightness() < 128 else LIGHT



class _EdgeJumpFilter(QObject):
    def __init__(self, widget, btn, place):
        super().__init__(widget)
        self._w, self._btn, self._place = widget, btn, place

    def eventFilter(self, obj, ev):
        if obj is self._w and ev.type() == QEvent.Resize:
            self._place()
        return False


def install_edge_jump(widget: QWidget) -> None:
    """Non-intrusive edge-jump FAB for any scrollable widget: scroll away from
    an edge -> a small chevron offers the jump back (up-arrow to top,
    down-arrow to latest/bottom). Auto-hides at the edge it points to."""
    try:
        bar = widget.verticalScrollBar()
    except (AttributeError, RuntimeError) as exc:
        debug_exception("attaching scroll-edge controls", exc)
        return
    if bar is None:
        return
    c = colors_for(widget)

    btn = QToolButton(widget)
    btn.setObjectName("edgeJumpFab")
    btn.setFixedSize(26, 26)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setStyleSheet(f"""
        QToolButton#edgeJumpFab {{
            border-radius: 13px; background: {c.bg.name()};
            color: {c.muted.name()};
            border: 1px solid {c.hover.name()}; font-size: 13px; }}
        QToolButton#edgeJumpFab:hover {{
            background: {c.hover.name()}; color: {c.text.name()}; }}
    """)
    btn.hide()
    state = {"dir": 0, "old": 0}

    def _place() -> None:
        btn.move(widget.width() - btn.width() - 10,
                 widget.height() - btn.height() - 10)
        btn.raise_()

    def _refresh() -> None:
        mx, v = bar.maximum(), bar.value()
        if mx <= 0:
            btn.hide()
            return
        if state["dir"] > 0:                     # scrolled down -> back to top
            if v <= 0:
                btn.hide()
            else:
                btn.setText("\u2191")
                btn.show()
                _place()
        else:                                    # default: jump to latest
            if v >= mx:
                btn.hide()
            else:
                btn.setText("\u2193")
                btn.show()
                _place()

    def _on_value(v: int) -> None:
        if v > state["old"]:
            state["dir"] = 1
        elif v < state["old"]:
            state["dir"] = -1
        state["old"] = v
        _refresh()

    def _jump() -> None:
        bar.setValue(0 if btn.text() == "\u2191" else bar.maximum())

    bar.valueChanged.connect(_on_value)
    bar.rangeChanged.connect(lambda *_: _refresh())
    btn.clicked.connect(_jump)
    widget.installEventFilter(_EdgeJumpFilter(widget, btn, _place))
    _refresh()


# ============================================================================
# Delegate: paints the rounded pills, icon, title and subtitle
# ============================================================================
class RoundedItemDelegate(QStyledItemDelegate):
    RADIUS = 11
    H_SINGLE = 40
    H_DOUBLE = 56
    INSET_X = 6
    INSET_Y = 2

    def sizeHint(self, option, index) -> QSize:
        sub = index.data(SUBTITLE_ROLE)
        return QSize(option.rect.width(), self.H_DOUBLE if sub else self.H_SINGLE)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        view = option.widget
        c = colors_for(view)
        selected = bool(option.state & QStyle.State_Selected)
        enabled = bool(option.state & QStyle.State_Enabled)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)

        rect = QRectF(option.rect).adjusted(self.INSET_X, self.INSET_Y, -self.INSET_X, -self.INSET_Y)
        pill = QPainterPath()
        pill.addRoundedRect(rect, self.RADIUS, self.RADIUS)

        # ---- hover pill (animated alpha, deeper while pressed)
        h = view.hover_strength(index.row()) if hasattr(view, "hover_strength") else 0.0
        if h > 0.001 and enabled:
            hc = QColor(c.hover)
            boost = 1.6 if view.is_pressed(index.row()) else 1.0
            hc.setAlphaF(min(1.0, hc.alphaF() * h * boost))
            painter.fillPath(pill, hc)

        # ---- selection pill
        if selected:
            fill = QColor(c.accent)
            fill.setAlphaF(0.16)
            painter.fillPath(pill, fill)
            edge = QColor(c.accent)
            edge.setAlphaF(0.38)
            painter.setPen(QPen(edge, 1))
            painter.drawPath(pill)

        # ---- keyboard focus ring
        if (option.state & QStyle.State_HasFocus) and view.keyboard_nav and not selected:
            ring = QColor(c.accent)
            ring.setAlphaF(0.55)
            painter.setPen(QPen(ring, 1.4))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(pill)

        # ---- content
        x = rect.left() + 14
        icon = index.data(Qt.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            s = 20
            r = QRectF(x, rect.center().y() - s / 2, s, s)
            icon.paint(painter, r.toRect(),
                       mode=QIcon.Normal if enabled else QIcon.Disabled)
            x += s + 12

        title = str(index.data(Qt.DisplayRole) or "")
        sub = index.data(SUBTITLE_ROLE)
        title_col = QColor(c.accent if selected else c.text)
        if not enabled:
            title_col = QColor(c.muted)
            title_col.setAlphaF(0.55)

        font = QFont(view.font())
        if selected:
            font.setWeight(QFont.DemiBold)
        right = rect.right() - 14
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
            painter.drawText(QRectF(x, top, right - x, fm.height()), Qt.AlignVCenter | Qt.AlignLeft,
                             fm.elidedText(title, Qt.ElideRight, int(right - x)))
            painter.setFont(sfont)
            painter.setPen(c.muted)
            painter.drawText(QRectF(x, top + fm.height() + gap, right - x, sfm.height()),
                             Qt.AlignVCenter | Qt.AlignLeft,
                             sfm.elidedText(str(sub), Qt.ElideRight, int(right - x)))
        else:
            painter.setPen(title_col)
            painter.drawText(QRectF(x, rect.top(), right - x, rect.height()),
                             Qt.AlignVCenter | Qt.AlignLeft,
                             fm.elidedText(title, Qt.ElideRight, int(right - x)))
        painter.restore()


class CardItemDelegate(RoundedItemDelegate):
    """Draw enabled rows as quiet cards for drawers and recent-item lists."""

    CARD_ALPHA = 30
    TITLE = QColor("#3f3f46")
    SUB = QColor("#6b6b74")

    def _is_card_row(self, index: QModelIndex) -> bool:
        role = index.data(Qt.ItemDataRole.UserRole)
        if isinstance(role, tuple) and role and role[0] == "h":
            return False
        return bool(index.flags() & Qt.ItemFlag.ItemIsEnabled)

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex
    ) -> None:
        if not self._is_card_row(index) or not option.state & QStyle.StateFlag.State_Enabled:
            super().paint(painter, option, index)
            return

        c = colors_for(option.widget)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        view = option.widget
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(
            self.INSET_X, self.INSET_Y, -self.INSET_X, -self.INSET_Y
        )
        card = QPainterPath()
        card.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        painter.fillPath(card, QColor(140, 140, 140, self.CARD_ALPHA))

        hover_strength = getattr(view, "hover_strength", None)
        h = hover_strength(index.row()) if callable(hover_strength) else 0.0
        if h > 0.001:
            hover = QColor(c.hover)
            hover.setAlphaF(min(1.0, hover.alphaF() * h))
            painter.fillPath(card, hover)
        if selected:
            painter.fillPath(
                card, QColor(c.accent.red(), c.accent.green(), c.accent.blue(), 40)
            )

        x = rect.left() + 14
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            size = 20
            icon_rect = QRectF(x, rect.center().y() - size / 2, size, size)
            icon.paint(
                painter,
                icon_rect.toRect(),
                mode=QIcon.Mode.Normal
                if option.state & QStyle.StateFlag.State_Enabled
                else QIcon.Mode.Disabled,
            )
            x += size + 12

        title = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        subtitle = index.data(SUBTITLE_ROLE)
        font = QFont(view.font()) if view is not None else QFont()
        if selected:
            font.setWeight(QFont.Weight.DemiBold)
        right = rect.right() - 14
        painter.setFont(font)
        metrics = QFontMetrics(font)
        if subtitle:
            subtitle_font = QFont(view.font()) if view is not None else QFont()
            subtitle_font.setPointSizeF(max(7.0, subtitle_font.pointSizeF() - 1.5))
            subtitle_metrics = QFontMetrics(subtitle_font)
            gap = 2
            block_height = metrics.height() + gap + subtitle_metrics.height()
            top = rect.center().y() - block_height / 2
            painter.setPen(self.TITLE)
            painter.drawText(
                QRectF(x, top, right - x, metrics.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(right - x)),
            )
            painter.setFont(subtitle_font)
            painter.setPen(self.SUB)
            painter.drawText(
                QRectF(
                    x, top + metrics.height() + gap, right - x, subtitle_metrics.height()
                ),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                subtitle_metrics.elidedText(
                    str(subtitle), Qt.TextElideMode.ElideRight, int(right - x)
                ),
            )
        else:
            painter.setPen(self.TITLE)
            painter.drawText(
                QRectF(x, rect.top(), right - x, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(right - x)),
            )
        painter.restore()


# ============================================================================
# View: owns the hover / press animation state
# ============================================================================
class RoundedListView(QListView):
    currentRowChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._model = QStandardItemModel(self)
        self.setModel(self._model)
        self.setItemDelegate(RoundedItemDelegate(self))

        self.setFrameShape(QFrame.NoFrame)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setUniformItemSizes(False)
        self.setStyleSheet("QListView { background: transparent; outline: 0; }")
        self.viewport().setAutoFillBackground(False)

        self.keyboard_nav = False
        self._hover_row = -1
        self._pressed_row = -1
        self._alpha: dict[int, float] = {}
        self._anims: dict[int, QVariantAnimation] = {}

        self.selectionModel().currentRowChanged.connect(lambda cur, _: self.currentRowChanged.emit(cur.row()))
        install_edge_jump(self)

    # ---- content helpers --------------------------------------------------
    def add_option(self, text: str, subtitle: str | None = None, icon: QIcon | None = None,
                   enabled: bool = True, data=None) -> QStandardItem:
        it = QStandardItem(text)
        if subtitle:
            it.setData(subtitle, SUBTITLE_ROLE)
        if icon is not None:
            it.setIcon(icon)
        if data is not None:
            it.setData(data, Qt.UserRole)
        flags = Qt.ItemIsSelectable | Qt.ItemIsEnabled if enabled else Qt.NoItemFlags
        it.setFlags(flags)
        self._model.appendRow(it)
        return it

    def current_data(self):
        i = self.currentIndex()
        return i.data(Qt.UserRole) if i.isValid() else None

    # ---- state for the delegate -------------------------------------------
    def hover_strength(self, row: int) -> float:
        return self._alpha.get(row, 0.0)

    def is_pressed(self, row: int) -> bool:
        return row == self._pressed_row and row == self._hover_row

    # ---- animation ---------------------------------------------------------
    def _fade(self, row: int, to: float):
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

    def _set_alpha(self, row: int, v: float):
        self._alpha[row] = v
        idx = self._model.index(row, 0)
        if idx.isValid():
            self.viewport().update(self.visualRect(idx))

    def _set_hover(self, row: int):
        if row == self._hover_row:
            return
        self._fade(self._hover_row, 0.0)
        self._hover_row = row
        self._fade(row, 1.0)

    # ---- events ------------------------------------------------------------
    def mouseMoveEvent(self, e):
        self.keyboard_nav = False
        idx = self.indexAt(e.position().toPoint())
        enabled = idx.isValid() and bool(self._model.flags(idx) & Qt.ItemIsEnabled)
        self._set_hover(idx.row() if enabled else -1)
        self.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._set_hover(-1)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        self.keyboard_nav = False
        idx = self.indexAt(e.position().toPoint())
        self._pressed_row = idx.row() if idx.isValid() else -1
        self.viewport().update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._pressed_row = -1
        self.viewport().update()
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        self.keyboard_nav = True
        super().keyPressEvent(e)
        self.viewport().update()

    def wheelEvent(self, e):                       # rows move under a still cursor
        super().wheelEvent(e)
        idx = self.indexAt(self.viewport().mapFromGlobal(self.cursor().pos()))
        self._set_hover(idx.row() if idx.isValid() else -1)

    def changeEvent(self, e):
        if e.type() == QEvent.PaletteChange:
            self.viewport().update()
        super().changeEvent(e)


# ============================================================================
# Demo
# ============================================================================
class Demo(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Rounded list")
        self.resize(380, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)

        self.view = RoundedListView()
        for title, sub in [
            ("Inbox", "12 unread"), ("Starred", None), ("Drafts", "3 saved"),
            ("Sent", None), ("Archive", "Older than 30 days"),
            ("Spam", None), ("Trash", "Emptied after 30 days"),
        ]:
            self.view.add_option(title, sub, data=title.lower())
        self.view.add_option("Locked folder", "Unavailable", enabled=False)
        self.view.setCurrentIndex(self.view.model().index(0, 0))

        self.status = QLabel("")
        self.status.setStyleSheet("color:#8a8a96; padding:8px 4px;")
        self.view.currentRowChanged.connect(
            lambda r: self.status.setText(f"selected: {self.view.current_data()}"))
        lay.addWidget(self.view)
        lay.addWidget(self.status)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Demo()
    w.show()
    sys.exit(app.exec())
