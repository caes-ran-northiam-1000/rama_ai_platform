import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

from rama_data_analysis.records import new_conversation_record, new_qa_record
from rama_data_analysis.workbench import RamaDataWorkbench


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


def _write_jsonl(path, records):
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    return path


def test_workbench_loads_and_edits_schema0_records(qt_app, tmp_path):
    qa = {
        **new_qa_record(),
        "record_id": "qa-1",
        "question": "What is Rama?",
        "answer": "A local assistant.",
    }
    conversation = {
        **new_conversation_record(),
        "record_id": "chat-1",
        "messages": [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi there."},
        ],
    }
    source = _write_jsonl(tmp_path / "records.jsonl", [qa, conversation])

    window = RamaDataWorkbench(tmp_path)
    try:
        assert window.open_paths([source], append=False, confirmed=True)
        assert [record["record_id"] for record in window.records] == ["qa-1", "chat-1"]
        assert window.dirty is False

        window.inspector.line_inputs["record_id"].setText("qa-2")
        window.inspector.text_inputs["question"].setPlainText("What is Rama Pro?")
        window.inspector.text_inputs["answer"].setPlainText("A local assistant with a workbench.")
        window.inspector.commit()
        assert window.records[0]["record_id"] == "qa-2"
        assert window.records[0]["question"] == "What is Rama Pro?"
        assert window.records[0]["answer"] == "A local assistant with a workbench."
        assert window.dirty is True

        window._switch_workspace("conversation.sft")
        assert window.workspace_type == "conversation.sft"
        assert window.proxy.rowCount() == 1
        cards = window.inspector.message_cards
        assert len(cards) == 2
        cards[0].content.setPlainText("What is Rama?")
        window.inspector.commit()
        assert window.records[1]["messages"][0]["content"] == "What is Rama?"

        window._new_record("knowledge.qa")
        assert window.records[-1]["record_type"] == "knowledge.qa"
        assert window.doc.can_undo()
    finally:
        window.doc.reset()
        window.close()
        qt_app.processEvents()
