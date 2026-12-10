"""Small reusable controls used inside the composer toolbar.

Every control exposes ``apply_theme(theme)`` so the composer can re-skin
anything placed inside it, including widgets supplied by the host app.
"""
from __future__ import annotations

from typing import Optional, Sequence

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPainter, QPen
from PySide6.QtWidgets import QMenu, QToolButton, QWidget

from .icons import icon
from .theme import Theme, css, current_theme, qcolor


class IconButton(QToolButton):
    """Round, flat, icon-only button (the "+" and "/" buttons)."""

    def __init__(self, name: str, tooltip: str = "", size: int = 32,
                 icon_px: int = 18, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._name = name
        self._icon_px = icon_px
        self.setFixedSize(size, size)
        self.setIconSize(QSize(icon_px, icon_px))
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAutoRaise(True)
        self.apply_theme(current_theme())

    def set_icon_name(self, name: str) -> None:
        self._name = name
        self.apply_theme(self._theme)

    def apply_theme(self, t: Theme) -> None:
        self._theme = t
        self.setIcon(icon(self._name, t.text_muted, self._icon_px,
                          disabled_color=t.text_faint))
        r = self.width() // 2
        self.setStyleSheet(
            f"QToolButton{{border:none;border-radius:{r}px;background:transparent;}}"
            f"QToolButton:hover{{background:{css(t.hover)};}}"
            f"QToolButton:pressed{{background:{css(t.pressed)};}}")


class Chip(QToolButton):
    """Pill button with a dropdown menu (permission mode, model picker...).

    items: sequence of (value, label). ``valueChanged`` fires with the value.
    """

    valueChanged = Signal(str)

    def __init__(self, items: Sequence[tuple[str, str]] = (),
                 value: Optional[str] = None, icon_name: Optional[str] = None,
                 max_text_width: int = 150, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._items: list[tuple[str, str]] = []
        self._value: Optional[str] = None
        self._icon_name = icon_name
        self._max_text = max_text_width
        self._menu = QMenu(self)
        self._group = QActionGroup(self)
        self._group.setExclusive(True)
        self._group.triggered.connect(self._on_triggered)
        self.setMenu(self._menu)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setIconSize(QSize(16, 16))
        self.setFixedHeight(30)
        self._theme = current_theme()
        self.set_items(items, value)
        self.apply_theme(self._theme)

    # -- data -----------------------------------------------------------
    def set_items(self, items: Sequence[tuple[str, str]],
                  value: Optional[str] = None) -> None:
        for a in list(self._group.actions()):
            self._group.removeAction(a)
            self._menu.removeAction(a)
        self._items = list(items)
        for val, label in self._items:
            act = QAction(label, self._group)
            act.setCheckable(True)
            act.setData(val)
            self._menu.addAction(act)
        keys = [v for v, _ in self._items]
        self._set_value(value if value in keys else (keys[0] if keys else None),
                        emit=False)

    def value(self) -> Optional[str]:
        return self._value

    def set_value(self, value: str) -> None:
        self._set_value(value, emit=False)

    def set_leading_icon(self, name: Optional[str]) -> None:
        self._icon_name = name
        self.apply_theme(self._theme)

    def _on_triggered(self, act: QAction) -> None:
        self._set_value(act.data(), emit=True)

    def _set_value(self, value: Optional[str], emit: bool) -> None:
        changed = value != self._value
        self._value = value
        for a in self._group.actions():
            a.setChecked(a.data() == value)
        label = dict(self._items).get(value, "")
        self.setToolTip(label)
        self.setText(self.fontMetrics().elidedText(
            label, Qt.TextElideMode.ElideRight, self._max_text))
        if emit and changed and value is not None:
            self.valueChanged.emit(value)

    # -- style ----------------------------------------------------------
    def apply_theme(self, t: Theme) -> None:
        self._theme = t
        if self._icon_name:
            self.setIcon(icon(self._icon_name, t.text_muted, 16))
            self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        else:
            self.setIcon(QIcon())
            self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setStyleSheet(
            f"QToolButton{{border:none;border-radius:15px;padding:0 10px;"
            f"background:transparent;color:{t.text_muted};font-size:{t.small_size}px;}}"
            f"QToolButton:hover,QToolButton:open{{background:{css(t.hover)};color:{t.text};}}"
            f"QToolButton::menu-indicator{{image:none;width:0px;}}"
            f"QMenu{{background:{t.card};border:1px solid {t.border};padding:4px;"
            f"color:{t.text};font-size:{t.small_size}px;}}"
            f"QMenu::item{{padding:6px 20px;border-radius:6px;}}"
            f"QMenu::item:selected{{background:{css(t.hover)};}}")
        self._set_value(self._value, emit=False)


class Spinner(QWidget):
    """Indeterminate arc spinner. Call start()/stop()."""

    def __init__(self, size: int = 22, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angle = 0
        self._theme = current_theme()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def apply_theme(self, t: Theme) -> None:
        self._theme = t
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle + 6) % 360
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        pen = QPen(qcolor(self._theme.border), 2.4)
        p.setPen(pen)
        p.drawEllipse(r)
        pen.setColor(qcolor(self._theme.text_faint))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(r, int(-self._angle * 16), 90 * 16)


class SendButton(QToolButton):
    """Circular primary action. Modes: "send" (arrow) and "stop" (square)."""

    def __init__(self, size: int = 36, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._mode = "send"
        self._size = size
        self.setFixedSize(size, size)
        self.setIconSize(QSize(18, 18))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._theme = current_theme()
        self.apply_theme(self._theme)

    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        if mode != self._mode:
            self._mode = mode
            self.apply_theme(self._theme)

    def apply_theme(self, t: Theme) -> None:
        self._theme = t
        glyph = "stop" if self._mode == "stop" else "arrow_up"
        self.setIcon(icon(glyph, t.send_fg, 18, 2.0))
        self.setToolTip("Stop" if self._mode == "stop" else "Send")
        hover = qcolor(t.send_bg).lighter(125).name()
        self.setStyleSheet(
            f"QToolButton{{border:none;border-radius:{self._size // 2}px;"
            f"background:{t.send_bg};}}"
            f"QToolButton:hover{{background:{hover};}}"
            f"QToolButton:disabled{{background:{t.send_disabled};}}")
