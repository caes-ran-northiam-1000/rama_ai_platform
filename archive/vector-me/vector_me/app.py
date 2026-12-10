"""Application entry point."""
from __future__ import annotations

import os
import sys

from PySide6.QtWidgets import QApplication

from .window import VectorStoreWindow


def main() -> int:
    os.environ.setdefault("QT_MAC_WANTS_LAYER", "1")
    app = QApplication(sys.argv[:1])
    app.setOrganizationName("Rama")
    app.setApplicationName("RamaVectorStoreManager")
    app.setApplicationDisplayName("Rama Vector Stores")
    window = VectorStoreWindow()
    window.show()
    return app.exec()
