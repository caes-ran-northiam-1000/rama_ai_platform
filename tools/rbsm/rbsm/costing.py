"""Token-cost accounting for RBSM — pure helpers, no Qt.

rates.json schema:
  {
    "default_per_1m": 0.30,                      # USD per 1M tokens
    "by_model": {
      "lfm2.5": 0.10,                            # flat rate per 1M tokens
      "nomic-embed": {"per_1m": 0.02,
                      "prompt_per_1m": 0.01,
                      "completion_per_1m": 0.03} # optional split pricing
    }
  }
"""

from __future__ import annotations

import json
from pathlib import Path

DEFAULT_RATES = {"default_per_1m": 0.30, "by_model": {}}


def default_rates_path() -> Path:
    """Locate rates.json: inside the installed package first, then the repo root."""
    here = Path(__file__).resolve().parent
    for cand in (here / "rates.json", here.parent / "rates.json"):
        if cand.exists():
            return cand
    return here.parent / "rates.json"


def load_rates(path) -> dict:
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return dict(DEFAULT_RATES)


def _entry(entry) -> tuple[float, float, float]:
    """-> (per_1m, prompt_per_1m, completion_per_1m)"""
    if isinstance(entry, dict):
        per = float(entry.get("per_1m", entry.get("default_per_1m", 0.30)))
        return (per,
                float(entry.get("prompt_per_1m", per)),
                float(entry.get("completion_per_1m", per)))
    per = float(entry)
    return per, per, per


def rate_for(model: str | None, rates: dict) -> tuple[float, float, float]:
    """Resolve a model name to (per_1m, prompt_per_1m, completion_per_1m).

    Exact match first, then case-insensitive, then the default rate.
    """
    by_model = (rates or {}).get("by_model") or {}
    name = (model or "").strip()
    entry = by_model.get(name)
    if entry is None and name:
        low = name.lower()
        for k, v in by_model.items():
            if k.lower() == low:
                entry = v
                break
    if entry is None:
        entry = (rates or {}).get("default_per_1m", DEFAULT_RATES["default_per_1m"])
    return _entry(entry)


def request_cost(prompt_tokens: int, completion_tokens: int,
                 model: str | None, rates: dict) -> float:
    """USD cost of one request's token usage."""
    _, prompt_rate, completion_rate = rate_for(model, rates)
    return (prompt_tokens * prompt_rate + completion_tokens * completion_rate) / 1e6
