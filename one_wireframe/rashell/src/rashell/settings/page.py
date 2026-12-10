"""SettingsPage: scrollable sections, jump bar, bind()."""

from __future__ import annotations

import warnings
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QColorDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QKeySequenceEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QToolButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core.constants import (
    DRAWER_MAX,
    DRAWER_MIN,
    FIELD_WIDTH,
    SETTINGS_COLUMN_WIDTH,
    ZOOM_MAX,
    ZOOM_MIN,
)
from ..core.fonts import make_font
from ..core.widget_properties import get_widget_property
from ..i18n import tr
from ..widgets.font_picker import FontPickerDialog
from ..widgets.select import DropDown
from ..widgets.stepper import Stepper
from .appearance import build_appearance
from .fields import (Button, Choice, Color, Field, Info, Keybinding, List, Number, Password, PathField, Slider, Text, Toggle)

if TYPE_CHECKING:
    from ..core.prefs import Prefs
    from ..style.ui_style import UIStyle
    from .appearance import DisclosureButton, ThemeCard
    from .color_filter import ColorFilterPanel


SectionBuilder = Callable[[QVBoxLayout], None]


def _safe_pref_disconnect(prefs: "Prefs", callback: Callable[..., None]) -> None:
    """Disconnect a prefs.changed slot; both sides may be mid-destruction."""
    try:
        prefs.changed.disconnect(callback)
    except (RuntimeError, TypeError):
        pass


