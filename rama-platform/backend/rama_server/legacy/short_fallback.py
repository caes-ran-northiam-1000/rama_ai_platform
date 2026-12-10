"""Short-fallback intent pre-router for Rama.

Intercepts simple conversational small talk (greetings, thanks, farewells,
acknowledgments) at the very entry of the inference pipeline — BEFORE embedding
generation, vector retrieval, prompt assembly, or LLM inference — and returns
an instant canned response. Zero dependencies, ~0 MB overhead, <1 ms per query.

RAG memory isolation: fallback replies are never embedded, indexed, or written
to the vector store — they bypass the entire retrieval/generation path.
"""
from __future__ import annotations

import difflib
import random
import re
import time
from typing import Generator

# ---------------------------------------------------------------------------
# 3. Text normalization pipeline
# ---------------------------------------------------------------------------

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_STRETCH_RE = re.compile(r"(.)\1{2,}")
_SPACE_RE = re.compile(r"\s+")


def normalize_prompt(text: str) -> str:
    """Normalize raw user input for intent matching.

    Order: type check -> lowercase/strip -> strip punctuation/symbols/emoji ->
    squash 3+ repeated chars -> collapse whitespace.
    """
    if text is None or not isinstance(text, str):
        return ""
    t = text.lower().strip()
    t = _PUNCT_RE.sub("", t)          # keep only word chars + spaces
    t = _STRETCH_RE.sub(r"\1", t)     # "helloooo"->"helo", "hiiii"->"hi"
    t = _SPACE_RE.sub(" ", t).strip()
    return t


# ---------------------------------------------------------------------------
# 4. Guardrails — any hit => bypass router, use normal RAG+LLM pipeline
# ---------------------------------------------------------------------------

_GUARD_KEYWORDS = {
    "what", "why", "how", "when", "where", "who", "which", "whom", "whose",
    "can", "could", "would", "should", "will", "do", "does", "did",
    "is", "are", "help", "need", "want", "please", "pls", "explain",
    "tell", "show", "find", "search", "lookup", "summarize", "write",
    "code", "debug", "fix", "error", "issue", "problem", "create", "make",
    "build", "give", "list",
}
_MAX_WORDS = 4


def _passes_guardrails(raw: str, cleaned: str) -> bool:
    if not cleaned:
        return False
    if "?" in (raw or ""):
        return False
    words = cleaned.split()
    if len(words) > _MAX_WORDS:
        return False
    return not any(w in _GUARD_KEYWORDS for w in words)


# ---------------------------------------------------------------------------
# 5. Intent categories & vocabulary
# ---------------------------------------------------------------------------

FALLBACK_INTENTS: dict[str, dict] = {
    "greeting": {
        "phrases": {
            "hi", "hello", "hey", "helo", "hii", "hiya", "howdy", "yo", "sup",
            "wassup", "whatsup", "namaste", "namaskar", "hola", "greetings", "hai",
        },
        "responses": [
            "Hello! How can I help you today?",
            "Hi there! What can I do for you?",
            "Hey! Ready whenever you are.",
        ],
    },
    "morning": {
        "phrases": {"good morning", "gm", "morning", "gd morning"},
        "responses": [
            "Good morning! How can I help you today?",
            "Good morning! What are we working on?",
        ],
    },
    "afternoon": {
        "phrases": {"good afternoon", "afternoon", "gd afternoon"},
        "responses": [
            "Good afternoon! How can I assist you?",
        ],
    },
    "evening": {
        "phrases": {"good evening", "evening", "gd evening"},
        "responses": [
            "Good evening! How can I help you tonight?",
        ],
    },
    "thanks": {
        "phrases": {
            "thanks", "thank you", "thx", "ty", "tysm", "thank u", "thankyou",
            "thanks a lot", "thank you so much", "much appreciated",
            "appreciate it", "cheers", "dhanyabad", "dhanyawad",
        },
        "responses": [
            "You're welcome! Let me know if you need anything else.",
            "Happy to help!",
            "Anytime! Feel free to ask if anything else comes up.",
        ],
    },
    "goodbye": {
        "phrases": {
            "bye", "goodbye", "good bye", "cya", "see ya", "see you",
            "take care", "good night", "goodnight", "gn", "later", "peace",
        },
        "responses": [
            "Goodbye! Have a great day!",
            "Take care! Reach out anytime.",
            "See you later!",
        ],
    },
    "acknowledgment": {
        "phrases": {
            "ok", "okay", "k", "kk", "alright", "got it", "cool", "nice",
            "great", "awesome", "perfect", "sounds good", "noted", "sure",
            "fine", "understood",
        },
        "responses": [
            "Got it! Let me know if you have another question.",
            "Sounds good. I'm right here if you need anything else.",
        ],
    },
    "how_are_you": {
        "phrases": {
            "how are you", "how r u", "how are u", "hows it going",
            "how is it going", "you good", "u good",
        },
        "responses": [
            "I'm running smoothly! How can I help you today?",
            "Doing great, thank you! What can I assist you with?",
        ],
    },
}

# Pre-built flat phrase -> intent lookup (O(1) exact match).
PHRASE_TO_INTENT: dict[str, str] = {
    phrase: intent
    for intent, spec in FALLBACK_INTENTS.items()
    for phrase in spec["phrases"]
}

_FUZZY_CUTOFF = 0.84
_FUZZY_MIN_LEN = 3


# ---------------------------------------------------------------------------
# 6. Two-pass matching
# ---------------------------------------------------------------------------

def match_short_fallback(prompt: str) -> str | None:
    """Return a canned response for small talk, else None (use normal pipeline)."""
    raw = prompt if isinstance(prompt, str) else ""
    cleaned = normalize_prompt(raw)
    if not _passes_guardrails(raw, cleaned):
        return None

    # Pass 1: O(1) exact lookup
    intent = PHRASE_TO_INTENT.get(cleaned)

    # Pass 2: fuzzy typo recovery (skip very short strings to avoid false hits)
    if intent is None and len(cleaned) >= _FUZZY_MIN_LEN:
        match = difflib.get_close_matches(
            cleaned, PHRASE_TO_INTENT.keys(), n=1, cutoff=_FUZZY_CUTOFF
        )
        if match:
            intent = PHRASE_TO_INTENT[match[0]]

    if intent is None:
        return None
    return random.choice(FALLBACK_INTENTS[intent]["responses"])


# ---------------------------------------------------------------------------
# 7. Streaming wrapper
# ---------------------------------------------------------------------------

def stream_fallback_response(
    response_text: str, word_delay: float = 0.015
) -> Generator[str, None, None]:
    """Yield the response word-by-word (spaces preserved) with a subtle delay
    so the UI renders smooth typing motion instead of an abrupt snap."""
    words = (response_text or "").split(" ")
    for i, word in enumerate(words):
        yield word if i == 0 else " " + word
        time.sleep(word_delay)


