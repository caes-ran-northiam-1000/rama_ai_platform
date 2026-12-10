"""Lightweight criticism prompts based on common argument diagnostics."""
from __future__ import annotations

import re

class CriticismEngine:
    def inspect(self, question: str, context: str = "") -> list[str]:
        text = (question + " " + context).casefold()
        checks = []
        if re.search(r"\b(always|never|everyone|no one|nothing|everything)\b", text):
            checks.append("Check whether a broad or absolute claim has counterexamples.")
        if any(word in text for word in ("good", "bad", "fair", "free", "meaning", "knowledge")):
            checks.append("Clarify the central evaluative or abstract term before drawing a conclusion.")
        if any(word in text for word in ("therefore", "because", "must", "proves")):
            checks.append("Check whether the stated reasons support the conclusion, and whether another explanation fits.")
        if not checks:
            checks.append("Consider what evidence or argument would count against the proposed view.")
        return checks