class SettingsPage(QWidget):
    """Scrollable settings with a section registry and a generated jump bar.

    Apps extend it with `add_section(title, subtitle, builder=None, fields=[...])`
    and wire widgets to preferences with `bind(widget, key)`.
    """

    backRequested = Signal()

    def __init__(self, prefs: Prefs, ui: UIStyle):
        super().__init__()
        self.setObjectName("settingsPage")
        self.prefs, self.ui = prefs, ui
        self._sections: dict[str, QWidget] = {}
        self._fields: list[QWidget] = []
        self._gaps: list[tuple[QWidget, int]] = []   # zoom-scaled spacers
        self._field_containers: dict[int, QWidget] = {}
        self._field_condition_refresh: dict[int, Callable[[], None]] = {}
        self._meta: dict[str, dict[str, Any]] = {}
        self._seq = 0
        self._first_id = ""
        self.cards: dict[str, ThemeCard] = {}
        self._more: QWidget | None = None
        self._more_rows = 0
        self._toggle: DisclosureButton | None = None
        self.filter_panel: ColorFilterPanel | None = None

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        # safety net: if the window is ever narrower than the column,
        # the content scrolls instead of being silently clipped.
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.viewport().setAutoFillBackground(False)

        content = QWidget()
        content.setObjectName("settingsContent")
        outer = QHBoxLayout(content)
        outer.setContentsMargins(0, 0, 0, 0)
        self.column = QWidget()
        self.column.setObjectName("settingsColumn")
        column_layout = QVBoxLayout(self.column)
        self._column_layout = column_layout
        column_layout.setSpacing(0)
        outer.addStretch(1)
        outer.addWidget(self.column, 1)
        outer.addStretch(1)

        self._jump = QHBoxLayout()
        self._jump.setContentsMargins(0, 0, 0, 0)
        self._jump.setSpacing(2)
        self._jump.addStretch(1)
        self.jump_bar = QWidget()
        self.jump_bar.setLayout(self._jump)
        self.back_button = QPushButton(f"← {tr('Back to Home')}", self.column)
        self.back_button.setObjectName("settingsBackHome")
        self.back_button.setAccessibleName(tr("Back to Home"))
        self.back_button.clicked.connect(lambda: self.backRequested.emit())
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)
        header.addStretch(1)
        column_layout.addLayout(header)
        self._gap(column_layout, 8)
        self.search = QLineEdit(self.column)
        self.search.setObjectName("settingsSearch")
        self.search.setPlaceholderText(tr("Search settings…"))
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName(tr("Search settings"))
        self.search.textChanged.connect(self._filter_sections)
        column_layout.addWidget(self.search)
        column_layout.addWidget(self.jump_bar)
        self._gap(column_layout, 26)
        self._sections_layout = QVBoxLayout()
        self._sections_layout.setContentsMargins(0, 0, 0, 0)
        self._sections_layout.setSpacing(0)
        column_layout.addLayout(self._sections_layout)
        column_layout.addStretch(1)

        self.scroll.setWidget(content)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.scroll)

        self.add_section(
            "Appearance",
            "Pick a theme, tune transparency and apply a colour filter.",
            self._build_appearance,
        )
        self.add_section(
            "Interface",
            "Font, scale and drawer behaviour. The drawer remembers its last width and state.",
            self._build_interface,
        )

        prefs.changed.connect(self._on_pref)
        ui.watch(self, self._refresh_scaled)
        self._sync_theme()  # highlight the current theme at launch

    # -- public extension API ------------------------------------------------
    def add_section(
        self,
        title: str,
        subtitle: str = "",
        builder: SectionBuilder | None = None,
        *,
        id: str | None = None,
        fields: list[Field] | None = None,
        after: str | None = None,
        order: float | None = None,
    ) -> QWidget:
        """Add a section. `fields` registers + binds simple settings declaratively;
        `builder(layout)` is the imperative escape hatch (both may be used).

        `id` identifies the section (defaults to the title, made unique);
        `after=<id>` or `order=<number>` controls placement (default: registration order).
        """
        if id is None:
            id, n = title, 2
            while id in self._sections:
                id, n = f"{title}-{n}", n + 1
        elif id in self._sections:
            raise ValueError(f"Settings section id {id!r} already exists")

        holder = QWidget()
        holder.setObjectName("settingsSection")
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        top_gap = self._gap(outer, 30)
        divider = QFrame()
        divider.setObjectName("settingsDivider")
        divider.setFixedHeight(1)
        outer.addWidget(divider)
        self._gap(outer, 22)
        heading = QLabel(tr(title))
        heading.setObjectName("settingsHeading")
        sub = QLabel(tr(subtitle))
        sub.setObjectName("sectionSub")
        sub.setWordWrap(True)
        sub.setVisible(bool(subtitle))
        outer.addWidget(heading)
        self._gap(outer, 6)
        outer.addWidget(sub)
        self._gap(outer, 14)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)
        outer.addLayout(body)

        button = QPushButton(tr(title))
        button.setObjectName("settingsJump")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False, i=id: self._jump_to(i))

        self._seq += 1
        if order is None:
            if after is not None and after in self._meta:
                order = self._meta[after]["order"] + 0.5
            else:
                order = self._seq * 10.0
        self._sections[id] = holder
        self._meta[id] = {"order": order, "seq": self._seq, "gap": top_gap, "button": button, "title": title, "subtitle": subtitle}
        self._sections_layout.addWidget(holder)

        if builder is not None:
            builder(body)
        if fields:
            self._build_fields(body, fields)
        self._reorder()
        return holder

    def _reorder(self) -> None:
        ids = sorted(self._meta, key=lambda i: (self._meta[i]["order"], self._meta[i]["seq"]))
        for i in ids:
            self._sections_layout.removeWidget(self._sections[i])
            self._jump.removeWidget(self._meta[i]["button"])
        for pos, i in enumerate(ids):
            self._sections_layout.addWidget(self._sections[i])
            self._jump.insertWidget(self._jump.count() - 1, self._meta[i]["button"])
            self._meta[i]["gap"].setVisible(pos > 0)
        self._first_id = ids[0] if ids else ""
        self.jump_bar.setVisible(len(ids) > 1 and not self.search.text().strip())
        self._filter_sections(self.search.text())

    def _gap(self, layout: QVBoxLayout, px: int) -> QWidget:
        """A transparent spacer that follows the interface zoom."""
        spacer = QWidget()
        spacer.setFixedHeight(self.ui.s(px))
        spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(spacer)
        self._gaps.append((spacer, px))
        return spacer

    def _build_fields(self, layout: QVBoxLayout, fields: list[Field]) -> None:
        for field in fields:
            if isinstance(field, Toggle):
                self._build_toggle_field(layout, field)
            elif isinstance(field, Number):
                self._build_number_field(layout, field)
            elif isinstance(field, Choice):
                self._build_choice_field(layout, field)
            elif isinstance(field, Text):
                self._build_text_field(layout, field)
            elif isinstance(field, PathField):
                self._build_path_field(layout, field)
            elif isinstance(field, Color):
                self._build_color_field(layout, field)
            elif isinstance(field, Keybinding):
                self._build_keybinding_field(layout, field)
            elif isinstance(field, List):
                self._build_list_field(layout, field)
            elif isinstance(field, Password):
                self._build_password_field(layout, field)
            elif isinstance(field, Info):
                self._build_info_field(layout, field)
            elif isinstance(field, Button):
                self._build_button_field(layout, field)
            elif isinstance(field, Slider):
                self._build_slider_field(layout, field)
            else:
                raise TypeError(f"Unknown settings field spec: {type(field).__name__}")

    def _add_field_hint(self, layout: QVBoxLayout, text: str, container: QWidget | None = None) -> None:
        if text:
            label = QLabel(tr(text), container)
            label.setObjectName("fieldHint" if container is not None else "sectionSub")
            label.setWordWrap(True)
            if container is None:
                layout.addWidget(label)
            else:
                container_layout = container.layout()
                if container_layout is not None:
                    container_layout.addWidget(label)
        if container is not None:
            spacer = QWidget(container)
            spacer.setFixedHeight(self.ui.s(8))
            container_layout = container.layout()
            if container_layout is not None:
                container_layout.addWidget(spacer)
            self._gaps.append((spacer, 8))
        else:
            self._gap(layout, 8)

    def _build_toggle_field(self, layout: QVBoxLayout, f: Toggle) -> None:
        self.prefs.register(f.key, bool(f.default), validator=f.validator, restart_required=f.restart_required, label=f.label)
        box = QCheckBox(tr(f.label))
        self.bind(box, f.key, on_change=f.on_change, visible_if=f.visible_if, enabled_if=f.enabled_if)
        container = QWidget(self)
        toggle_layout = QVBoxLayout(container)
        toggle_layout.setContentsMargins(0, 0, 0, 0)
        row_widget = QWidget(container)
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(box)
        row.addStretch(1)
        reset = QToolButton(row_widget)
        reset.setText("↺")
        reset.setToolTip(tr(f"Reset {f.label} to its default"))
        reset.setAccessibleName(tr(f"Reset {f.label}"))
        reset.setAutoRaise(True)
        reset.clicked.connect(lambda _checked=False, pref_key=f.key: self.prefs.reset(pref_key))
        row.addWidget(reset)
        toggle_layout.addWidget(row_widget)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint, "Restart required" if f.restart_required else "") if x), container)
        layout.addWidget(container)
        def update_toggle_reset(*_args, target=reset, pref_key=f.key):
            try:
                target.setEnabled(not self.prefs.is_default(pref_key))
            except (KeyError, RuntimeError):
                target.setEnabled(False)
        self.prefs.changed.connect(update_toggle_reset)
        container.destroyed.connect(lambda *_args, callback=update_toggle_reset: _safe_pref_disconnect(self.prefs, callback))
        self._attach_field_conditions(container, f)
        update_toggle_reset()

    def _build_number_field(self, layout: QVBoxLayout, f: Number) -> None:
        whole = all(float(v).is_integer() for v in (f.default, f.lo, f.hi, f.step))
        if whole:
            self.prefs.register(f.key, int(f.default), lo=f.lo, hi=f.hi, validator=f.validator, restart_required=f.restart_required, label=f.label)
            spin: QAbstractSpinBox = QSpinBox()
            spin.setRange(int(f.lo), int(f.hi))
            spin.setSingleStep(int(f.step))
        else:
            self.prefs.register(f.key, float(f.default), lo=f.lo, hi=f.hi, validator=f.validator, restart_required=f.restart_required, label=f.label)
            spin = QDoubleSpinBox()
            spin.setDecimals(2)
            spin.setRange(f.lo, f.hi)
            spin.setSingleStep(f.step)
        if f.suffix:
            spin.setSuffix(f.suffix)
        spin.setKeyboardTracking(False)
        stepper = Stepper(spin, ui=self.ui)      # now actually used
        self.bind(stepper, f.key, on_change=f.on_change, visible_if=f.visible_if, enabled_if=f.enabled_if)
        container = self.add_field(layout, f.label, stepper)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint, "Restart required" if f.restart_required else "") if x), container)

    def _build_choice_field(self, layout: QVBoxLayout, f: Choice) -> None:
        pairs = [tuple(o) if isinstance(o, (tuple, list)) else (o, o) for o in f.options]
        values = [value for _label, value in pairs]
        if not values:
            raise ValueError(f"Choice field {f.key!r} requires at least one option")
        default = f.default if f.default in values else values[0]
        self.prefs.register(f.key, default, choices=values, validator=f.validator, restart_required=f.restart_required, label=f.label)
        combo = QComboBox()
        for label, value in pairs:
            combo.addItem(tr(str(label)), value)
        drop = DropDown(combo, ui=self.ui)       # now actually used
        self.bind(drop, f.key, on_change=f.on_change, visible_if=f.visible_if, enabled_if=f.enabled_if)
        container = self.add_field(layout, f.label, drop)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint, "Restart required" if f.restart_required else "") if x), container)

    def _build_text_field(self, layout: QVBoxLayout, f: Text) -> None:
        self.prefs.register(f.key, str(f.default), validator=f.validator, restart_required=f.restart_required, label=f.label)
        edit = QLineEdit()
        edit.setPlaceholderText(tr(f.placeholder))
        self.bind(edit, f.key, on_change=f.on_change, visible_if=f.visible_if, enabled_if=f.enabled_if)
        container = self.add_field(layout, f.label, edit)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint, "Restart required" if f.restart_required else "") if x), container)

    def _build_path_field(self, layout: QVBoxLayout, f: PathField) -> None:
        self.prefs.register(f.key, str(f.default), validator=f.validator, restart_required=f.restart_required, label=f.label)
        edit = QLineEdit()
        edit.setPlaceholderText(tr(f.hint))
        row_widget = QWidget()
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(edit, 1)
        browse = QPushButton(tr("Browse…"))
        def choose_path(_checked=False, target=edit, spec=f):
            if spec.directory:
                selected = QFileDialog.getExistingDirectory(
                    self, tr(spec.label), target.text()
                )
            else:
                selected, _selected_filter = QFileDialog.getOpenFileName(
                    self, tr(spec.label), target.text(), tr(spec.filters)
                )
            if selected:
                target.setText(selected)
                self.prefs.set(spec.key, selected)
        browse.clicked.connect(choose_path)
        row.addWidget(browse)
        self.bind(edit, f.key, on_change=f.on_change, visible_if=f.visible_if, enabled_if=f.enabled_if)
        row_widget.setProperty("rashellPrefKey", f.key)
        container = self.add_field(layout, f.label, row_widget)
        self._attach_field_conditions(container, f)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint, "Restart required" if f.restart_required else "") if x), container)

    def _build_color_field(self, layout: QVBoxLayout, f: Color) -> None:
        from ..core.colors import is_valid_color
        self.prefs.register(f.key, str(f.default), validator=f.validator or is_valid_color,
                            restart_required=f.restart_required, label=f.label)
        button = QPushButton(str(self.prefs[f.key]))
        def choose_color(_checked=False, target=button, spec=f):
            selected = QColorDialog.getColor(
                QColor(self.prefs[spec.key]), self, tr(spec.label)
            )
            if selected.isValid():
                value = selected.name(QColor.NameFormat.HexRgb)
                self.prefs.set(spec.key, value)
                target.setText(value)
        button.clicked.connect(choose_color)
        button.setProperty("rashellPrefKey", f.key)
        container = self.add_field(layout, f.label, button)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint, "Restart required" if f.restart_required else "") if x), container)
        def color_changed(value, target=button, spec=f):
            target.setText(str(value))
            self._notify_field_change(spec, value)
        self.prefs.subscribe(f.key, color_changed, button)
        self._attach_field_conditions(container, f)

    def _build_keybinding_field(self, layout: QVBoxLayout, f: Keybinding) -> None:
        def valid_keybinding(value):
            return True if not value or not QKeySequence(value).isEmpty() else "Enter a valid keyboard shortcut"
        self.prefs.register(f.key, str(f.default), validator=f.validator or valid_keybinding,
                            restart_required=f.restart_required, label=f.label)
        editor = QKeySequenceEdit(QKeySequence(self.prefs[f.key]))
        def sequence_changed(sequence, key=f.key, spec=f):
            value = sequence.toString()
            self.prefs.set(key, value)
            self._notify_field_change(spec, value)
        editor.keySequenceChanged.connect(sequence_changed)
        self.prefs.subscribe(f.key, lambda value, target=editor: target.setKeySequence(QKeySequence(value)), editor)
        editor.setProperty("rashellPrefKey", f.key)
        container = self.add_field(layout, f.label, editor)
        self._attach_field_conditions(container, f)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint, "Restart required" if f.restart_required else "") if x), container)

    def _build_list_field(self, layout: QVBoxLayout, f: List) -> None:
        default = list(f.default or [])
        self.prefs.register(f.key, default, validator=f.validator, restart_required=f.restart_required, label=f.label)
        edit = QLineEdit(", ".join(map(str, self.prefs[f.key])))
        self.bind(edit, f.key, to_pref=lambda value: [x.strip() for x in value.split(",") if x.strip()],
                  from_pref=lambda value: ", ".join(map(str, value)), on_change=f.on_change,
                  visible_if=f.visible_if, enabled_if=f.enabled_if)
        container = self.add_field(layout, f.label, edit)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint, "Restart required" if f.restart_required else "") if x), container)

    def _build_password_field(self, layout: QVBoxLayout, f: Password) -> None:
        self.prefs.register(f.key, str(f.default), validator=f.validator, secret=True,
                            restart_required=f.restart_required, label=f.label)
        edit = QLineEdit()
        edit.setEchoMode(QLineEdit.EchoMode.Password)
        edit.setPlaceholderText(
            tr(f.hint or "Stored in the operating-system keyring")
        )
        self.bind(edit, f.key, on_change=f.on_change, visible_if=f.visible_if, enabled_if=f.enabled_if)
        container = self.add_field(layout, f.label, edit)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint or "Secret values are excluded from exported profiles.",
                                       "Restart required" if f.restart_required else "") if x), container)

    def _build_info_field(self, layout: QVBoxLayout, f: Info) -> None:
        container = QWidget(self)
        info_layout = QVBoxLayout(container)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info = QLabel(tr(f.hint or f.label), container)
        info.setWordWrap(True)
        info.setObjectName("fieldHint")
        info_layout.addWidget(info)
        layout.addWidget(container)
        self._attach_field_conditions(container, f)

    def _build_button_field(self, layout: QVBoxLayout, f: Button) -> None:
        container = QWidget(self)
        button_layout = QVBoxLayout(container)
        button_layout.setContentsMargins(0, 0, 0, 0)
        button = QPushButton(tr(f.label), container)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if f.on_change is not None:
            button.clicked.connect(lambda _checked=False, callback=f.on_change: callback())
        button_layout.addWidget(button)
        if f.hint:
            description = QLabel(tr(f.hint), container)
            description.setWordWrap(True)
            description.setObjectName("fieldHint")
            button_layout.addWidget(description)
        layout.addWidget(container)
        self._attach_field_conditions(container, f)

    def _build_slider_field(self, layout: QVBoxLayout, f: Slider) -> None:
        self.prefs.register(f.key, int(f.default), lo=f.lo, hi=f.hi, validator=f.validator, restart_required=f.restart_required, label=f.label)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(f.lo, f.hi)
        self.bind(slider, f.key, on_change=f.on_change, visible_if=f.visible_if, enabled_if=f.enabled_if)
        container = self.add_field(layout, f.label, slider)
        self._add_field_hint(layout, " · ".join(x for x in (f.hint, "Restart required" if f.restart_required else "") if x), container)


    def add_field(self, layout: QVBoxLayout, label: str, widget: QWidget) -> QWidget:
        """Add a labelled control in a container that supports conditional visibility."""
        container = QWidget(self)
        container.setObjectName("settingsField")
        field_layout = QVBoxLayout(container)
        field_layout.setContentsMargins(0, 0, 0, 0)
        field_layout.setSpacing(self.ui.s(5))
        label = tr(label)
        field_layout.addWidget(self._field_label(label))
        widget.setFixedWidth(self.ui.s(FIELD_WIDTH))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(widget)
        row.addStretch(1)
        field_layout.addLayout(row)
        layout.addWidget(container)
        self._field_containers[id(widget)] = container
        key = get_widget_property(widget, "rashellPrefKey")
        if isinstance(key, str) and key in self.prefs:
            reset = QToolButton(container)
            reset.setText("↺")
            reset.setToolTip(tr(f"Reset {label} to its default"))
            reset.setAccessibleName(tr(f"Reset {label}"))
            reset.setAutoRaise(True)
            row.addWidget(reset)
            reset.clicked.connect(lambda _checked=False, pref_key=key: self.prefs.reset(pref_key))
            def update_reset(*_args, target=reset, pref_key=key):
                try:
                    target.setEnabled(not self.prefs.is_default(pref_key))
                except (KeyError, RuntimeError):
                    target.setEnabled(False)
            self.prefs.changed.connect(update_reset)
            container.destroyed.connect(lambda *_args, callback=update_reset: _safe_pref_disconnect(self.prefs, callback))
            update_reset()
        self._fields.append(widget)
        refresh = self._field_condition_refresh.get(id(widget))
        if refresh is not None:
            refresh()
        return container

    def bind(
        self,
        widget: QWidget,
        key: str,
        *,
        to_pref: Callable[[Any], Any] = lambda v: v,
        from_pref: Callable[[Any], Any] = lambda v: v,
        on_change: Callable[..., None] | None = None,
        visible_if: Callable[[Any], bool] | None = None,
        enabled_if: Callable[[Any], bool] | None = None,
    ) -> None:
        """Two-way bind a widget to a preference (no feedback loops).

        Supports QCheckBox, QSpinBox/QDoubleSpinBox, QSlider, QLineEdit and
        QComboBox (by item data when items carry data, otherwise by text), and
        the Stepper / DropDown wrappers around them.
        """
        host = widget
        host.setProperty("rashellPrefKey", key)
        if isinstance(host, (Stepper, DropDown)):
            widget = host.field                      # bind to the real control
        refresh = host.refresh if isinstance(host, DropDown) else (lambda: None)

        if isinstance(widget, QCheckBox):
            signal, get, put = widget.toggled, widget.isChecked, widget.setChecked
        elif isinstance(widget, (QSpinBox, QDoubleSpinBox, QSlider)):
            signal, get, put = widget.valueChanged, widget.value, widget.setValue
        elif isinstance(widget, QLineEdit):
            signal, get, put = widget.editingFinished, widget.text, widget.setText
        elif isinstance(widget, QComboBox):
            if widget.count() and widget.itemData(0) is not None:

                def put_data(value: Any) -> None:
                    index = widget.findData(value)
                    if index >= 0:
                        widget.setCurrentIndex(index)

                signal, get, put = widget.currentIndexChanged, widget.currentData, put_data
            else:
                signal, get, put = (
                    widget.currentTextChanged, widget.currentText, widget.setCurrentText,
                )
        else:
            raise TypeError(f"Cannot bind {type(widget).__name__}")

        def push(*_args) -> None:
            self.prefs.set(key, to_pref(get()))

        def pull(changed_key: str, value: Any) -> None:
            if changed_key != key:
                return
            try:
                previous = widget.blockSignals(True)
            except RuntimeError:  # widget was deleted
                self.prefs.changed.disconnect(pull)
                return
            try:                                     # always restore signals
                put(from_pref(value))
            finally:
                widget.blockSignals(previous)
            refresh()
            if on_change is not None:
                try:
                    import inspect
                    count = len(inspect.signature(on_change).parameters)
                except (TypeError, ValueError):
                    count = 1
                if count >= 2:
                    on_change(key, value)
                elif count == 1:
                    on_change(value)
                else:
                    on_change()

        def update_conditions(*_args) -> None:
            try:
                target = self._field_containers.get(id(host), host)
                if visible_if is not None:
                    target.setVisible(bool(visible_if(self.prefs)))
                if enabled_if is not None:
                    target.setEnabled(bool(enabled_if(self.prefs)))
            except RuntimeError:
                pass

        previous = widget.blockSignals(True)
        try:
            put(from_pref(self.prefs[key]))
        finally:
            widget.blockSignals(previous)
        refresh()
        signal.connect(push)
        self.prefs.changed.connect(pull)
        if visible_if is not None or enabled_if is not None:
            self._field_condition_refresh[id(host)] = update_conditions
            self.prefs.changed.connect(update_conditions)
            update_conditions()

        def cleanup(*_args) -> None:
            try:
                self.prefs.changed.disconnect(pull)
            except (RuntimeError, TypeError):
                pass
            if visible_if is not None or enabled_if is not None:
                try:
                    self.prefs.changed.disconnect(update_conditions)
                except (RuntimeError, TypeError):
                    pass
            try:
                with warnings.catch_warnings():
                    # PySide6 warns (not raises) when the sender is already gone.
                    warnings.simplefilter("ignore", RuntimeWarning)
                    signal.disconnect(push)
            except (RuntimeError, TypeError):
                pass
            self._field_condition_refresh.pop(id(host), None)
            self._field_containers.pop(id(host), None)
        host.destroyed.connect(cleanup)

    def _filter_sections(self, query: str) -> None:
        needle = query.casefold().strip()
        visible_count = 0
        for section_id, holder in self._sections.items():
            meta = self._meta[section_id]
            if not needle:
                visible = True
            else:
                text_parts = [meta["title"], meta["subtitle"]]
                text_parts.extend(label.text() for label in holder.findChildren(QLabel))
                visible = needle in " ".join(text_parts).casefold()
            holder.setVisible(visible)
            meta["button"].setVisible(visible and not needle)
            if visible:
                visible_count += 1
        self.jump_bar.setVisible(len(self._sections) > 1 and not needle)
        if needle and visible_count == 0:
            # The empty result is communicated in the search placeholder, without
            # inserting a synthetic section that could pollute the section registry.
            self.search.setToolTip(tr("No settings sections match this search"))
        else:
            self.search.setToolTip(
                tr(f"{visible_count} settings section(s) match")
                if needle else tr("Search settings")
            )

    def _notify_field_change(self, field: Field, value: Any) -> None:
        callback = field.on_change
        if callback is None:
            return
        try:
            import inspect
            count = len(inspect.signature(callback).parameters)
        except (TypeError, ValueError):
            count = 1
        if count >= 2:
            callback(field.key, value)
        elif count == 1:
            callback(value)
        else:
            callback()

    def _attach_field_conditions(self, container: QWidget, field: Field) -> None:
        def refresh(*_args) -> None:
            try:
                if field.visible_if is not None:
                    container.setVisible(bool(field.visible_if(self.prefs)))
                if field.enabled_if is not None:
                    container.setEnabled(bool(field.enabled_if(self.prefs)))
            except RuntimeError:
                pass
        if field.visible_if is not None or field.enabled_if is not None:
            self.prefs.changed.connect(refresh)
            container.destroyed.connect(lambda *_args: _safe_pref_disconnect(self.prefs, refresh))
            refresh()

    def reset_all_preferences(self) -> int:
        """Restore every registered preference to its declared default."""
        return self.prefs.reset_all()

    # -- internals -----------------------------------------------------------
    @staticmethod
    def _field_label(text: str) -> QLabel:
        label = QLabel(tr(text))
        label.setObjectName("fieldLabel")
        return label

    @staticmethod
    def _sub_heading(text: str) -> QLabel:
        label = QLabel(tr(text))
        label.setObjectName("subHeading")
        return label

    def _jump_to(self, section_id: str) -> None:
        section = self._sections.get(section_id)
        if section is None:
            return
        if section_id == self._first_id:
            self.scroll.verticalScrollBar().setValue(0)
            return
        offset = section.mapTo(self.scroll.widget(), QPoint(0, 0)).y() - self.ui.s(16)
        self.scroll.verticalScrollBar().setValue(max(0, offset))

    # -- appearance (implemented in settings/appearance.py) ----------------------
    def _build_appearance(self, layout: QVBoxLayout) -> None:
        build_appearance(self, layout)

    # -- interface -------------------------------------------------------------
    def _build_interface(self, layout: QVBoxLayout) -> None:
        self.font_button = QPushButton()
        self.font_button.setObjectName("fontPicker")
        self.font_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.font_button.clicked.connect(self._pick_font)
        self.add_field(layout, tr("Interface font"), self.font_button)

        scale = QDoubleSpinBox()
        scale.setRange(ZOOM_MIN * 100, ZOOM_MAX * 100)
        scale.setSingleStep(5)
        scale.setDecimals(0)
        scale.setSuffix("%")
        scale.setKeyboardTracking(False)  # apply on Enter / blur, not per keystroke
        scale_stepper = Stepper(scale, ui=self.ui)
        self.bind(scale_stepper, "ui_zoom",
                  to_pref=lambda v: round(v / 100, 3), from_pref=lambda v: v * 100)
        self.add_field(layout, tr("Interface scale"), scale_stepper)

        width = QSpinBox()
        width.setRange(DRAWER_MIN, DRAWER_MAX)
        width.setSuffix(" px")
        width.setKeyboardTracking(False)
        width_stepper = Stepper(width, ui=self.ui)
        self.bind(width_stepper, "drawer_width")
        self.add_field(layout, tr("Drawer width"), width_stepper)

        expanded = QCheckBox(tr("Drawer expanded"))
        self.bind(expanded, "drawer_expanded")
        layout.addWidget(expanded)

        self.prefs.register("side_panel_visible", True)
        side_panel = QCheckBox(tr("Right panel visible"))
        self.bind(side_panel, "side_panel_visible")
        layout.addWidget(side_panel)

    def _pick_font(self) -> None:
        choice = FontPickerDialog.choose(
            "interface", self, initial=self.ui.font_choice, title="Interface Font"
        )
        if choice is None:
            return
        self.prefs.set("ui_font_family", choice.family)
        self.prefs.set("ui_font_style", choice.style)

    def _refresh_font_button(self) -> None:
        choice = self.ui.font_choice
        button = self.font_button
        button.setFont(make_font(choice, QApplication.font().pointSizeF() * 1.05))
        room = button.width() - self.ui.s(28)
        button.setText(button.fontMetrics().elidedText(choice.label, Qt.TextElideMode.ElideRight, room))
        button.setToolTip(tr(f"Interface font: {choice.label}"))

    def _sync_theme(self) -> None:
        selected = self.ui.theme_key
        for key, card in self.cards.items():
            card.setChecked(key == selected)

    def _refresh_scaled(self) -> None:
        self._sync_theme()
        s = self.ui.s
        self._column_layout.setContentsMargins(s(44), s(18), s(44), s(64))
        for spacer, px in self._gaps:
            spacer.setFixedHeight(s(px))
        self.column.setMaximumWidth(s(SETTINGS_COLUMN_WIDTH))
        for widget in self._fields:
            widget.setFixedWidth(self.ui.s(FIELD_WIDTH))
        for card in self.cards.values():
            card.rescale()
        self._refresh_font_button()

    def _on_pref(self, key: str, _value: object) -> None:
        if key in ("theme", "theme_light", "theme_dark", "follow_system_theme"):
            self._sync_theme()
        elif key in ("ui_font_family", "ui_font_style"):
            self._refresh_font_button()
