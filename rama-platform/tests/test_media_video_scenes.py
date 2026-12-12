from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from rama_server.v5 import media


def test_scene_sampling_spreads_frames_across_detected_changes():
    assert media._sample_scene_times([0.5, 1.0, 2.0, 3.5], 3) == [
        0.5, 2.0, 3.5,
    ]
    assert media._sample_scene_times([0.5, 1.0], 1) == [1.0]


def test_video_extraction_uses_scene_changes_and_reports_strategy(monkeypatch):
    monkeypatch.setattr(media, "_engine_status", lambda **_kwargs: {
        "video_frames": True,
        "ffmpeg": "ffmpeg",
        "ffprobe": "ffprobe",
    })
    seek_times = []

    def fake_run(command, **_kwargs):
        if command[0] == "ffprobe":
            metadata = {
                "format": {"duration": "4"},
                "streams": [{"codec_type": "video"}],
            }
            return SimpleNamespace(
                returncode=0, stdout=json.dumps(metadata).encode(),
                stderr=b"",
            )
        if "-f" in command and "null" in command:
            return SimpleNamespace(
                returncode=0,
                stdout=b"",
                stderr=(b"pts_time:0.500 pts_time:1.500 pts_time:3.500"),
            )
        timestamp = command[command.index("-ss") + 1]
        seek_times.append(float(timestamp))
        Path(command[-1]).write_bytes(b"jpeg-frame")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(media.subprocess, "run", fake_run)

    result = media.extract_video_frames(b"video", "clip.mp4", frame_count=2)

    assert result["status"] == "ok"
    assert result["sampling_strategy"] == "scene_changes"
    assert result["scene_timestamps_s"] == [0.5, 1.5, 3.5]
    assert seek_times == [0.5, 3.5]


def test_scene_detection_timeout_reports_uniform_fallback(monkeypatch, tmp_path):
    def timeout(*_args, **_kwargs):
        raise media.subprocess.TimeoutExpired("ffmpeg", 120)

    monkeypatch.setattr(media.subprocess, "run", timeout)

    times, note = media._detect_video_scene_times("ffmpeg", tmp_path / "clip.mp4")

    assert times == []
    assert note == "Scene detection timed out; used even frame sampling."
