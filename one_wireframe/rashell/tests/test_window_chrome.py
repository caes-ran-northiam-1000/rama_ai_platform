import sys

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QAbstractAnimation, QSettings, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFrame  # noqa: E402

from rashell import make_shell  # noqa: E402
from rashell.chrome.workspace_pill import WorkspacePillRail  # noqa: E402
from rashell.core.constants import HOME, PREFS_SCHEMA, SETTINGS  # noqa: E402
from rashell.core.prefs import Prefs  # noqa: E402
from rashell.platform.native import override_capabilities  # noqa: E402
from rashell.shell.main_window import AppShell  # noqa: E402
from rashell.shell.widget_shell import WidgetShell  # noqa: E402
from rashell.services.actions import ActionRegistry  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402


class ChromeShell(AppShell):
    app_name = "Rashell Tests"
    org = "RashellTests"
    workspace_tabs = (("home", "Home"), ("library", "Library"), ("viewer", "Viewer"))


class DrawerFirstShell(ChromeShell):
    title_bar_visible = False
    drawer_toggle_in_drawer = True
    defaults = {**AppShell.defaults, "side_panel_visible": False}


def _shell(**defaults):
    return make_shell(ChromeShell, memory=True, defaults=defaults)


def test_native_title_bar_is_the_default():
    window = _shell()
    assert not window._custom_frame
    assert not (window.windowFlags() & Qt.WindowType.FramelessWindowHint)
    assert not window.centralWidget().rounded      # the OS owns the window shape
    assert window.title_bar._draggable is False    # the native bar drags, not our rail
    assert window._size_grip is None
    assert not hasattr(window, "traffic_lights")


def test_custom_frame_when_requested():
    override_capabilities(system="macos")
    try:
        window = _shell(window_frame="custom")
        assert window._custom_frame
        assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
        assert window.windowFlags() & Qt.WindowType.NoDropShadowWindowHint
        assert window.centralWidget().rounded
        assert window.title_bar._draggable is True
        assert window.traffic_lights._button_colors[0][1] == window.ui.colors["danger"]
    finally:
        override_capabilities(None)


