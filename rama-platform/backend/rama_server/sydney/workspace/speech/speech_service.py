"""Speech service contracts for Sydney.

Read-aloud and dictation should primarily run in the browser:

- `SpeechSynthesis` for text-to-speech.
- `SpeechRecognition` for dictation.

The backend should not require a cloud speech provider. If a local speech engine
is later added, it must remain opt-in and clearly labeled.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class SpeechPlan:
    text: str
    sentences: list[str]
    language: str
    rate: float

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "sentences": self.sentences,
            "language": self.language,
            "rate": self.rate,
        }


class SpeechService:
    def __init__(self, allowed_rates: tuple[float, ...] = (0.75, 1.0, 1.25)) -> None:
        self.allowed_rates = allowed_rates

    def plan_read_aloud(
        self,
        text: str,
        language: str = "en-US",
        rate: float = 1.0,
    ) -> SpeechPlan:
        if rate not in self.allowed_rates:
            raise ValueError("unsupported speech rate")
        clean = re.sub(r"\s+", " ", text or "").strip()
        sentences = [sentence.strip() for sentence in _SENTENCE_RE.split(clean) if sentence.strip()]
        return SpeechPlan(
            text=clean,
            sentences=sentences,
            language=language,
            rate=rate,
        )

    def dictation_supported(self, user_agent: str) -> bool:
        """Browser support is determined client-side; this is a conservative hint."""
        return bool(user_agent)
