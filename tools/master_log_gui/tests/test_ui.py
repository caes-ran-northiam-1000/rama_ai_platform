import os
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QScrollArea

from master_log_gui.app import MasterLogWidget
from master_log_gui.connections import Connection


def test_main_views_and_detail_pages_scroll_vertically():
    app = QApplication.instance() or QApplication([])
    widget = MasterLogWidget(
        connections=[Connection("test", "http://127.0.0.1:9", "http://127.0.0.1:10")],
        settings_key=f"MasterLogGUI-test-{uuid.uuid4().hex}",
    )
    try:
        widget.resize(1020, 760)
        widget.show()
        widget.show_dock_tab("insights")
        app.processEvents()
        assert isinstance(widget.page_scroll, QScrollArea)
        assert widget.page_scroll.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        assert widget.page_scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert widget.page_scroll.verticalScrollBar().maximum() > 0
        assert isinstance(widget.inspector.details_scroll, QScrollArea)
        assert widget.inspector.details_scroll.verticalScrollBar().maximum() > 0
        assert widget.insights.stack.count() == 3
        for index in range(widget.insights.stack.count()):
            page = widget.insights.stack.widget(index)
            assert isinstance(page, QScrollArea)
            assert page.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
            assert page.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert widget.insights.overview_scroll.verticalScrollBar().maximum() > 0
    finally:
        widget.shutdown()
        widget.deleteLater()
        app.processEvents()
