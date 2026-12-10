"""Colour filter panel."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..core.colors import blend
from ..core.filters import FILTERS, ColorFilterSettings, apply_color_filter
from ..i18n import tr

if TYPE_CHECKING:
    from ..core.filters import ColorFilter
    from ..core.prefs import Prefs
    from ..style.ui_style import UIStyle


class FilterChip(QPushButton):
    """A preset button: four sample colours run through the filter + its name."""

    SAMPLE = ("#e5484d", "#f5a524", "#30a46c", "#3e63dd")

    def __init__(self, preset: ColorFilter, ui: UIStyle):
        super().__init__()
        self.preset, self.ui = preset, ui
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(tr(f"{preset.label} filter"))
        self.setToolTip(tr(preset.label))
        sample = {str(i): color for i, color in enumerate(self.SAMPLE)}
        out = apply_color_filter(sample, ColorFilterSettings(preset=preset.key))
        self._dots = [QColor(out[str(i)]) for i in range(len(self.SAMPLE))]
        self.rescale()

    def rescale(self) -> None:
        self.setFixedSize(self.ui.s(92), self.ui.s(58))
        self.update()

    def paintEvent(self, _event) -> None:
        c, s = self.ui.colors, self.ui.s
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        checked, hot = self.isChecked(), self.underMouse()

        if checked:
            fill, border = blend(c["card"], c["accent"], 0.16), c["accent"]
        elif hot:
            fill, border = c["hover"], c["muted"]
        else:
            fill, border = c["input"], c["border"]
        painter.setPen(QPen(QColor(border), 2 if checked else 1))
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(rect, s(9), s(9))

        d, gap = s(12), s(5)
        x = rect.center().x() - (len(self._dots) * d + (len(self._dots) - 1) * gap) / 2
        y = rect.top() + s(11)
        painter.setPen(Qt.PenStyle.NoPen)
        for dot in self._dots:
            painter.setBrush(dot)
            painter.drawEllipse(QRectF(x, y, d, d))
            x += d + gap

        font = QFont(painter.font())
        font.setPointSizeF(QApplication.font().pointSizeF() * 0.88)
        font.setWeight(QFont.Weight.DemiBold if checked else QFont.Weight.Normal)
        painter.setFont(font)
        box = QRectF(rect.left() + s(4), rect.bottom() - s(23), rect.width() - s(8), s(18))
        label = QFontMetricsF(font).elidedText(self.preset.label, Qt.TextElideMode.ElideRight, box.width())
        painter.setPen(QColor(c["text"] if (checked or hot) else c["muted"]))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
        painter.end()


class FilterPreview(QWidget):
    """Two miniature app windows: the theme as it is, and with the pending filter."""

    def __init__(self, ui: UIStyle):
        super().__init__()
        self.ui = ui
        self.settings = ColorFilterSettings()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def set_settings(self, settings: ColorFilterSettings) -> None:
        self.settings = settings
        self.update()

    def paintEvent(self, _event) -> None:
        base = dict(self.ui.theme.colors)
        after = apply_color_filter(base, self.settings)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gap = self.ui.s(12)
        half = (self.width() - gap) / 2
        h = self.height()
        self._mini(painter, QRectF(0, 0, half, h), base, tr("Original"))
        self._mini(painter, QRectF(half + gap, 0, half, h), after, tr("Preview"))
        painter.end()

    def _mini(self, p: QPainter, rect: QRectF, c: Mapping[str, str], caption: str) -> None:
        s = self.ui.s
        rect = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        outline = QPainterPath()
        outline.addRoundedRect(rect, s(10), s(10))

        p.save()
        p.setClipPath(outline)
        p.fillRect(rect, QColor(c["sidebar"]))

        # title bar: dots + caption
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["border"]))
        for i in range(3):
            p.drawEllipse(QPointF(rect.left() + s(12) + i * s(10), rect.top() + s(11)), s(3), s(3))
        font = QFont(p.font())
        font.setPointSizeF(QApplication.font().pointSizeF() * 0.8)
        p.setFont(font)
        p.setPen(QColor(c["muted"]))
        p.drawText(
            QRectF(rect.left() + s(50), rect.top(), rect.width() - s(62), s(22)),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            caption,
        )

        # rail
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(3):
            p.setBrush(QColor(c["hover"] if i == 0 else c["border"]))
            p.drawRoundedRect(
                QRectF(rect.left() + s(7), rect.top() + s(28) + i * s(18), s(12), s(12)), s(3), s(3)
            )

        # panel with drawer + card
        rail = s(26)
        panel = QRectF(
            rect.left() + rail, rect.top() + s(22), rect.width() - rail - s(6), rect.height() - s(28)
        )
        p.setPen(QPen(QColor(c["border"]), 1))
        p.setBrush(QColor(c["window"]))
        p.drawRoundedRect(panel, s(7), s(7))
        drawer_w = panel.width() * 0.3
        p.drawLine(
            QPointF(panel.left() + drawer_w, panel.top() + 1),
            QPointF(panel.left() + drawer_w, panel.bottom() - 1),
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["muted"]))
        for i, frac in enumerate((0.7, 0.5, 0.6)):
            p.drawRoundedRect(
                QRectF(panel.left() + s(8), panel.top() + s(10) + i * s(12), (drawer_w - s(16)) * frac, s(5)),
                s(2), s(2),
            )
        card = QRectF(
            panel.left() + drawer_w + s(10), panel.top() + s(10),
            panel.width() - drawer_w - s(20), panel.height() - s(20),
        )
        p.setPen(QPen(QColor(c["border"]), 1))
        p.setBrush(QColor(c["card"]))
        p.drawRoundedRect(card, s(6), s(6))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["text"]))
        p.drawRoundedRect(QRectF(card.left() + s(8), card.top() + s(9), card.width() * 0.5, s(6)), s(3), s(3))
        p.setBrush(QColor(c["muted"]))
        p.drawRoundedRect(QRectF(card.left() + s(8), card.top() + s(21), card.width() * 0.75, s(4)), s(2), s(2))
        p.setBrush(QColor(c["accent"]))
        p.drawRoundedRect(QRectF(card.left() + s(8), card.bottom() - s(20), s(44), s(12)), s(6), s(6))
        p.restore()

        p.setPen(QPen(QColor(c["border"]), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(outline)


class ColorFilterPanel(QFrame):
    """Preset picker + adjusters + live before/after preview + Apply / Reset.

    Edits are staged: the preview updates instantly, but nothing in the app
    changes until you press Apply.
    """

    _SLIDERS = (
        ("amount", "Intensity", 0, 100, "{}%"),
        ("brightness", "Brightness", -50, 50, "{:+d}"),
        ("contrast", "Contrast", -50, 50, "{:+d}"),
        ("saturation", "Saturation", -100, 100, "{:+d}"),
    )

    def __init__(self, prefs: Prefs, ui: UIStyle):
        super().__init__()
        self.setObjectName("filterCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.prefs, self.ui = prefs, ui
        self._pending = ui.filter_settings

        root = QVBoxLayout(self)

        head = QHBoxLayout()
        title = QLabel(tr("Colour filter"))
        title.setObjectName("subHeading")
        self.status = QLabel()
        self.status.setObjectName("filterStatus")
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.status)
        root.addLayout(head)

        self.preview = FilterPreview(ui)
        root.addWidget(self.preview)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        group = QButtonGroup(self)
        group.setExclusive(True)
        self.chips: dict[str, FilterChip] = {}
        for index, preset in enumerate(FILTERS.values()):
            chip = FilterChip(preset, ui)
            chip.clicked.connect(lambda _=False, key=preset.key: self._set(preset=key))
            group.addButton(chip)
            self.chips[preset.key] = chip
            grid.addWidget(chip, index // 5, index % 5)
        grid.setColumnStretch(5, 1)
        root.addLayout(grid)

        self.sliders: dict[str, QSlider] = {}
        self._values: dict[str, QLabel] = {}
        self._names: list[QLabel] = []
        self._formats = {field_: fmt for field_, _l, _lo, _hi, fmt in self._SLIDERS}
        sliders = QVBoxLayout()
        sliders.setSpacing(6)
        for field_, label, lo, hi, _fmt in self._SLIDERS:
            row = QHBoxLayout()
            row.setSpacing(10)
            name = QLabel(tr(label))
            name.setObjectName("fieldLabel")
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(lo, hi)
            slider.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            slider.valueChanged.connect(lambda v, f=field_: self._set(**{f: v}))
            value = QLabel()
            value.setObjectName("filterValue")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(name)
            row.addWidget(slider, 1)
            row.addWidget(value)
            sliders.addLayout(row)
            self.sliders[field_], self._values[field_] = slider, value
            self._names.append(name)
        root.addLayout(sliders)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.reset_button = QPushButton(tr("Reset"))
        self.reset_button.setAutoDefault(False)
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.clicked.connect(self.reset)
        self.apply_button = QPushButton(tr("Apply filter"))
        self.apply_button.setDefault(True)
        self.apply_button.setAutoDefault(False)
        self.apply_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_button.clicked.connect(self.apply)
        buttons.addStretch(1)
        buttons.addWidget(self.reset_button)
        buttons.addWidget(self.apply_button)
        root.addLayout(buttons)

        prefs.changed.connect(self._on_pref)
        ui.watch(self, self.rescale)
        self._load()

    # -- staging ---------------------------------------------------------
    def _set(self, **changes: Any) -> None:
        self._pending = replace(self._pending, **changes)
        self._refresh()

    def _load(self) -> None:
        """Push the pending settings into the controls without re-triggering."""
        for field_, slider in self.sliders.items():
            slider.blockSignals(True)
            slider.setValue(getattr(self._pending, field_))
            slider.blockSignals(False)
        self._refresh()

    def _refresh(self) -> None:
        pending = self._pending
        chip = self.chips.get(pending.preset)
        if chip is not None:
            chip.setChecked(True)
        for field_, label in self._values.items():
            label.setText(self._formats[field_].format(getattr(pending, field_)))
        self.preview.set_settings(pending)
        self._update_state()

    def _update_state(self) -> None:
        applied = self.ui.filter_settings
        dirty = self._pending != applied
        self.apply_button.setEnabled(dirty)
        self.reset_button.setEnabled(dirty or not applied.identity)
        if dirty:
            self.status.setText(tr("Unapplied changes"))
        else:
            self.status.setText(tr("Off") if applied.identity else tr("Active"))

    # -- commit ----------------------------------------------------------
    def apply(self) -> None:
        p = self._pending
        self.prefs.set("filter_preset", p.preset)
        self.prefs.set("filter_amount", p.amount)
        self.prefs.set("filter_brightness", p.brightness)
        self.prefs.set("filter_contrast", p.contrast)
        self.prefs.set("filter_saturation", p.saturation)
        self._update_state()

    def reset(self) -> None:
        self._pending = ColorFilterSettings()
        self._load()
        self.apply()

    def _on_pref(self, key: str, _value: object) -> None:
        if key.startswith("filter_"):
            self._update_state()

    # -- scaling ---------------------------------------------------------
    def rescale(self) -> None:
        s = self.ui.s
        layout = self.layout()
        layout.setContentsMargins(s(16), s(14), s(16), s(16))
        layout.setSpacing(s(14))
        self.preview.setFixedHeight(s(140))
        for chip in self.chips.values():
            chip.rescale()
        for name in self._names:
            name.setFixedWidth(s(84))
        for value in self._values.values():
            value.setFixedWidth(s(48))
        self.preview.update()
