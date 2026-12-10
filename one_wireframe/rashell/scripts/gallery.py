"""Launch an interactive gallery of shell themes and design-system skins."""

from __future__ import annotations

import argparse

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from rashell import (
    AppShell,
    CardItemDelegate,
    CodeBlock,
    FluentButton,
    FluentCard,
    MaterialButton,
    MaterialCard,
    Motion,
    PillScrollBar,
    RoundedListView,
    SmoothHoverMixin,
    adopt_main_window,
    run,
    tip,
)
from rashell.core.themes import THEMES
from rashell.widgets.context_panel import install_text_context
from rashell.widgets.squircle_select import SquircleSelect


class MotionPreviewButton(SmoothHoverMixin, QToolButton):
    def __init__(self, ui, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = ui
        self.setText("Hover or press")
        self.setMinimumHeight(ui.s(42))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Animated motion preview")
        ui.watch(self, self.update)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        surface = QColor(self.ui.colors["card"])
        accent = QColor(self.ui.colors["accent"])
        amount = min(0.28, self._hv * 0.18 + self._pr * 0.1)
        fill = QColor(
            round(surface.red() * (1 - amount) + accent.red() * amount),
            round(surface.green() * (1 - amount) + accent.green() * amount),
            round(surface.blue() * (1 - amount) + accent.blue() * amount),
        )
        shape = QPainterPath()
        shape.addRoundedRect(rect, self.ui.s(12), self.ui.s(12))
        painter.fillPath(shape, fill)
        painter.setPen(
            QPen(
                QColor(self.ui.colors["accent"] if self.hasFocus() else self.ui.colors["border"]),
                2 if self.hasFocus() else 1,
            )
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shape)
        painter.setPen(QColor(self.ui.colors["text"]))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())
        painter.end()


