"""Grounded local media smoke checks with explicit dependency skips."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from rama_server.v5.media import (_engine_status, _whisper_model,
                                  transcribe_audio)
from conftest import register


FIXTURES = Path(__file__).parent / "fixtures" / "multimodal"


def test_stt_availability_requires_engine_and_model(monkeypatch):
    import rama_server.v5.media as media

    tools = {"whisper-cli": "/usr/bin/whisper-cli",
             "ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe",
             "tesseract": "/usr/bin/tesseract"}
    monkeypatch.setattr(media, "_which", lambda name: tools.get(name))
    monkeypatch.setattr(media, "_whisper_model", lambda: None)

    status = media._engine_status()
    assert status["stt_engine"] is True
    assert status["stt_model"] is False
    assert status["stt"] is False
    assert media.engines()["stt_available"] is False
    unavailable = media.transcribe_audio(b"audio", "test.wav")
    assert unavailable["status"] == "unavailable"
    assert "model found" in unavailable["error"]


def test_transcription_rejects_audio_over_duration_limit(monkeypatch):
    import subprocess
    import rama_server.v5.media as media

    tools = {"whisper-cli": "/usr/bin/whisper-cli",
             "ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe"}
    monkeypatch.setattr(media, "_which", lambda name: tools.get(name))
    monkeypatch.setattr(media, "_whisper_model", lambda: "/models/whisper.bin")
    calls = []

    def run(args, **_kwargs):
        calls.append(args[0])
        return subprocess.CompletedProcess(args, 0, stdout=b"601.0\n", stderr=b"")

    monkeypatch.setattr(media.subprocess, "run", run)
    result = media.transcribe_audio(b"audio", "long.wav")
    assert result["status"] == "error"
    assert "exceeds 10 minutes" in result["error"]
    assert calls == ["/usr/bin/ffprobe"]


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
    assert re.findall(r"\w+", result["text"].casefold()) == re.findall(
        r"\w+", expected.casefold())
    assert result["segments"]
    assert all(
        segment["start"] >= 0 and segment["end"] >= segment["start"]
        for segment in result["segments"]
    )


def test_authenticated_video_route_returns_timestamped_keyframes(
        client, monkeypatch):
    from rama_server.v5.media import _engine_status
    if not _engine_status()["video_frames"]:
        pytest.skip("ffmpeg or ffprobe is unavailable")

    user = register(client, "videoacceptance")
    video = FIXTURES / "clip.mp4"
    response = user.req(
        "POST", "/api/media/video-frames",
        files={"file": (video.name, video.read_bytes(), "video/mp4")},
        data={"frame_count": "2"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "ok", result
    assert result["location"] == "local"
    assert result["persisted"] is False
    assert result["has_audio"] is False
    frames = result["frames"]
    assert len(frames) == 2
    times = [frame["timestamp_s"] for frame in frames]
    assert times == sorted(times) and all(0 < t < result["duration_s"] for t in times)
    import base64
    images = []
    for frame in frames:
        encoded = base64.b64decode(frame["data"], validate=True)
        assert frame["mime_type"] == "image/jpeg"
        assert encoded.startswith(b"\xff\xd8")
        images.append({key: frame[key] for key in ("name", "mime_type", "data")})

    # Prove sampled frames continue through the normal local vision route.
    class Vision:
        calls = 0

        async def analyze(self, image, mime_type, question):
            assert image.startswith(b"\xff\xd8")
            assert mime_type == "image/jpeg"
            assert question == "Summarize this clip"
            self.calls += 1
            return f"Scene description {self.calls}."

    vision = Vision()
    monkeypatch.setattr(client.app.state.vision_manager, "snapshot",
                        lambda: {"state": "ready"})
    monkeypatch.setattr(client.app.state.vision_manager, "run", vision.analyze)
    client.app.state.settings.vision_helper_model_id = "smol-local-helper"
    response = user.req("POST", "/api/chat/stream", json={
        "question": "Summarize this clip", "save": False,
        "image_attachments": images,
    })
    assert response.status_code == 200, response.text
    assert vision.calls == len(images)


def test_video_route_rejects_invalid_frame_count(client):
    user = register(client, "videoframecount")
    response = user.req(
        "POST", "/api/media/video-frames",
        files={"file": ("clip.mp4", b"video", "video/mp4")},
        data={"frame_count": "many"})
    assert response.status_code == 422


def test_video_route_preserves_timestamped_audio_transcript(client, monkeypatch):
    import rama_server.v5.media as media

    monkeypatch.setattr(media, "extract_video_frames", lambda *_args: {
        "status": "ok", "has_audio": True, "frames": [],
    })
    segments = [{"start": 0.25, "end": 1.5, "text": "spoken words"}]
    monkeypatch.setattr(media, "transcribe_audio", lambda *_args: {
        "status": "ok", "text": "spoken words", "segments": segments,
    })

    user = register(client, "videotranscriptsegments")
    response = user.req(
        "POST", "/api/media/video-frames",
        files={"file": ("clip.mp4", b"video", "video/mp4")},
        data={"frame_count": "2"})

    assert response.status_code == 200
    result = response.json()
    assert result["audio_transcript"] == "spoken words"
    assert result["audio_transcript_segments"] == segments
