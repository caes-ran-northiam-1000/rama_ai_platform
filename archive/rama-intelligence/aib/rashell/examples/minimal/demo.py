"""Minimal Rashell demo.

Run from the project root with::

    PYTHONPATH=src python examples/minimal/demo.py
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from rashell import run_widget


class WelcomePage(QWidget):
    """Small page showing where an application puts its own content."""

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        title = QLabel("Welcome to Rashell")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setObjectName("demoTitle")
        detail = QLabel(
            "This page is hosted inside the Rashell app shell.\n"
            "Use the shell controls to explore navigation and settings."
        )
        detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        detail.setWordWrap(True)
        layout.addStretch(1)
        layout.addWidget(title)
        layout.addWidget(detail)
        layout.addStretch(1)


def main() -> int:
    return run_widget(
        lambda _shell: WelcomePage(),
        app_name="Rashell Demo",
        org="Rashell",
    )


if __name__ == "__main__":
    raise SystemExit(main())
