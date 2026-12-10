"""A compact theme editor with validation and live palette preview."""
from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..core.themes import Theme, THEMES, register_theme
from ..i18n import tr


class ThemeEditorDialog(QDialog):
    COLOR_ROLES = ("window", "sidebar", "card", "border", "text", "muted", "accent", "accent_text")

    def __init__(self, theme: Theme | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Theme Editor"))
        self.setMinimumWidth(460)
        source = theme or THEMES.get("midnight") or next(iter(THEMES.values()))
        self._source = source
        self.key = QLineEdit(source.key[:56] + "-custom", self)
        self.name = QLineEdit(source.name + " Custom", self)
        self.mode = QComboBox(self)
        self.mode.addItems(("dark", "light"))
        self.mode.setCurrentText(source.mode)
        self._colors = dict(source.colors)
        self._buttons: dict[str, QPushButton] = {}
        root = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow(tr("Theme key"), self.key)
        form.addRow(tr("Display name"), self.name)
        form.addRow(tr("Appearance"), self.mode)
        for role in self.COLOR_ROLES:
            button = QPushButton(self._colors[role], self)
            button.setAccessibleName(tr(f"Choose {role} colour"))
            button.clicked.connect(lambda _checked=False, r=role: self._choose_color(r))
            self._buttons[role] = button
            form.addRow(role.replace("_", " ").title(), button)
        root.addLayout(form)
        self.preview = QLabel(tr("The quick brown fox jumps over the lazy dog"), self)
        self.preview.setWordWrap(True)
        self.preview.setMinimumHeight(64)
        root.addWidget(self.preview)
        self.report = QLabel(self)
        root.addWidget(self.report)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        for standard, label in (
            (QDialogButtonBox.StandardButton.Save, "Save"),
            (QDialogButtonBox.StandardButton.Cancel, "Cancel"),
        ):
            button = buttons.button(standard)
            if button is not None:
                button.setText(tr(label))
        buttons.accepted.connect(self._accept_validated)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.mode.currentTextChanged.connect(self._refresh_preview)
        self._refresh_preview()

    def _choose_color(self, role: str) -> None:
        selected = QColorDialog.getColor(
            QColor(self._colors[role]), self, tr(f"Choose {role}")
        )
        if selected.isValid():
            self._colors[role] = selected.name(QColor.NameFormat.HexRgb)
            self._buttons[role].setText(self._colors[role])
            self._refresh_preview()

    def _candidate(self) -> Theme:
        return Theme(self.key.text().strip(), self.name.text().strip(), self.mode.currentText(), self._colors)

    def _refresh_preview(self) -> None:
        try:
            theme = self._candidate()
            c = theme.colors
            self.preview.setStyleSheet(
                f"background:{c['window']}; color:{c['text']}; border:1px solid {c['border']};"
                "border-radius:10px; padding:14px;"
            )
            report = theme.contrast_report()
            self.report.setText(
                tr("Contrast") + ": "
                + " · ".join(f"{tr(k.replace('_', ' '))} {v:.2f}:1" for k, v in report.items())
            )
        except (ValueError, KeyError) as exc:
            self.preview.setStyleSheet("")
            self.report.setText(str(exc))

    def _accept_validated(self) -> None:
        try:
            theme = self._candidate()
            if theme.key in THEMES:
                self.report.setText(tr(f"Theme key {theme.key!r} already exists"))
                return
            register_theme(theme)
        except (ValueError, KeyError) as exc:
            self.report.setText(str(exc))
            return
        self.accept()

    def theme(self) -> Theme:
        """Return the saved theme; call after Accepted."""
        return THEMES[self.key.text().strip()]
