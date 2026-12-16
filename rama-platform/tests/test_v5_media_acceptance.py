"""Grounded local media smoke checks with explicit dependency skips."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import pytest

from rama_server.v5.media import (_engine_status, _whisper_model,
                                  _parse_ocr_tsv, transcribe_audio)
from conftest import register


FIXTURES = Path(__file__).parent / "fixtures" / "multimodal"


def test_ocr_tsv_returns_normalized_regions_and_decimal_confidence():
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "1\t1\t0\t0\t0\t0\t0\t0\t100\t50\t-1\t\n"
        "5\t1\t1\t1\t1\t1\t90\t-2\t30\t12\t80.5\tRama\n"
        "5\t1\t1\t1\t1\t2\t10\t10\t0\t5\t99\tbad\n"
        "5\t1\t1\t1\t1\t3\t5\t5\t10\t10\t-1\tinvalid\n"
    )

    confidence, regions, image_width, image_height = _parse_ocr_tsv(tsv)

    assert (image_width, image_height) == (100, 50)
    assert confidence == 80.5
    assert regions == [{
        "text": "Rama",
        "x": 0.9,
        "y": 0.0,
        "width": 0.1,
        "height": 0.24,
        "confidence": 80.5,
    }]


def test_authenticated_image_routes_use_only_capable_selected_provider(client, monkeypatch):
    from contextlib import asynccontextmanager
    from rama_server.routers import openai

    calls = []

    class ImageProvider:
        name = "openai"

        async def generate_image(self, prompt, **kwargs):
            calls.append(("generate", prompt, kwargs))
            return {"data": [{"b64_json": "aGVsbG8=", "mime_type": "image/png"}]}

        async def edit_image(self, prompt, image, **kwargs):
            calls.append(("edit", prompt, image, kwargs))
            return {"data": [{"b64_json": "ZWRpdA==", "mime_type": "image/png"}]}

    backend = ImageProvider()
    monkeypatch.setattr(
        type(client.app.state.models),
        "current_backend",
        property(lambda _self: backend),
    )

    @asynccontextmanager
    async def selected_profile(_request, _user_id, profile_id):
        assert profile_id == "image-profile"
        yield None

    monkeypatch.setattr(openai, "_media_profile", selected_profile)
    user = register(client, "imageprovider")

    generated = user.req("POST", "/api/media/images/generations", json={
        "prompt": "A blue mountain",
        "profile_id": "image-profile",
    })
    edited = user.req(
        "POST", "/api/media/images/edits",
        files={"file": ("source.png", b"source-image", "image/png")},
        data={"prompt": "Make the sky orange", "profile_id": "image-profile"},
    )

    assert generated.status_code == 200, generated.text
    assert generated.json()["data"][0]["b64_json"] == "aGVsbG8="
    assert edited.status_code == 200, edited.text
    assert edited.json()["data"][0]["b64_json"] == "ZWRpdA=="
    assert calls[0][0:2] == ("generate", "A blue mountain")
    assert calls[1][0:3] == ("edit", "Make the sky orange", b"source-image")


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


def test_slow_transcription_does_not_block_health_requests(client, monkeypatch):
    import rama_server.v5.media as media

    user = register(client, "mediaeventloop")
    started = threading.Event()
    finish = threading.Event()

    def slow_transcription(*_args):
        started.set()
        assert finish.wait(timeout=3)
        return {"status": "ok", "text": "transcribed"}

    monkeypatch.setattr(media, "transcribe_audio", slow_transcription)
    upload_response = {}

    def upload():
        upload_response["response"] = client.post(
            "/api/media/transcribe",
            files={"file": ("speech.wav", b"audio", "audio/wav")},
            headers=user.h(),
            cookies={"rama_session": user.cookie},
        )

    worker = threading.Thread(target=upload)
    health_response = {}
    health_done = threading.Event()

    def probe_health():
        try:
            health_response["response"] = client.get("/api/health")
        finally:
            health_done.set()

    worker.start()
    health_worker = None
    try:
        assert started.wait(timeout=2)
        health_worker = threading.Thread(target=probe_health)
        health_worker.start()
        assert health_done.wait(timeout=2)
    finally:
        finish.set()
        worker.join(timeout=3)
        if health_worker is not None:
            health_worker.join(timeout=3)

    assert not worker.is_alive()
    assert upload_response["response"].status_code == 200
    assert health_response["response"].status_code == 200


def test_attachment_route_plan_endpoint(client):
    user = register(client, "routeplanner")
    response = user.req("POST", "/api/chat/route-plan", json={
        "filename": "oversized.pdf",
        "media_type": "application/pdf",
        "size_bytes": 26 * 1024 * 1024,
    })
    assert response.status_code == 200
    plan = response.json()
    assert plan["status"] == "blocked"
    assert plan["modality"] == "document"
    assert plan["plan_id"]
    assert plan["reasons"]


def test_chat_rejects_a_blocked_route_plan(client):
    user = register(client, "blockedroute")
    preflight = user.req("POST", "/api/chat/route-plan", json={
        "filename": "oversized.pdf",
        "media_type": "application/pdf",
        "size_bytes": 26 * 1024 * 1024,
    })
    assert preflight.status_code == 200
    response = user.req("POST", "/api/chat/stream", json={
        "question": "Review this",
        "save": False,
        "route_plans": [preflight.json()],
    })
    assert response.status_code == 422
