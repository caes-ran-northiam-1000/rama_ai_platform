"""Font picker dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from ..core.fonts import FontChoice, make_font
from ..core.runtime import current_ui, px
from ..i18n import tr


class _FamilyDelegate(QStyledItemDelegate):
    """Paints each family name in its own typeface."""

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        family = index.data(Qt.ItemDataRole.UserRole)
        if family:
            font = QFont(option.font)
            font.setFamily(family)
            option.font = font


class FontPickerDialog(QDialog):
    """Search + family list + style list + live preview.

    `kind` is "interface" (every font) or "mono" (fixed-pitch fonts only).
    Sizes follow the interface zoom.
    """

    SAMPLE = "The quick brown fox jumps over\nthe lazy dog  0123456789  Aa Bb Cc"

    def __init__(self, kind: str, parent: QWidget | None, initial: FontChoice, title: str):
        super().__init__(parent)
        ui = current_ui()
        self._ui = ui
        self.setWindowTitle(title)
        self.resize(px(ui, 580), px(ui, 540))
        self._initial = initial
        self._result = initial

        families = [f for f in QFontDatabase.families() if not f.startswith(".")]
        if kind == "mono":
            families = [f for f in families if QFontDatabase.isFixedPitch(f)]

        root = QVBoxLayout(self)
        root.setSpacing(px(ui, 10))

        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search fonts"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        root.addWidget(self.search)

        columns = QHBoxLayout()
        columns.setSpacing(px(ui, 12))
        left, right = QVBoxLayout(), QVBoxLayout()
        left.addWidget(self._caption(tr("Family")))
        right.addWidget(self._caption(tr("Style")))

        self.family_list = QListWidget()
        self.family_list.setItemDelegate(_FamilyDelegate(self.family_list))
        self.family_list.setUniformItemSizes(True)
        default_item = QListWidgetItem(tr("System default"))
        default_item.setData(Qt.ItemDataRole.UserRole, "")
        self.family_list.addItem(default_item)
        for family in families:
            item = QListWidgetItem(family)
            item.setData(Qt.ItemDataRole.UserRole, family)
            self.family_list.addItem(item)
        self.family_list.currentItemChanged.connect(self._on_family)
        self.family_list.itemDoubleClicked.connect(lambda _item: self.accept())
        left.addWidget(self.family_list)

        self.style_list = QListWidget()
        self.style_list.setMaximumWidth(px(ui, 190))
        self.style_list.currentItemChanged.connect(self._update_preview)
        right.addWidget(self.style_list)

        columns.addLayout(left, 3)
        columns.addLayout(right, 2)
        root.addLayout(columns, 1)

        self.preview = QLabel(self.SAMPLE)
        self.preview.setObjectName("fontPreview")
        self.preview.setWordWrap(True)
        self.preview.setMinimumHeight(px(ui, 110))
        self.preview.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        root.addWidget(self.preview)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("Select"))
        buttons.button(QDialogButtonBox.StandardButton.Ok).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._select_initial()

    @staticmethod
    def _caption(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        return label

    def _select_initial(self) -> None:
        row = 0
        for i in range(self.family_list.count()):
            if self.family_list.item(i).data(Qt.ItemDataRole.UserRole) == self._initial.family:
                row = i
                break
        self.family_list.setCurrentRow(row)
        self.family_list.scrollToItem(
            self.family_list.item(row), QListWidget.ScrollHint.PositionAtCenter
        )

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        for i in range(1, self.family_list.count()):  # row 0 (default) always visible
            item = self.family_list.item(i)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    def _on_family(self, item: QListWidgetItem | None, _prev=None) -> None:
        self.style_list.clear()
        family = item.data(Qt.ItemDataRole.UserRole) if item else ""
        self.style_list.setEnabled(bool(family))
        if family:
            styles = QFontDatabase.styles(family)
            self.style_list.addItems(styles)
            wanted = self._initial.style if family == self._initial.family else ""
            pick = 0
            for candidate in (wanted, "Regular", "Normal", "Book", "Roman"):
                if candidate and candidate in styles:
                    pick = styles.index(candidate)
                    break
            if styles:
                self.style_list.setCurrentRow(pick)
        self._update_preview()

    def _update_preview(self, *_args) -> None:
        item = self.family_list.currentItem()
        family = item.data(Qt.ItemDataRole.UserRole) if item else ""
        style_item = self.style_list.currentItem()
        style = style_item.text() if style_item and family else ""
        self._result = FontChoice(family, style)
        zoom = self._ui.zoom if self._ui is not None else 1.0
        self.preview.setFont(make_font(self._result, 20 * zoom))

    @classmethod
    def choose(
        cls,
        kind: str = "interface",
        parent: QWidget | None = None,
        *,
        initial: FontChoice | None = None,
        title: str = "Font",
    ) -> FontChoice | None:
        dialog = cls(kind, parent, initial or FontChoice(), title)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog._result
        return None
