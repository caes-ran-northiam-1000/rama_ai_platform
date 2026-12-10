"""Material Design 3 Text Field component.

Implements text fields with floating labels, helper text,
and error states following Material Design 3 guidelines.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import (
    QLineEdit,
    QLabel,
    QVBoxLayout,
    QWidget,
    QHBoxLayout,
)

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class TextFieldVariant(Enum):
    """Text field variant types."""

    FILLED = "filled"
    OUTLINED = "outlined"


class MaterialTextField(QWidget):
    """Material Design 3 Text Field.

    Features floating labels, helper text, character counter,
    and error states with proper Material Design 3 styling.
    """

    text_changed = Signal(str)
    editing_finished = Signal()

    def __init__(
        self,
        ui: UIStyle,
        label: str = "",
        placeholder: str = "",
        variant: TextFieldVariant = TextFieldVariant.FILLED,
        helper_text: str = "",
        max_length: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self.label_text = label
        self.placeholder_text = placeholder
        self.variant = variant
        self.helper_text_text = helper_text
        self.max_length = max_length
        self._error_text: str = ""
        self._has_error = False

        self._setup_ui()
        self._apply_style()
        self.ui.watch(self, self._apply_style)

    def _setup_ui(self) -> None:
        """Setup the text field UI."""
        self.setObjectName("materialTextField")

        layout = QVBoxLayout(self)
        self._outer_layout = layout
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(self.ui.s(4))

        # Container for the input field
        self.input_container = QWidget()
        self.input_container.setObjectName("inputContainer")
        input_layout = QVBoxLayout(self.input_container)
        self._input_layout = input_layout
        input_layout.setContentsMargins(0, 0, 0, 0)
        input_layout.setSpacing(0)

        # Floating label
        self.floating_label = QLabel(self.label_text)
        self.floating_label.setObjectName("floatingLabel")
        self.floating_label.hide()
        input_layout.addWidget(self.floating_label)

        # Text input
        self.text_input = QLineEdit()
        self.text_input.setObjectName("textInput")
        self.text_input.setAccessibleName(self.label_text or self.placeholder_text or "Text input")
        self.text_input.installEventFilter(self)
        self.text_input.setPlaceholderText(self.placeholder_text if not self.label_text else "")
        if self.max_length > 0:
            self.text_input.setMaxLength(self.max_length)
        self.text_input.textChanged.connect(self._on_text_changed)
        self.text_input.editingFinished.connect(self._on_editing_finished)
        input_layout.addWidget(self.text_input)

        layout.addWidget(self.input_container)

        # Helper text and character counter
        self.footer = QWidget()
        footer_layout = QHBoxLayout(self.footer)
        self._footer_layout = footer_layout
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(8)

        self.helper_label = QLabel(self.helper_text_text)
        self.helper_label.setObjectName("helperLabel")
        footer_layout.addWidget(self.helper_label, 1)

        self.counter_label = QLabel()
        self.counter_label.setObjectName("counterLabel")
        self.counter_label.hide()
        footer_layout.addWidget(self.counter_label)

        layout.addWidget(self.footer)

    def _apply_style(self) -> None:
        """Apply Material Design 3 styling."""
        s = self.ui.s
        colors = self.ui.colors
        self._outer_layout.setSpacing(s(4))
        self._footer_layout.setSpacing(s(8))

        # Variant-specific styles
        if self.variant == TextFieldVariant.FILLED:
            container_bg = self._blend(colors["card"], colors["text"], 0.04)
            border = "none"
            label_bg = container_bg
        else:  # OUTLINED
            container_bg = "transparent"
            border = f"1px solid {colors.get('border', '#262b36')}"
            label_bg = colors.get("window", colors["card"])

        error_color = colors.get("danger", "#e5484d")
        focus_color = colors.get("accent", "#6c8cff")

        self.setStyleSheet(f"""
            #inputContainer {{
                background-color: {container_bg};
                border: {border};
                border-radius: {s(4)}px;
                padding: {s(16)}px;
            }}
            #inputContainer[focused="true"] {{
                border: 2px solid {focus_color};
                padding: {s(15)}px;
            }}
            #inputContainer[error="true"] {{
                border: 2px solid {error_color};
                padding: {s(15)}px;
            }}
            #floatingLabel {{
                background-color: {label_bg};
                color: {colors['muted']};
                font-size: {s(12)}px;
                padding: 0 {s(4)}px;
            }}
            #textInput {{
                background: transparent;
                border: none;
                color: {colors['text']};
                font-size: {s(16)}px;
                padding: {s(8)}px 0;
            }}
            #textInput::placeholder {{
                color: {colors['muted']};
            }}
            #helperLabel {{
                color: {colors['muted']};
                font-size: {s(12)}px;
            }}
            #helperLabel[error="true"] {{
                color: {error_color};
            }}
            #counterLabel {{
                color: {colors['muted']};
                font-size: {s(12)}px;
            }}
        """)

        # Update floating label position
        self._update_floating_label()

    def _update_floating_label(self) -> None:
        """Update the floating label position and visibility."""
        has_text = bool(self.text_input.text())
        show_label = bool(self.label_text) and (has_text or self.text_input.hasFocus())
        self.floating_label.setVisible(show_label)
        self.text_input.setPlaceholderText("" if show_label else (self.label_text or self.placeholder_text))
        self.floating_label.setText(self.label_text)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.text_input and event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.input_container.setProperty("focused", "true" if event.type() == QEvent.Type.FocusIn else "false")
            self.style().unpolish(self.input_container)
            self.style().polish(self.input_container)
            self._update_floating_label()
        return super().eventFilter(watched, event)

    def _on_text_changed(self, text: str) -> None:
        """Handle text change."""
        self._update_floating_label()

        # Update counter
        if self.max_length > 0:
            self.counter_label.setText(f"{len(text)}/{self.max_length}")
            self.counter_label.setVisible(True)

        # Clear error on edit
        if self._has_error:
            self.clear_error()

        self.text_changed.emit(text)

    def _on_editing_finished(self) -> None:
        """Handle editing finished."""
        self.editing_finished.emit()

    def set_text(self, text: str) -> None:
        """Set the text field value."""
        self.text_input.setText(text)

    def text(self) -> str:
        """Get the text field value."""
        return self.text_input.text()

    def set_error(self, error_text: str) -> None:
        """Set an error state."""
        self._has_error = True
        self._error_text = error_text
        self.helper_label.setText(error_text)
        self.helper_label.setProperty("error", "true")
        self.input_container.setProperty("error", "true")
        self.style().unpolish(self.helper_label)
        self.style().polish(self.helper_label)
        self.style().unpolish(self.input_container)
        self.style().polish(self.input_container)

    def clear_error(self) -> None:
        """Clear the error state."""
        self._has_error = False
        self._error_text = ""
        self.helper_label.setText(self.helper_text_text)
        self.helper_label.setProperty("error", "false")
        self.input_container.setProperty("error", "false")
        self.style().unpolish(self.helper_label)
        self.style().polish(self.helper_label)
        self.style().unpolish(self.input_container)
        self.style().polish(self.input_container)

    def set_helper_text(self, text: str) -> None:
        """Set the helper text."""
        self.helper_text_text = text
        if not self._has_error:
            self.helper_label.setText(text)

    def set_placeholder(self, text: str) -> None:
        """Set the placeholder text."""
        self.placeholder_text = text
        if not self.text_input.text() and not self.label_text:
            self.text_input.setPlaceholderText(text)

    def _blend(self, color1: str, color2: str, t: float) -> str:
        """Blend two colors."""
        from rashell.core.colors import blend
        return blend(color1, color2, t)
