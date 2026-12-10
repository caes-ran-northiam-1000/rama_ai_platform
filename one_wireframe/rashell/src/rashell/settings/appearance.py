"""Appearance section: theme cards, transparency, colour filter."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.constants import (
    GRID_GAP,
    THEME_CARD_H,
    THEME_CARD_W,
    THEME_COLUMNS,
    UNLIMITED,
    VISIBLE_THEMES,
)
from ..core.themes import THEMES
from ..i18n import tr
from rashell.platform.native import capabilities
from ..widgets.select import DropDown

if TYPE_CHECKING:
    from ..core.filters import ColorFilterSettings
    from ..core.themes import Theme
    from ..style.ui_style import UIStyle
    from .page import SettingsPage


class ThemeCard(QPushButton):
    """Clickable preview of a theme: drawer, header and main surfaces.

    Previews are drawn through the active colour filter, so a card shows what
    you would actually get. The filtered palette is cached per filter setting
    instead of being recomputed on every paint.
    """

    def __init__(self, theme: Theme, ui: UIStyle):
        super().__init__()
        self.theme, self.ui = theme, ui
        self._cache: tuple[ColorFilterSettings, dict[str, str]] | None = None
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(tr(f"{theme.name} theme"))
        self.setToolTip(tr(theme.name))
        self.ui.watch(self, self.update)
        self.rescale()

    def rescale(self) -> None:
        self.setFixedSize(self.ui.s(THEME_CARD_W), self.ui.s(THEME_CARD_H))
        self.update()

    def _palette(self) -> dict[str, str]:
        flt = self.ui.filter_settings
        if self._cache is None or self._cache[0] != flt:
            self._cache = (flt, self.ui.filtered(self.theme.colors))
        return self._cache[1]

    def paintEvent(self, _event) -> None:
        c, s = self._palette(), self.ui.s
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        radius = s(10)

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.setClipPath(path)
        side, band = rect.width() * 0.28, s(18)
        painter.fillRect(rect, QColor(c["window"]))
        painter.fillRect(QRectF(rect.left(), rect.top(), side, rect.height()), QColor(c["sidebar"]))
        painter.fillRect(
            QRectF(rect.left() + side, rect.top(), rect.width() - side, band), QColor(c["card"])
        )
        painter.setClipping(False)

        checked, focused = self.isChecked(), self.hasFocus()
        if checked or focused:
            pen = QPen(QColor(c["accent"]), 2)
        else:
            pen = QPen(QColor(c["muted"] if self.underMouse() else c["border"]), 1)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        body = QRectF(rect.left() + side, rect.top() + band, rect.width() - side, rect.height() - band)
        base = QApplication.font().pointSizeF()
        font = QFont(painter.font())
        font.setPointSizeF(base * 1.15)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(c["text"]))
        painter.drawText(
            QRectF(body.left(), body.top(), body.width(), body.height() - s(22)),
            Qt.AlignmentFlag.AlignCenter,
            self.theme.name,
        )
        font.setPointSizeF(base * 0.85)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(c["muted"]))
        painter.drawText(
            QRectF(body.left(), body.bottom() - s(26), body.width(), s(16)),
            Qt.AlignmentFlag.AlignCenter,
            self.theme.mode.capitalize(),
        )
        painter.end()


class DisclosureButton(QPushButton):
    """Text + chevron toggle ("View more ⌄" / "View less ⌃"). Checked = expanded."""

    def __init__(self, ui: UIStyle, closed_text: str, open_text: str):
        super().__init__()
        self.ui = ui
        self._closed, self._open = closed_text, open_text
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(closed_text)
        ui.watch(self, self.rescale)

    def rescale(self) -> None:
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        fm, s = self.fontMetrics(), self.ui.s
        text = max(fm.horizontalAdvance(self._closed), fm.horizontalAdvance(self._open))
        return QSize(text + s(8) + s(10) + s(28), fm.height() + s(16))

    def paintEvent(self, _event) -> None:
        c, s = self.ui.colors, self.ui.s
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        hot = self.underMouse() or self.isDown()
        if hot:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["hover"]))
            painter.drawRoundedRect(rect, s(8), s(8))
        if self.hasFocus():
            painter.setPen(QPen(QColor(c["accent"]), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), s(8), s(8))

        color = QColor(c["text"] if hot else c["muted"])
        text = self._open if self.isChecked() else self._closed
        fm = QFontMetricsF(self.font())
        text_w, gap, half = fm.horizontalAdvance(text), s(8), s(5)
        x0 = (rect.width() - (text_w + gap + half * 2)) / 2

        painter.setFont(self.font())
        painter.setPen(color)
        painter.drawText(
            QRectF(x0, 0, text_w + 2, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )

        cx, cy, dy = x0 + text_w + gap + half, rect.height() / 2, half * 0.55
        chevron = QPainterPath()
        if self.isChecked():  # up
            chevron.moveTo(cx - half, cy + dy)
            chevron.lineTo(cx, cy - dy)
            chevron.lineTo(cx + half, cy + dy)
        else:  # down
            chevron.moveTo(cx - half, cy - dy)
            chevron.lineTo(cx, cy + dy)
            chevron.lineTo(cx + half, cy - dy)
        pen = QPen(color, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(chevron)
        painter.end()


def build_appearance(page: SettingsPage, layout: QVBoxLayout) -> None:
    _build_theme_picker(page, layout)
    _build_system_appearance(page, layout, list(THEMES.values()))
    _build_window_effects(page, layout)


def _build_theme_picker(page: SettingsPage, layout: QVBoxLayout) -> None:
    layout.addWidget(page._sub_heading(tr("Theme")))
    page._gap(layout, 4)

    themes = list(THEMES.values())
    group = QButtonGroup(page)
    group.setExclusive(True)

    def choose_theme(key: str) -> None:
        theme = THEMES[key]
        if page.prefs["follow_system_theme"]:
            page.prefs.set("theme_dark" if theme.mode == "dark" else "theme_light", key)
        else:
            page.prefs.set("theme", key)

    def add_card(grid: QGridLayout, theme: Theme, index: int) -> None:
        card = ThemeCard(theme, page.ui)
        card.clicked.connect(lambda _=False, key=theme.key: choose_theme(key))
        group.addButton(card)
        page.cards[theme.key] = card
        grid.addWidget(card, index // THEME_COLUMNS, index % THEME_COLUMNS)

    top = QGridLayout()
    top.setHorizontalSpacing(GRID_GAP)
    top.setVerticalSpacing(GRID_GAP)
    for index, theme in enumerate(themes[:VISIBLE_THEMES]):
        add_card(top, theme, index)
    top.setColumnStretch(THEME_COLUMNS, 1)
    layout.addLayout(top)

    extra = themes[VISIBLE_THEMES:]
    if extra:
        page._more_rows = math.ceil(len(extra) / THEME_COLUMNS)
        more = QWidget()
        more.setObjectName("settingsSection")
        grid = QGridLayout(more)
        grid.setContentsMargins(0, GRID_GAP, 0, 0)
        grid.setHorizontalSpacing(GRID_GAP)
        grid.setVerticalSpacing(GRID_GAP)
        for index, theme in enumerate(extra):
            add_card(grid, theme, index)
        grid.setColumnStretch(THEME_COLUMNS, 1)
        more.setMaximumHeight(0)
        more.hide()
        layout.addWidget(more)
        page._more = more

        page._more_anim = QPropertyAnimation(more, b"maximumHeight", page)
        page._more_anim.setDuration(page.ui.ms("reveal_ms"))
        page._more_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        page._more_anim.finished.connect(lambda: _on_more_done(page))

        toggle = DisclosureButton(page.ui, tr("View more"), tr("View less"))
        toggle.toggled.connect(lambda on: _set_expanded(page, on))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        row.addWidget(toggle)
        row.addStretch(1)
        layout.addLayout(row)
        page._toggle = toggle

        if page.prefs["theme"] in {t.key for t in extra}:
            toggle.blockSignals(True)
            toggle.setChecked(True)
            toggle.blockSignals(False)
            _set_expanded(page, True, animate=False)

def _build_system_appearance(page: SettingsPage, layout: QVBoxLayout, themes: list[Theme]) -> None:
    page._gap(layout, 14)
    layout.addWidget(page._sub_heading(tr("System appearance")))
    follow_system = QCheckBox(tr("Follow system light / dark appearance"))
    page.bind(follow_system, "follow_system_theme")
    layout.addWidget(follow_system)

    light_theme = QComboBox()
    dark_theme = QComboBox()
    light_themes = [(theme.name, theme.key) for theme in themes if theme.mode == "light"]
    dark_themes = [(theme.name, theme.key) for theme in themes if theme.mode == "dark"]
    for label, key in light_themes:
        light_theme.addItem(tr(label), key)
    for label, key in dark_themes:
        dark_theme.addItem(tr(label), key)
    light_drop = DropDown(light_theme, ui=page.ui)
    dark_drop = DropDown(dark_theme, ui=page.ui)
    page.bind(light_drop, "theme_light", visible_if=lambda prefs: prefs["follow_system_theme"])
    page.bind(dark_drop, "theme_dark", visible_if=lambda prefs: prefs["follow_system_theme"])
    page.add_field(layout, tr("Light appearance"), light_drop)
    page.add_field(layout, tr("Dark appearance"), dark_drop)

    reduce_motion = QCheckBox(tr("Reduce motion and animations"))
    page.bind(reduce_motion, "reduce_motion")
    layout.addWidget(reduce_motion)

    high_contrast = QCheckBox(tr("Increase interface contrast"))
    page.bind(high_contrast, "high_contrast")
    layout.addWidget(high_contrast)


def _build_window_effects(page: SettingsPage, layout: QVBoxLayout) -> None:
    page._gap(layout, 14)
    layout.addWidget(page._sub_heading(tr("Window and effects")))
    reduce = QCheckBox(tr("Reduce transparency"))
    page.bind(reduce, "reduce_transparency")
    layout.addWidget(reduce)
    hint = QLabel(tr(
    "Disables translucent surfaces. macOS supports translucent chrome; "
    "supported Windows 11 systems can use native Mica or Acrylic backdrops."
    ))
    hint.setObjectName("sectionSub")
    hint.setWordWrap(True)
    layout.addWidget(hint)

    caps = capabilities()
    frame = QComboBox()
    frame.addItem(tr("Native title bar (recommended)"), "native")
    frame.addItem(tr("Custom frameless window (no native title bar)"), "custom")
    page.bind(frame, "window_frame")
    frame.setEnabled(caps.frameless and caps.system == "macos")
    page.add_field(layout, tr("Window frame · restart required"), frame)

    if caps.unified_titlebar:
        unified = QCheckBox(tr("Use a unified macOS title bar"))
        page.bind(unified, "unified_titlebar")
        page.add_field(layout, tr("Unified title bar · restart required"), unified)

    if caps.backdrop:
        backdrop = QComboBox()
        backdrop.addItem(tr("No backdrop"), "none")
        backdrop.addItem(tr("Mica"), "mica")
        backdrop.addItem(tr("Acrylic"), "acrylic")
        page.bind(backdrop, "backdrop", enabled_if=lambda prefs: not prefs["reduce_transparency"])
        page.add_field(layout, tr("Windows 11 backdrop"), backdrop)
def _more_height(page: SettingsPage) -> int:
    rows = page._more_rows
    return rows * page.ui.s(THEME_CARD_H) + (rows - 1) * GRID_GAP + GRID_GAP


def _set_expanded(page: SettingsPage, expanded: bool, animate: bool = True) -> None:
    more = page._more
    if more is None:
        return
    if more.isHidden():
        current = 0
    elif more.maximumHeight() >= UNLIMITED:
        current = more.height()
    else:
        current = more.maximumHeight()
    page._more_anim.stop()

    if not animate or not page.isVisible() or page.ui.reduce_motion:
        more.setMaximumHeight(UNLIMITED if expanded else 0)
        more.setVisible(expanded)
        return

    if expanded:
        more.show()
    more.setMaximumHeight(current)
    page._more_anim.setStartValue(current)
    page._more_anim.setEndValue(_more_height(page) if expanded else 0)
    page._more_anim.start()


def _on_more_done(page: SettingsPage) -> None:
    if page._more is None or page._toggle is None:
        return
    if page._toggle.isChecked():
        page._more.setMaximumHeight(UNLIMITED)
    else:
        page._more.hide()
