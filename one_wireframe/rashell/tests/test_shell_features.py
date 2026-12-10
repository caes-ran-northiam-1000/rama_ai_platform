import pytest
from types import SimpleNamespace

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QCheckBox,
    QMainWindow,
    QPushButton,
    QWidget,
)
from PySide6.QtTest import QTest  # noqa: E402

from rashell import HOME, SETTINGS, make_shell  # noqa: E402
from rashell.core.colors import contrast_ratio  # noqa: E402
from rashell.core.prefs import Prefs  # noqa: E402
from rashell.shell.main_window import AppShell  # noqa: E402
from rashell.settings.fields import (  # noqa: E402
    Button, Choice, Color, Info, Keybinding, List, Number, Password, PathField,
    Slider, Text, Toggle,
)


def _shell():
    return make_shell(AppShell, memory=True)


def test_drawer_side_panel_and_zoom_follow_preferences():
    window = _shell()
    assert window.drawer.expanded
    assert not window.side_panel.expanded

    window.prefs.set("drawer_expanded", False)
    window.prefs.set("drawer_expanded", True)
    window.prefs.set("side_panel_expanded", True)
    window.prefs.set("ui_zoom", 1.2)
    QTest.qWait(100)

    assert window.drawer.expanded
    assert window.side_panel.expanded
    expected = min(window.ui.s(720), window.screen().availableGeometry().width())
    assert window.minimumWidth() == expected


def test_settings_controls_bind_preferences_in_both_directions():
    window = _shell()
    reduce_motion = next(
        box for box in window.settings_page.findChildren(QCheckBox)
        if box.text() == "Reduce motion and animations"
    )
    assert not reduce_motion.isChecked()

    window.prefs.set("reduce_motion", True)
    assert reduce_motion.isChecked()
    reduce_motion.setChecked(False)
    assert not window.prefs["reduce_motion"]
    window.close()


def test_settings_back_button_navigates_home():
    window = _shell()
    window.show_page(SETTINGS)
    window.show()
    QApplication.processEvents()

    back = window.settings_page.findChild(QPushButton, "settingsBackHome")
    assert back is not None
    gap = window.settings_page.search.geometry().top() - back.geometry().bottom() - 1
    assert gap >= window.ui.s(8)
    QTest.mouseClick(back, Qt.MouseButton.LeftButton)
    assert window.current_page == HOME
    window.close()


def test_all_declarative_settings_field_types_build():
    window = _shell()
    fields = [
        Toggle("test_toggle", "Toggle", default=True),
        Number("test_number", "Number", default=3, lo=0, hi=10),
        Choice("test_choice", "Choice", options=("one", "two")),
        Text("test_text", "Text", default="value"),
        PathField("test_path", "Path"),
        Color("test_color", "Color"),
        Keybinding("test_keybinding", "Shortcut"),
        List("test_list", "List", default=["one"]),
        Password("test_password", "Password"),
        Info("test_info", "Information", hint="Read-only details"),
        Button("test_button", "Run", on_change=lambda: None),
        Slider("test_slider", "Slider", default=5, lo=0, hi=10),
    ]

    section = window.settings_page.add_section("Field builders", fields=fields)

    assert len(section.findChildren(QWidget, "settingsField")) == 9
    assert all(
        field.key in window.prefs
        for field in fields
        if not isinstance(field, (Info, Button))
    )
    window.close()


def test_theme_switch_changes_offscreen_shell_capture():
    window = _shell()
    window.show()
    QApplication.processEvents()
    light = window.grab().toImage()

    window.prefs.set("theme", "midnight")
    QApplication.processEvents()
    dark = window.grab().toImage()

    assert not light.isNull()
    assert not dark.isNull()
    assert light.size() == dark.size()
    assert light != dark
    window.close()


def test_high_contrast_preference_improves_theme_roles():
    window = _shell()
    before = dict(window.ui.colors)

    window.prefs.set("high_contrast", True)
    QTest.qWait(40)

    after = window.ui.colors
    for role, backgrounds, threshold in (
        ("text", ("window", "card", "sidebar"), 7.0),
        ("muted", ("window", "card", "sidebar"), 4.5),
        ("border", ("window", "card", "sidebar"), 3.0),
    ):
        for background in backgrounds:
            assert contrast_ratio(after[role], after[background]) >= threshold
    assert dict(after) != before
    assert not window.ui.translucent
    window.close()


def test_window_geometry_is_saved_under_the_current_screen():
    window = _shell()
    screen_name = window.screen().name()
    from urllib.parse import quote

    screen_key = quote(screen_name, safe="") if screen_name else "default"
    window.prefs.save_geometry(window, key="settings")

    assert window.prefs._qs.contains(
        f"windows/settings/screens/{screen_key}/geometry"
    )
    window.prefs.restore_geometry(window, key="settings")
    window.close()


def test_geometry_profiles_are_independent_across_screens():
    class ScreenWindow(QMainWindow):
        screen_name = "Display A"

        def screen(self):
            return SimpleNamespace(name=lambda: self.screen_name)

    app_window = _shell()
    prefs = Prefs("RashellTests", "ScreenGeometry", memory=True)
    window = ScreenWindow()
    window.resize(900, 600)
    prefs.save_geometry(window)
    window.screen_name = "Display B"
    prefs.save_geometry(window)

    assert prefs._qs.contains("screens/Display%20A/geometry")
    assert prefs._qs.contains("screens/Display%20B/geometry")
    assert prefs._qs.value("last_screen") == "Display%20B"
    window.close()
    app_window.close()