def test_custom_frame_corner_is_clear_and_edge_is_painted():
    override_capabilities(system="macos")
    try:
        window = _shell(window_frame="custom")
        window.show()
        QApplication.processEvents()

        frame = window.centralWidget().grab().toImage()

        assert frame.pixelColor(0, 0).alpha() == 0
        assert frame.pixelColor(frame.width() // 2, 0).alpha() > 0
        window.close()
    finally:
        override_capabilities(None)


def test_frameless_option_is_unavailable_without_native_controls():
    override_capabilities(system="linux", frameless=True)
    try:
        window = _shell(window_frame="custom")
        assert not window._custom_frame
    finally:
        override_capabilities(None)


def test_unified_titlebar_prefers_the_native_drag_region_on_macos():
    if sys.platform != "darwin" or not hasattr(Qt.WindowType, "ExpandedClientAreaHint"):
        pytest.skip("macOS unified title-bar flags are not available")
    override_capabilities(system="macos", unified_titlebar=True, frameless=True)
    try:
        window = _shell(unified_titlebar=True)
        assert window._unified
        assert not window._custom_frame
        assert window.title_bar._draggable
        window.show()
        QTest.mouseDClick(window.title_bar, Qt.MouseButton.LeftButton)
        assert window.isMaximized()
        QTest.mouseDClick(window.title_bar, Qt.MouseButton.LeftButton)
        assert not window.isMaximized()
        window.close()
    finally:
        override_capabilities(None)


def test_generic_shell_defaults_to_home_and_settings():
    window = make_shell(AppShell, memory=True)
    assert window.workspace_tabs == ((HOME, "Home"), (SETTINGS, "Settings"))
    assert window.prefs["side_panel_expanded"] is False
    assert "side_panel_expanded" not in AppShell.defaults


def test_native_frame_and_drawer_first_layout():
    window = make_shell(DrawerFirstShell, memory=True)
    window.show()
    QApplication.processEvents()

    body = window.drawer.body.itemAt(0).widget()
    body_layout = body.layout()
    toggle_row = body_layout.itemAt(0).layout()
    assert not window._custom_frame
    assert not (window.windowFlags() & Qt.WindowType.FramelessWindowHint)
    assert window.title_bar.isHidden()
    assert toggle_row.itemAt(0).widget() is window.toggle_button
    assert not window.side_panel.isVisible()
    assert not window.side_toggle.isVisible()

    window.prefs.set("drawer_expanded", False)
    QTest.qWait(220)
    assert window.drawer.width() == window.ui.s(60)
    assert window.toggle_button.isVisible()
    assert not window.drawer_list.isVisible()

    window.prefs.set("drawer_expanded", True)
    QTest.qWait(220)
    assert window.drawer.expanded
    assert window.drawer_list.isVisible()
    window.close()


def test_rail_row_is_compact_under_the_native_title_bar():
    window = _shell()
    window.show()
    QApplication.processEvents()
    assert window.title_bar.height() <= 60
    container = window.title_bar.findChild(QFrame, "rashellTopPillContainer")
    assert container.height() <= window.title_bar.height()
    window.close()


def test_window_title_follows_the_page():
    window = _shell()
    assert window.windowTitle() == "Rashell Tests"
    window.show_page(SETTINGS)
    assert window.windowTitle() == "Settings \u2014 Rashell Tests"
    window.show_page(HOME)
    assert window.windowTitle() == "Rashell Tests"


def test_header_actions_are_visible_in_the_rail_row():
    window = _shell()
    window.show()
    button = window.add_header_action("Share", lambda: None)
    QApplication.processEvents()
    assert button.isVisibleTo(window)
    assert window.title_bar.isAncestorOf(button)
    window.close()


def test_narrow_window_scrolls_tabs_instead_of_clipping():
    class CrowdedShell(ChromeShell):
        workspace_tabs = tuple((f"tab_{index}", f"Workspace {index}") for index in range(10))

    window = make_shell(CrowdedShell, memory=True)
    window.resize(window.minimumWidth(), 600)
    window.show()
    QApplication.processEvents()
    scroller = window._workspace_tab_scroller
    rail = window._workspace_tab_rail
    window.set_workspace_tab("viewer")
    QApplication.processEvents()
    QApplication.processEvents()
    # every tab keeps its natural width (nothing is squeezed or elided)
    for button in rail.buttons.values():
        assert button.width() >= button.sizeHint().width()
    assert scroller.viewport().width() <= rail.width()
    assert window._workspace_overflow.isVisible()
    window.close()


def test_wide_window_shows_every_tab_unscrolled():
    window = _shell()
    window.resize(1400, 700)
    window.show()
    QApplication.processEvents()
    scroller = window._workspace_tab_scroller
    assert scroller.horizontalScrollBar().maximum() == 0
    window.close()


def _stored_prefs(tmp_path, frame, schema):
    ini = tmp_path / "prefs.ini"
    store = QSettings(str(ini), QSettings.Format.IniFormat)
    store.setValue("window_frame", frame)
    store.setValue("_shell_schema", schema)
    store.sync()
    return Prefs("RashellTests", "Migrate", path=str(ini))


def test_1_1_custom_frame_is_migrated_to_native(tmp_path):
    prefs = _stored_prefs(tmp_path, "custom", 4)
    assert prefs["window_frame"] == "native"


def test_current_schema_keeps_an_explicit_custom_choice(tmp_path):
    prefs = _stored_prefs(tmp_path, "custom", PREFS_SCHEMA)
    assert prefs["window_frame"] == "custom"


def test_pill_rests_on_selected_tab():
    window = _shell()
    rail = window._workspace_tab_rail
    assert isinstance(rail, WorkspacePillRail)
    window.set_workspace_tab("library")
    QApplication.processEvents()
    rail.sync()
    assert rail.selected == "library"
    assert rail._pill.geometry() == rail.buttons["library"].geometry()


def test_workspace_activity_is_exposed_to_screen_readers():
    window = _shell()
    button = window._workspace_tab_buttons["library"]
    window.set_workspace_activity("library", True)
    assert button.accessibleDescription() == "Activity available"
    assert button.text().endswith("\u2022")
    window.set_workspace_activity("library", False)
    assert button.accessibleDescription() == ""
    assert button.text() == "Library"
    window.close()


def test_workspace_tabs_support_focus_arrow_navigation_and_shortcuts():
    window = _shell()
    window.add_page("library", QWidget(), "Library")
    window.add_page("viewer", QWidget(), "Viewer")
    window.show()
    QApplication.processEvents()
    rail = window._workspace_tab_rail
    first = rail.buttons["home"]
    first.setFocus()
    QTest.keyClick(first, Qt.Key.Key_Right)
    assert window.current_page == "library"
    assert rail.buttons["library"].hasFocus()
    assert rail.buttons["home"].focusPolicy() == Qt.FocusPolicy.StrongFocus
    assert any(action.shortcut().toString() == "Ctrl+1" for action in window.actions())
    window.close()


def test_workspace_tabs_can_be_reordered_and_closed():
    class ClosableShell(ChromeShell):
        closable_workspace_tabs = ("library",)

    window = make_shell(ClosableShell, memory=True)
    window.add_page("library", QWidget(), "Library")
    rail = window._workspace_tab_rail
    rail.reorder("viewer", "library")
    assert tuple(rail.buttons) == ("home", "viewer", "library")
    assert tuple(key for key, _label in window.workspace_tabs) == tuple(rail.buttons)
    assert "library" in rail._close_buttons
    rail._close_buttons["library"].click()
    assert "library" not in rail.buttons
    assert "library" not in window._pages
    assert tuple(key for key, _label in window.workspace_tabs) == ("home", "viewer")
    window.close()


def test_legacy_widget_properties_resolve_to_rashell_names():
    window = _shell()
    chrome = window.centralWidget()
    with pytest.warns(DeprecationWarning):
        chrome.setProperty("rmsFrameColor", "#123456")
    assert chrome.property("rashellFrameColor") == "#123456"
    with pytest.warns(DeprecationWarning):
        assert chrome.property("rmsFrameColor") == "#123456"
    window.close()


class WidgetTestShell(WidgetShell):
    app_name = "Widget Shell Tests"
    org = "RashellTests"
    PAGES = {"home": lambda: QWidget(), "reports": lambda: QWidget()}


def test_widget_shell_routes_and_caches_declared_pages():
    window = make_shell(WidgetTestShell, memory=True)
    reports = window.app_widget("reports")
    assert reports is not None
    assert window.app_widget("reports") is reports
    window.open_workspace("reports")
    assert window.current_page == "reports"
    assert window.stack.currentWidget() is reports


def test_command_palette_search_is_attached_to_the_workspace_row():
    window = _shell()
    registry = ActionRegistry(window)
    registry.register("test.action", "Test action", lambda: None)
    window.set_command_palette(registry)
    assert window.title_bar.isAncestorOf(window.command_search)
    assert window.command_search.accessibleName() == "Search commands"
    assert any(action.shortcut().toString() == "Ctrl+K" for action in window.actions())


def test_switching_tabs_animates_the_shared_pill():
    window = _shell()
    window.show()
    QApplication.processEvents()
    rail = window._workspace_tab_rail
    rail.select("home")
    QApplication.processEvents()
    rail.select("viewer")
    assert rail._anim.state() == QAbstractAnimation.State.Running
    assert rail._anim.endValue() == rail.buttons["viewer"].geometry()
    window.close()
