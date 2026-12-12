from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from rama_server.v5 import media


def test_srt_parser_returns_timestamped_segments():
    segments = media._parse_srt_segments(
        "1\n00:00:01,250 --> 00:00:02,500\nHello\nthere.\n\n"
        "2\n00:00:03.000 --> 00:00:04.125\nSecond line.\n"
    )

    assert segments == [
        {"start": 1.25, "end": 2.5, "text": "Hello there."},
        {"start": 3.0, "end": 4.125, "text": "Second line."},
    ]


def test_transcription_includes_local_timestamped_segments(monkeypatch):
    monkeypatch.setattr(media, "_engine_status", lambda: {
        "stt_engine": True,
        "whisper_model": "/models/whisper.bin",
        "whisper_cli": "whisper-cli",
        "ffmpeg": "ffmpeg",
        "ffprobe": "ffprobe",
    })

    def fake_run(command, **_kwargs):
        executable = command[0]
        if executable == "ffprobe":
            return SimpleNamespace(returncode=0, stdout=b"2.5", stderr=b"")
        if executable == "ffmpeg":
            Path(command[-1]).write_bytes(b"wav-data")
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        assert executable == "whisper-cli"
        output_base = Path(command[command.index("-of") + 1])
        output_base.with_suffix(".srt").write_text(
            "1\n00:00:00,000 --> 00:00:01,200\nRecognized speech.\n",
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(media.subprocess, "run", fake_run)

    result = media.transcribe_audio(b"original audio", "sample.wav")

    assert result["status"] == "ok"
    assert result["text"] == "Recognized speech."
    assert result["segments"] == [
        {"start": 0.0, "end": 1.2, "text": "Recognized speech."}
    ]
    assert result["content_hash"] == media._sha256(b"original audio")
