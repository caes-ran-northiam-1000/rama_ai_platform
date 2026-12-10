"""Qt translation helpers."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLocale, QTranslator, Qt

_installed_translators: list[QTranslator] = []

def tr(message: str, context: str = "Rashell") -> str:
    """Translate a user-facing string through Qt's installed translators."""
    return QCoreApplication.translate(context, message)


def install_catalog(
    catalog: str | Path,
    locale_name: str,
    app: QCoreApplication | None = None,
) -> QTranslator:
    """Install a Qt ``.qm`` catalog and mirror widgets for right-to-left locales."""
    app = app or QCoreApplication.instance()
    if app is None:
        raise RuntimeError("A QCoreApplication must exist before installing translations")
    translator = QTranslator(app)
    if not translator.load(str(catalog)):
        raise FileNotFoundError(f"Unable to load Qt translation catalog: {catalog}")
    app.installTranslator(translator)
    app.setLayoutDirection(QLocale(locale_name).textDirection())
    _installed_translators.append(translator)
    return translator


def set_locale_direction(locale_name: str, app: QCoreApplication | None = None) -> None:
    """Set application layout direction from a BCP-47 or Qt locale identifier."""
    app = app or QCoreApplication.instance()
    if app is None:
        raise RuntimeError("A QCoreApplication must exist before setting locale direction")
    direction = QLocale(locale_name).textDirection()
    app.setLayoutDirection(
        Qt.LayoutDirection.RightToLeft
        if direction == Qt.LayoutDirection.RightToLeft
        else Qt.LayoutDirection.LeftToRight
    )
