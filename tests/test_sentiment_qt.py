import os
from types import MethodType

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QPushButton

from sentiment_classifier import rama_sentiment_classifier as sentiment


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def test_sentiment_gui_analyzes_and_saves_feedback(application, tmp_path):
    model = sentiment.RamaAI.__new__(sentiment.RamaAI)
    model.temperature = 1.0
    model.feedback_count = 0
    model.explain = MethodType(lambda _self, _text: {
        "prediction": "positive",
        "probabilities": {"positive": 0.8, "neutral": 0.15, "negative": 0.05},
        "calibration": "calibrated",
        "features_extracted": 2,
        "features_known": 2,
        "contextual_features": 1,
        "clauses_analyzed": 1,
        "decision_margin": 0.65,
        "runner_up": "neutral",
        "contributions": {label: [] for label in sentiment.LABELS},
        "context_diagnostics": [],
    }, model)
    model.learn_from_label = MethodType(lambda _self, _text, label: {
        "old_probabilities": {label: 0.8},
        "new_probabilities": {label: 0.9},
    }, model)
    saved = []
    model.save = MethodType(lambda _self, path: saved.append(path), model)

    sentiment.run_gui(model, tmp_path / "model.json")
    window = next(
        widget for widget in QApplication.topLevelWidgets()
        if widget.windowTitle() == sentiment.ENGINE_NAME.upper()
    )
    try:
        window.text_input.setPlainText("A positive example.")
        next(button for button in window.findChildren(QPushButton) if button.text() == "Analyze").click()
        assert "Prediction: POSITIVE" in window.output.toPlainText()
        next(
            button for button in window.findChildren(QPushButton)
            if button.text() == "Feedback: Positive"
        ).click()
        assert "Feedback recorded: POSITIVE" in window.output.toPlainText()
        assert saved == [tmp_path / "model.json"]
    finally:
        window.close()
        application.processEvents()
