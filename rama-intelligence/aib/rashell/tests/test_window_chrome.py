import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QAbstractAnimation, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from rashell import make_shell  # noqa: E402
from rashell.chrome.workspace_pill import WorkspacePillRail  # noqa: E402
from rashell.shell.main_window import AppShell  # noqa: E402


class ChromeShell(AppShell):
    app_name = "Rashell Tests"
    org = "RashellTests"
    workspace_tabs = (("home", "Home"), ("library", "Library"), ("viewer", "Viewer"))


def _shell(**defaults):
    return make_shell(ChromeShell, memory=True, defaults=defaults)


def test_custom_frame_is_frameless_by_default():
    window = _shell()
    assert window._custom_frame
    assert window.windowFlags() & Qt.WindowType.FramelessWindowHint


def test_native_frame_when_requested():
    window = _shell(window_frame="native")
    assert not window._custom_frame
    assert not (window.windowFlags() & Qt.WindowType.FramelessWindowHint)


def test_pill_rests_on_selected_tab():
    window = _shell()
    rail = window._workspace_tab_rail
    assert isinstance(rail, WorkspacePillRail)
    window.set_workspace_tab("library")
    QApplication.processEvents()
    rail.sync()
    assert rail.selected == "library"
    assert rail._pill.geometry() == rail.buttons["library"].geometry()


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
