"""Grounded local media smoke checks with explicit dependency skips."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from rama_server.v5.media import _engine_status, _whisper_model, transcribe_audio


FIXTURES = Path(__file__).parent / "fixtures" / "multimodal"


def test_local_whisper_transcribes_grounded_speech_fixture():
    if not _engine_status()["stt"]:
        pytest.skip("whisper.cpp or ffmpeg is unavailable")
    if not _whisper_model():
        pytest.skip("no local whisper.cpp model is configured")

    expected = json.loads((FIXTURES / "expected.json").read_text())[
        "speech-grounded.wav"]["canonical_expected_transcript"]
    audio_path = FIXTURES / "speech-grounded.wav"
    result = transcribe_audio(audio_path.read_bytes(), audio_path.name)

    assert result["status"] == "ok", result
    assert result["location"] == "local"
    assert result["persisted"] is False
    assert result["text"] == expected
