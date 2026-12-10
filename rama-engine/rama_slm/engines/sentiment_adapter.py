"""Optional adapter for RamaAI's existing JSON-backed sentiment classifier."""
from __future__ import annotations

import importlib.util
from pathlib import Path

class SentimentAdapter:
    def __init__(self, script_path: str | Path, model_path: str | Path):
        self.script_path, self.model_path = Path(script_path), Path(model_path)
        if not self.script_path.is_file():
            raise FileNotFoundError(f"Sentiment classifier script not found: {self.script_path}")
        spec = importlib.util.spec_from_file_location("rama_optional_sentiment", self.script_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot import sentiment classifier from {self.script_path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if not hasattr(module, "RamaAI"):
            raise AttributeError("Expected the existing classifier script to expose RamaAI.load(path).")
        self.model = module.RamaAI.load(self.model_path)

    def analyze(self, text: str) -> dict:
        result = self.model.predict(text)
        return {"label": result.get("label"), "probabilities": result.get("probabilities", {}),
                "confidence": result.get("confidence"),
                "confidence_is_calibrated": result.get("confidence_is_calibrated", False),
                "note": "Sentiment describes tone; it is not a judgment of philosophical correctness."}
