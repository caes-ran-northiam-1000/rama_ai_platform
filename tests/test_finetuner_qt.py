import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

import rama_finetuner.qt_app as qt_app


class _Registry:
    def list_runs(self):
        return []


class _Service:
    pass


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def test_finetuner_shell_and_training_controls(application, tmp_path, monkeypatch):
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"model": {"path": "model", "model_id": "org/model"}}), encoding="utf-8")
    monkeypatch.setattr(qt_app, "ExperimentRegistry", _Registry)
    monkeypatch.setattr(qt_app, "DatasetService", lambda _root: _Service())
    monkeypatch.setattr(qt_app, "ObservabilityStore", lambda _root: _Service())
    monkeypatch.setattr(qt_app, "detect_hardware", lambda: {
        "mps_available": False, "cuda_available": False, "machine": "test",
        "platform": "test", "python": "3", "cpu_count": 1,
        "memory_total_bytes": None, "memory_available_bytes": None,
        "torch_version": "missing", "transformers_version": "missing",
        "peft_version": "missing", "mlx_lm_version": "missing", "mlx_available": False,
    })
    monkeypatch.setattr(qt_app, "inspect_model", lambda path: {
        "path": str(path), "available": False, "model_type": "unknown",
        "architecture": "unknown", "context_length": None,
    })
    window = qt_app.RamaFineTunerApp(profile)
    try:
        assert len(window.pages) == 7
        assert window.page_stack.currentWidget() is window.pages["overview"]
        options = window._training_options()
        assert options["epochs"] == 3
        assert options["device"] == "cpu"
        window._show_page("training")
        assert window.navigation_buttons["training"].isChecked()
    finally:
        window.close()
        application.processEvents()


def test_finetuner_evaluation_comparison_and_manual_review(application, tmp_path, monkeypatch):
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"model": {"path": "model"}}), encoding="utf-8")
    monkeypatch.setattr(qt_app, "ExperimentRegistry", _Registry)
    monkeypatch.setattr(qt_app, "DatasetService", lambda _root: _Service())
    monkeypatch.setattr(qt_app, "ObservabilityStore", lambda _root: _Service())
    monkeypatch.setattr(qt_app, "detect_hardware", lambda: {
        "mps_available": False, "cuda_available": False, "machine": "test",
        "platform": "test", "python": "3", "cpu_count": 1,
        "memory_total_bytes": None, "memory_available_bytes": None,
        "torch_version": "missing", "transformers_version": "missing",
        "peft_version": "missing", "mlx_lm_version": "missing", "mlx_available": False,
    })
    monkeypatch.setattr(qt_app, "inspect_model", lambda path: {
        "path": str(path), "available": False, "model_type": "unknown",
        "architecture": "unknown", "context_length": None,
    })
    report_path = tmp_path / "evaluation.json"
    report_path.write_text(json.dumps({
        "test_data_sha256": "test-hash",
        "comparisons": [{
            "record_id": "record-1",
            "question": "What is Rama?",
            "reference_answer": "A research project.",
            "base_answer": "A base answer.",
            "adapter_answer": "An adapter answer.",
        }],
    }), encoding="utf-8")
    window = qt_app.RamaFineTunerApp(profile)
    try:
        window._load_evaluation_report(report_path)
        assert window.evaluation_table.rowCount() == 1
        assert window.evaluation_base.toPlainText() == "A base answer."
        assert window.evaluation_adapter.toPlainText() == "An adapter answer."
        window.review_fields["relevance"].setCurrentText("Strong")
        window.review_notes.setPlainText("Answers the question.")
        window._save_evaluation_review()
        review = json.loads(report_path.with_suffix(".review.json").read_text(encoding="utf-8"))
        assert review["evaluation_report"] == str(report_path)
        assert review["test_data_sha256"] == "test-hash"
        assert review["reviews"]["0"]["relevance"] == "Strong"
        assert review["reviews"]["0"]["notes"] == "Answers the question."
    finally:
        window.close()
        application.processEvents()
