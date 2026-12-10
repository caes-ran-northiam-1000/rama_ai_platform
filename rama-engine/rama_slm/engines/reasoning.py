"""Produces a short argument map, not hidden chain-of-thought."""
from __future__ import annotations

import re

class ReasoningEngine:
    def analyze(self, question: str, retrieved: list[dict] | None = None) -> dict:
        retrieved = retrieved or []
        terms = re.findall(r"\b(?:always|never|must|only|everyone|nothing|cannot|necessarily)\b", question, re.I)
        issue = "The question asks for a reasoned philosophical assessment."
        if "?" not in question:
            issue = "The prompt is a claim or topic that can be examined philosophically."
        evidence = [doc.get("source_location") or doc.get("record_id") or "Local source" for doc in retrieved[:3]]
        return {"issue": issue, "assumptions_to_check": list(dict.fromkeys(terms)),
                "argument_map": ["Clarify the key terms.", "State the central claim and its reasons.", "Test a plausible objection or counterexample."],
                "retrieved_sources": evidence}