class GalleryShell(AppShell):
    app_name = "Rashell Gallery"
    org = "Rashell"
    defaults = {**AppShell.defaults, "side_panel_visible": False}
    workspace_tabs = (
        ("main", "Gallery"),
        ("components", "Components"),
        ("settings", "Settings"),
    )
    show_page_title = False
    title_bar_visible = False
    drawer_toggle_in_drawer = True

    def on_ready(self) -> None:
        super().on_ready()
        self.add_page("components", self._build_components_page(), "Components")

    def build_main_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(QLabel("Themes and design-system skins"))

        theme = QComboBox()
        for item in THEMES.values():
            theme.addItem(item.name, item.key)
        theme.setCurrentIndex(max(0, theme.findData(self.prefs["theme"])))
        theme.currentIndexChanged.connect(
            lambda index: self.prefs.set("theme", theme.itemData(index))
        )
        layout.addWidget(QLabel("Theme"))
        layout.addWidget(theme)

        skin = QComboBox()
        skin.addItem("Rashell", "flat")
        skin.addItem("Material", "material")
        skin.addItem("Fluent", "fluent")
        skin.setCurrentIndex(max(0, skin.findData(self.prefs["skin"])))
        skin.currentIndexChanged.connect(lambda index: self.prefs.set("skin", skin.itemData(index)))
        layout.addWidget(QLabel("Design system"))
        layout.addWidget(skin)

        examples = QHBoxLayout()
        material = QGroupBox("Material")
        material_layout = QVBoxLayout(material)
        material_card = MaterialCard(self.ui)
        material_card.add_widget(QLabel("Material 3 card"))
        material_card.add_widget(QLabel("Theme-aware surface, border and spacing."))
        material_layout.addWidget(material_card)
        material_layout.addWidget(MaterialButton(self.ui, "Primary action"))
        material_layout.addWidget(MaterialButton(self.ui, "Secondary action"))

        fluent = QGroupBox("Fluent")
        fluent_layout = QVBoxLayout(fluent)
        fluent_card = FluentCard(self.ui)
        fluent_card.add_widget(QLabel("Fluent card"))
        fluent_card.add_widget(QLabel("Theme-aware depth and interaction."))
        fluent_layout.addWidget(fluent_card)
        fluent_layout.addWidget(FluentButton(self.ui, "Primary action"))
        fluent_layout.addWidget(FluentButton(self.ui, "Secondary action"))

        examples.addWidget(material)
        examples.addWidget(fluent)
        layout.addLayout(examples)
        layout.addStretch(1)
        return page

    def _build_components_page(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setAlignment(Qt.AlignmentFlag.AlignTop)
        root.addWidget(QLabel("Reusable controls and compatibility"))
        root.addWidget(
            QLabel(
                "Interactive samples from the list, selector, motion, tooltip, context-menu, "
                "and code-block modules."
            )
        )

        lists = QHBoxLayout()
        rounded_group = QGroupBox("Animated rounded list")
        rounded_layout = QVBoxLayout(rounded_group)
        rounded = RoundedListView()
        rounded.setObjectName("galleryRoundedList")
        rounded.setMaximumHeight(190)
        rounded.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._use_pill_scrollbars(rounded, horizontal=False)
        rounded.add_option("Inbox", "4 unread")
        rounded.add_option("Drafts", "2 saved")
        rounded.add_option("Archive", "Older items")
        rounded.setCurrentIndex(rounded.model().index(0, 0))
        rounded_layout.addWidget(rounded)

        cards_group = QGroupBox("Card rows")
        cards_layout = QVBoxLayout(cards_group)
        cards = QListWidget()
        cards.setObjectName("galleryCardList")
        cards.setFrameShape(QListWidget.Shape.NoFrame)
        cards.setMaximumHeight(190)
        cards.setItemDelegate(CardItemDelegate(cards))
        cards.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._use_pill_scrollbars(cards, horizontal=False)
        for title, subtitle in (
            ("Design notes", "Updated just now"),
            ("Theme samples", "Updated yesterday"),
            ("Release checklist", "3 items remaining"),
        ):
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole + 1, subtitle)
            cards.addItem(item)
        cards_layout.addWidget(cards)
        lists.addWidget(rounded_group)
        lists.addWidget(cards_group)
        root.addLayout(lists)

        selector_group = QGroupBox("Squircle selector")
        selector_layout = QVBoxLayout(selector_group)
        selector = SquircleSelect(["Daylight", "Midnight", "Nord"], current=0)
        selector_status = QLabel("Keyboard arrows and Enter work in the popup.")
        selector.currentIndexChanged.connect(
            lambda index: selector_status.setText(f"Selected option {index + 1}")
        )
        selector_layout.addWidget(selector)
        selector_layout.addWidget(selector_status)
        root.addWidget(selector_group)

        scrollbar_group = QGroupBox("Pill scrollbar")
        scrollbar_layout = QVBoxLayout(scrollbar_group)
        scrollbar_value = QLabel("Value: 0")
        scrollbar_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scrollbar = PillScrollBar(Qt.Orientation.Horizontal)
        scrollbar.setRange(0, 100)
        scrollbar.setPageStep(20)
        scrollbar.valueChanged.connect(lambda value: scrollbar_value.setText(f"Value: {value}"))
        self._style_scrollbar(scrollbar)
        scrollbar_layout.addWidget(scrollbar_value)
        scrollbar_layout.addWidget(scrollbar)
        root.addWidget(scrollbar_group)

        interaction_row = QHBoxLayout()
        motion_group = QGroupBox("Reduced-motion-aware animation")
        motion_layout = QVBoxLayout(motion_group)
        motion_button = MotionPreviewButton(self.ui)
        motion_layout.addWidget(motion_button)
        motion_layout.addWidget(QLabel(f"Hover {Motion.HOVER_MS} ms · press {Motion.PRESS_MS} ms"))
        interaction_row.addWidget(motion_group)

        tips_group = QGroupBox("Structured tooltip")
        tips_layout = QVBoxLayout(tips_group)
        tooltip_button = QPushButton("Hover for details")
        tip(
            tooltip_button,
            "Theme-aware tooltip",
            "Includes a title, description, and shortcut chip.",
            "Ctrl+K",
        )
        tips_layout.addWidget(tooltip_button)
        interaction_row.addWidget(tips_group)
        root.addLayout(interaction_row)

        context_group = QGroupBox("Context menus")
        context_layout = QVBoxLayout(context_group)
        custom_menu = QLineEdit("Select text, then right-click for the Rashell menu")
        custom_menu.setObjectName("galleryCustomContext")
        install_text_context(custom_menu)
        native_menu = QLineEdit("This field keeps the native Qt context menu")
        native_menu.setObjectName("galleryNativeContext")
        native_menu.setProperty("_preserve_native_context_menu", True)
        install_text_context(native_menu)
        context_layout.addWidget(custom_menu)
        context_layout.addWidget(native_menu)
        root.addWidget(context_group)

        code = CodeBlock(
            'def greet(name: str) -> str:\n    return f"Hello, {name}!"\n\nprint(greet("Rashell"))',
            language="python",
            max_height=180,
            title="greeting.py",
        )
        root.addWidget(code)

        compatibility = QGroupBox("Adopting an existing window")
        compatibility_layout = QVBoxLayout(compatibility)
        compatibility_layout.addWidget(
            QLabel("Bind a plain QMainWindow to this app's active preferences and theme.")
        )
        adopt_button = QPushButton("Open adopted window")
        self._adopted_windows: list[QMainWindow] = []

        def open_adopted_window() -> None:
            window = QMainWindow()
            window.setWindowTitle("Adopted Rashell window")
            window.resize(420, 220)
            adopt_main_window(window, prefs=self.prefs, ui=self.ui, primary=False)
            window.setCentralWidget(
                QLabel(f"Bound to the {self.ui.theme.name} theme and this app's preferences.")
            )
            self._adopted_windows.append(window)
            window.show()

        adopt_button.clicked.connect(open_adopted_window)
        compatibility_layout.addWidget(adopt_button)
        root.addWidget(compatibility)
        root.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(page)
        self._use_pill_scrollbars(scroll)
        shell_page = QWidget()
        shell_layout = QVBoxLayout(shell_page)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.addWidget(scroll)
        return shell_page

    def _style_scrollbar(self, scrollbar: PillScrollBar) -> None:
        def apply_theme() -> None:
            handle = QColor(self.ui.colors["accent"])
            scrollbar.setTrackColor(QColor(self.ui.colors["border"]))
            scrollbar.setHandleColor(handle)
            scrollbar.setHandleHoverColor(handle.darker(115))
            scrollbar.setThickness(self.ui.s(12))

        self.ui.watch(scrollbar, apply_theme)
        apply_theme()

    def _use_pill_scrollbars(self, area: QAbstractScrollArea, *, horizontal: bool = True) -> None:
        vertical = PillScrollBar(Qt.Orientation.Vertical, area)
        self._style_scrollbar(vertical)
        area.setVerticalScrollBar(vertical)
        if horizontal:
            horizontal_bar = PillScrollBar(Qt.Orientation.Horizontal, area)
            self._style_scrollbar(horizontal_bar)
            area.setHorizontalScrollBar(horizontal_bar)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frame", choices=("native", "custom"), default="native")
    parser.add_argument("--theme", default="daylight")
    args = parser.parse_args()
    return run(
        GalleryShell,
        defaults={"window_frame": args.frame, "theme": args.theme},
    )


if __name__ == "__main__":
    raise SystemExit(main())
