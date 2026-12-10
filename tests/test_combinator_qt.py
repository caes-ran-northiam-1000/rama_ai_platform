import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from rama_data_analysis.combiner import CombinatorApp


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


def test_combinator_shell_and_source_preview(qt_app, tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        '{"record_type":"knowledge.qa","question":"What is Rama?","answer":"A local assistant."}\n',
        encoding="utf-8",
    )
    window = CombinatorApp(tmp_path)
    try:
        window._add_paths([source])
        assert window.input_paths == [str(source)]
        assert window.output_folder.text() == str(tmp_path)

        window.input_table.selectRow(0)
        window._preview_selected()
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        poll = QTimer()

        def finish_when_ready():
            if window.job is None:
                loop.quit()

        poll.timeout.connect(finish_when_ready)
        poll.start(10)
        timer.start(5000)
        loop.exec()
        poll.stop()
        assert window.job is None
        assert "FIRST RECORDS" in window.report.toPlainText()
        assert "What is Rama?" in window.report.toPlainText()
    finally:
        window.close()
        qt_app.processEvents()
