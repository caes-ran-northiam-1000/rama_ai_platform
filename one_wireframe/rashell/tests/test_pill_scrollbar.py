import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from rashell import PillScrollBar  # noqa: E402


@pytest.mark.parametrize(
    ("orientation", "size", "click_position"),
    [
        (Qt.Orientation.Horizontal, (240, 18), QPoint(235, 9)),
        (Qt.Orientation.Vertical, (18, 240), QPoint(9, 235)),
    ],
)
def test_pill_scrollbar_paints_and_clicks_to_end(orientation, size, click_position):
    app = QApplication.instance() or QApplication([])
    scrollbar = PillScrollBar(orientation)
    scrollbar.setRange(15, 115)
    scrollbar.setPageStep(20)
    scrollbar.resize(*size)
    scrollbar.show()
    app.processEvents()

    assert not scrollbar.grab().toImage().isNull()
    QTest.mouseClick(scrollbar, Qt.MouseButton.LeftButton, pos=click_position)
    assert scrollbar.value() == 115

    scrollbar.close()


def test_pill_scrollbar_rejects_nonpositive_thickness():
    app = QApplication.instance() or QApplication([])
    scrollbar = PillScrollBar()
    try:
        with pytest.raises(ValueError, match="at least 1 pixel"):
            scrollbar.setThickness(0)
    finally:
        scrollbar.close()
        app.processEvents()


def test_pill_scrollbar_can_change_orientation():
    app = QApplication.instance() or QApplication([])
    scrollbar = PillScrollBar(Qt.Orientation.Horizontal)
    try:
        scrollbar.setOrientation(Qt.Orientation.Vertical)
        assert scrollbar.maximumWidth() == scrollbar._thickness + 8
        assert scrollbar.maximumHeight() == 16777215

        scrollbar.setOrientation(Qt.Orientation.Horizontal)
        assert scrollbar.maximumHeight() == scrollbar._thickness + 8
        assert scrollbar.maximumWidth() == 16777215
    finally:
        scrollbar.close()
        app.processEvents()
