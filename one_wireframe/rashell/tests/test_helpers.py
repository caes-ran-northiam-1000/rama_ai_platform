import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QListWidgetItem  # noqa: E402

from rashell import CardItemDelegate  # noqa: E402
from rashell.concurrency import Task  # noqa: E402
from rashell.design_systems.fluent.button import FluentButton  # noqa: E402
from rashell.design_systems.material.button import MaterialButton  # noqa: E402
from rashell.i18n import set_locale_direction  # noqa: E402
from rashell.mvvm import ViewModel  # noqa: E402
from rashell import make_shell  # noqa: E402
from rashell.shell.main_window import AppShell  # noqa: E402
from rashell.widgets.context_panel import install_text_context  # noqa: E402
from rashell.widgets.vrie import VRIESidePanel  # noqa: E402


def _app():
    return QApplication.instance() or QApplication([])


def test_view_model_emits_property_changes():
    _app()
    model = ViewModel()
    changes = []
    model.property_changed.connect(changes.append)

    model.notify_property_changed("title")

    assert changes == ["title"]
    with pytest.raises(ValueError):
        model.notify_property_changed("")


def test_background_task_reports_success_and_failure():
    _app()
    succeeded = Task(lambda value: value + 1, 41)
    values = []
    succeeded.signals.succeeded.connect(values.append)
    succeeded.run()
    assert values == [42]

    failed = Task(lambda: 1 / 0)
    errors = []
    failed.signals.failed.connect(errors.append)
    failed.run()
    assert len(errors) == 1
    assert isinstance(errors[0], ZeroDivisionError)


def test_rtl_locale_mirrors_application_layout():
    app = _app()
    original = app.layoutDirection()
    try:
        set_locale_direction("ar", app)
        assert app.layoutDirection() == Qt.LayoutDirection.RightToLeft
    finally:
        app.setLayoutDirection(original)


def test_design_system_buttons_use_active_theme_tokens():
    window = make_shell(AppShell, memory=True)
    material = MaterialButton(window.ui, "Material")
    fluent = FluentButton(window.ui, "Fluent")

    for theme in ("daylight", "midnight"):
        window.prefs.set("theme", theme)
        window.ui.apply()
        accent = window.ui.colors["accent"]
        assert accent in material.styleSheet()
        assert accent in fluent.styleSheet()
    window.close()


def test_vrie_recents_use_card_rows_and_native_context_menu_can_be_preserved():
    _app()
    panel = VRIESidePanel()
    assert isinstance(panel.list.itemDelegate(), CardItemDelegate)
    item = QListWidgetItem("Recent item")
    item.setData(Qt.ItemDataRole.UserRole + 1, "modified recently")
    panel.list.addItem(item)
    panel.resize(400, 200)
    panel.show()
    QApplication.processEvents()
    assert not panel.list.grab().toImage().isNull()

    edit = QLineEdit()
    edit.setProperty("_preserve_native_context_menu", True)
    assert install_text_context(edit) is None
    assert edit.contextMenuPolicy() == Qt.ContextMenuPolicy.DefaultContextMenu
    panel.close()
