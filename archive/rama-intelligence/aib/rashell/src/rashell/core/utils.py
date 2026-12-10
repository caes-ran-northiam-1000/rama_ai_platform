"""Small platform helpers."""

from __future__ import annotations

from PySide6.QtGui import QKeySequence


def shortcut_text(sequence: str) -> str:
    """Platform-native text for a shortcut (Ctrl+B -> ⌘B on macOS)."""
    return QKeySequence(sequence).toString(QKeySequence.SequenceFormat.NativeText)
