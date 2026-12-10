"""Material 3 extensions over the shared, accessible component primitives."""
from __future__ import annotations
from PySide6.QtGui import QColor
from ..shared.components import (
    BadgeTone, DataTable, EmptyState, InfoBar, ProgressRing, SegmentedControl,
    StatusBadge, SwitchControl, CheckboxControl, ListItem, ThemedDialog,
)

class MaterialSwitch(SwitchControl):
    pass

class MaterialBadge(StatusBadge):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        role = {BadgeTone.NEUTRAL: "muted", BadgeTone.INFO: "info", BadgeTone.SUCCESS: "success",
                BadgeTone.WARNING: "warning", BadgeTone.DANGER: "danger"}[self.tone]
        color = QColor(c.get(role, c["accent"]))
        self.setStyleSheet(
            f"QLabel#ramaStatusBadge {{ color:{color.name()}; background:rgba({color.red()},{color.green()},{color.blue()},24);"
            f" border:1px solid rgba({color.red()},{color.green()},{color.blue()},90); border-radius:{s(99)}px;"
            f" padding:{s(4)}px {s(11)}px; font-weight:600; }}"
        )

class MaterialProgressRing(ProgressRing):
    pass

class MaterialSegmentedControl(SegmentedControl):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        for value, button in self._buttons.items():
            selected = value == self._value
            bg, fg = (c["accent"], c["accent_text"]) if selected else (c["card"], c["text"])
            button.setStyleSheet(
                f"QToolButton {{ color:{fg}; background:{bg}; border:1px solid {c['border']};"
                f" border-radius:{s(20)}px; padding:{s(8)}px {s(14)}px; }}"
                f"QToolButton:focus {{ border:2px solid {c['accent']}; }}"
            )

class MaterialEmptyState(EmptyState):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(f"QFrame#ramaEmptyState {{ background:{c['card']}; border:1px dashed {c['border']}; border-radius:{s(18)}px; }}")

class MaterialDataTable(DataTable):
    pass

class MaterialInfoBar(InfoBar):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        role = {BadgeTone.NEUTRAL: "muted", BadgeTone.INFO: "info", BadgeTone.SUCCESS: "success",
                BadgeTone.WARNING: "warning", BadgeTone.DANGER: "danger"}[self.tone]
        color = QColor(c.get(role, c["accent"]))
        wash = f"rgba({color.red()},{color.green()},{color.blue()},24)"
        self.setStyleSheet(f"QFrame#ramaInfoBar {{ color:{c['text']}; background:{wash}; border-left:3px solid {color.name()}; border-radius:{s(12)}px; }}")

class MaterialCheckbox(CheckboxControl):
    pass

class MaterialListItem(ListItem):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(f"QFrame#ramaListItem {{ color:{c['text']}; background:{c['card']}; border:1px solid {c['border']}; border-radius:{s(12)}px; }} QFrame#ramaListItem:focus {{ border:2px solid {c['accent']}; }}")

class MaterialDialog(ThemedDialog):
    def _apply_theme(self) -> None:
        c, s = self.ui.colors, self.ui.s
        self.setStyleSheet(f"QDialog#ramaThemedDialog {{ color:{c['text']}; background:{c['window']}; border:1px solid {c['border']}; border-radius:{s(20)}px; }} QLabel#dialogHeading {{ color:{c['text']}; font-size:{s(18)}px; font-weight:600; }}")

__all__ = ["BadgeTone", "MaterialSwitch", "MaterialBadge", "MaterialProgressRing",
           "MaterialSegmentedControl", "MaterialEmptyState", "MaterialDataTable", "MaterialInfoBar",
           "MaterialCheckbox", "MaterialListItem", "MaterialDialog"]
