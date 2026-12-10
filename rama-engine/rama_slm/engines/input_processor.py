from __future__ import annotations

import re

TOPIC_WORDS = {
    "ethics": ("moral", "ethic", "right", "wrong", "virtue", "justice"),
    "meaning_of_life": ("meaning", "purpose", "life", "existence"),
    "free_will": ("free will", "freely", "choose", "determinism", "choice", "responsibility"),
    "knowledge": ("knowledge", "truth", "belief", "skeptic"),
    "metaphysics": ("reality", "being", "consciousness", "mind", "universe"),
    "political_philosophy": ("state", "power", "liberty", "rights", "government"),
    "religion": ("religion", "faith", "theology"),
    "logic": ("logic", "validity", "inference", "deduction"),
}
MODE_WORDS = {
    "comparison": ("compare", "difference", "versus", " vs "),
    "criticism": ("critique", "criticize", "weakness", "assumption", "challenge"),
    "synthesis": ("synthesize", "bring together", "reconcile", "both perspectives"),
    "definition": ("what is", "define", "meaning of"),
    "argument": ("argue", "argument", "should", "is it true"),
}

def process_input(question: str) -> dict:
    text = question.strip()
    lowered = text.casefold()

    def contains_term(term: str) -> bool:
        return bool(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", lowered))

    topic = next((name for name, words in TOPIC_WORDS.items() if any(contains_term(word) for word in words)), "general_philosophy")
    mode = next((name for name, words in MODE_WORDS.items() if any(contains_term(word.strip()) for word in words)), "question_answering")
    names = re.findall(r"\b(?:Aristotle|Plato|Kant|Hume|Nietzsche|Camus|Socrates|Descartes|Confucius|Buddha|Marx|Mill|Rawls|Simone de Beauvoir|Beauvoir|Spinoza|Locke|Rousseau|Hobbes|Aquinas|Śaṅkara|Shankara|Nāgārjuna|Nagarjuna)\b", text, flags=re.I)
    return {"question": text, "topic": topic, "reasoning_mode": mode, "tags": list(dict.fromkeys(names)),
            "requested_perspective": "plural" if any(w in lowered for w in ("compare", "different", "both", "perspectives")) else "general"}
