"""Deterministic fallback for ``rama_slm.engines.input_processor.process_input``.

Used only when the full Rama engine package is not installed. It returns the
two keys the communication planner reads (``topic`` and ``reasoning_mode``).
"""
from __future__ import annotations

import re

_TOPICS = (
    ("ethics", r"\b(ethic|moral|virtue|ought|right and wrong|duty|good life)"),
    ("meaning_of_life", r"\b(meaning of life|purpose of life|why are we here|meaningful life)"),
    ("free_will", r"\b(free will|determinism|compatibilis)"),
    ("knowledge", r"\b(epistemolog|knowledge|justified|belief|skeptic)"),
    ("metaphysics", r"\b(metaphysic|existence|being|reality|substance|ontology|consciousness)"),
    ("political_philosophy", r"\b(justice|state|government|democra|rights|liberty|rawls|hobbes|locke)"),
)
_MODES = (
    ("comparison", r"\b(compare|contrast|difference between|versus|vs\.?)\b"),
    ("criticism", r"\b(critique|criticis|weakness|objection|flaw)"),
    ("synthesis", r"\b(synthesi[sz]e|combine|integrate|reconcile)"),
    ("definition", r"^\s*(what is|define|what does .* mean)"),
    ("argument", r"\b(argue|argument|prove|justify)"),
)


def process_input(text: str) -> dict:
    lowered = (text or "").casefold()
    topic = next((name for name, pattern in _TOPICS if re.search(pattern, lowered)), "general_philosophy")
    mode = next((name for name, pattern in _MODES if re.search(pattern, lowered)), "question_answering")
    return {"topic": topic, "reasoning_mode": mode, "text": text}
