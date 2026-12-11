"""Media extraction endpoints — OCR (item 5) and speech-to-text (item 6).

Owner decisions (GRACE_PLAN_MINI Part 2b):
- Local-first processing; external APIs only on explicit per-request opt-in
  (no external vision/STT provider is configured — ``location`` is always
  reported honestly as ``local`` or the request fails closed).
- Ephemeral by default: uploaded bytes are processed in memory/temp files
  and never persisted unless the caller explicitly saves the result.
- Honest unavailable states: when no local engine binary/model exists the
  endpoint returns ``status: "unavailable"`` with the reason — never a fake
  success.

Engines:
- OCR: ``tesseract`` CLI (if on PATH) → text + engine name + sha256 of the
  uploaded bytes (content hash = provenance anchor, same domain as intake).
- STT: ``whisper-cli`` (whisper.cpp), ``ffprobe`` for duration validation,
  and ``ffmpeg`` to normalize to 16 kHz mono WAV. Model path resolved from settings/env
  (``RAMA_WHISPER_MODEL``) with a small search list; no model → unavailable.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_DOCUMENT_TEXT_CHARS = 100_000
MAX_AUDIO_SECONDS = 600
MAX_VIDEO_SECONDS = 600
VIDEO_FRAME_COUNT = 4
TESSERACT_TIMEOUT = 60
WHISPER_TIMEOUT = 300

_EXT_OCR = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif"}
_EXT_AUDIO = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus",
              ".flac", ".webm", ".mp4", ".mov"}
_EXT_VIDEO = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_BIN_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin")


def _which(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for d in _BIN_DIRS:
        cand = Path(d) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _engine_status(*, include_stt_model: bool = True) -> dict[str, Any]:
    whisper = (_which("whisper-cli") or _which("whisper.cpp")
               or _which("whisper"))
    ffmpeg = _which("ffmpeg")
    ffprobe = _which("ffprobe")
    tesseract = _which("tesseract")
    stt_engine = bool(whisper and ffmpeg and ffprobe)
    whisper_model = _whisper_model() if include_stt_model and stt_engine else None
    stt_model = bool(whisper_model)
    return {"ocr": bool(tesseract), "stt_engine": stt_engine,
            "stt_model": stt_model, "stt": stt_engine and stt_model,
            "whisper_model": whisper_model,
            "video_frames": bool(ffmpeg and ffprobe),
            "whisper_cli": whisper, "ffmpeg": ffmpeg,
            "ffprobe": ffprobe,
            "tesseract": tesseract}


def engines() -> dict[str, Any]:
    """Public capability probe for the UI (no secrets, just availability)."""
    st = _engine_status()
    return {"ocr_available": st["ocr"], "stt_available": st["stt"],
            "video_frames_available": st["video_frames"],
            "location": "local", "engines": {
                "ocr": "tesseract" if st["ocr"] else None,
                "stt": "whisper.cpp" if st["stt"] else None,
                "video": "ffmpeg-keyframes" if st["video_frames"] else None}}


def extract_document_text(data: bytes, filename: str) -> dict[str, Any]:
    """Extract bounded text from supported documents without persisting input."""
    from ..rag.parsers import ParseError, parse_file

    if len(data) > MAX_UPLOAD_BYTES:
        return {"status": "error", "error": "Document exceeds 25 MB limit."}
    safe_name = Path((filename or "document").replace("\\", "/")).name[:255]
    try:
        with tempfile.TemporaryDirectory(prefix="rama-document-") as raw_dir:
            path = Path(raw_dir) / f"upload{Path(safe_name).suffix.lower()}"
            path.write_bytes(data)
            kind, sections = parse_file(path, safe_name)
    except ParseError as exc:
        message = str(exc)
        status = "unavailable" if (
            "optional dependency" in message.lower()
            or "requires the optional" in message.lower()
        ) else "error"
        return {"status": status, "error": message, "location": "local"}
    except OSError:
        return {"status": "error",
                "error": "The uploaded document could not be staged for parsing."}

    content = "\n\n".join(
        (f"[Page {section['page']}]\n" if section.get("page") else "")
        + str(section.get("text") or "")
        for section in sections
    ).strip()
    if not content:
        return {"status": "error", "error": "The document contains no extractable text."}
    truncated = len(content) > MAX_DOCUMENT_TEXT_CHARS
    return {
        "status": "ok",
        "filename": safe_name,
        "kind": kind,
        "text": content[:MAX_DOCUMENT_TEXT_CHARS],
        "sections": len(sections),
        "truncated": truncated,
        "location": "local",
        "persisted": False,
    }


def extract_video_frames(data: bytes, filename: str,
                         frame_count: int = VIDEO_FRAME_COUNT
                         ) -> dict[str, Any]:
    """Sample timestamped video frames locally for the existing vision route.

    The operation is bounded by upload size, duration, frame count, per-frame
    size, and subprocess timeouts. Video/audio bytes are only held in a
    temporary directory; returned frames are small JPEGs for chat's normal
    native-image or local-helper routing.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        return {"status": "error", "error": "Video exceeds 25 MB limit."}
    ext = Path(filename or "").suffix.lower() or ".mp4"
    if ext not in _EXT_VIDEO:
        return {"status": "error", "error": f"Unsupported video type: {ext}"}
    st = _engine_status(include_stt_model=False)
    if not st["video_frames"]:
        return {"status": "unavailable",
                "error": "Local video decoding requires ffmpeg and ffprobe.",
                "location": "local"}
    frame_count = max(1, min(int(frame_count), VIDEO_FRAME_COUNT))
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / f"input{ext}"
        src.write_bytes(data)
        try:
            probe = subprocess.run(
                [st["ffprobe"], "-v", "error", "-show_entries",
                 "format=duration:stream=codec_type,width,height", "-of", "json",
                 str(src)], capture_output=True, timeout=15)
            if probe.returncode != 0:
                return {"status": "error", "error": "Video metadata could not be read."}
            metadata = json.loads(probe.stdout.decode("utf-8", "replace"))
            duration = float((metadata.get("format") or {}).get("duration") or 0)
            streams = metadata.get("streams") or []
            video_stream = next((s for s in streams
                                 if s.get("codec_type") == "video"), None)
            if video_stream is None or duration <= 0:
                return {"status": "error", "error": "The file has no readable video stream."}
            if duration > MAX_VIDEO_SECONDS:
                return {"status": "error", "error": "Video duration exceeds 10 minutes."}
            has_audio = any(s.get("codec_type") == "audio" for s in streams)
            safe_name = Path((filename or "video.mp4").replace("\\", "/")).name[:180]
            frames: list[dict[str, Any]] = []
            # Probe from the beginning first: short clips and sparse keyframes
            # can make evenly spaced seeks land between decodable frames.
            probe_times = sorted({
                duration * index / (frame_count * 2)
                for index in range(1, frame_count * 2)
            })
            seen_timestamps: set[float] = set()
            for index, timestamp in enumerate(probe_times):
                output = Path(td) / f"frame-{index:02d}.jpg"
                rendered = subprocess.run(
                    [st["ffmpeg"], "-hide_banner", "-loglevel", "error",
                     "-ss", f"{timestamp:.3f}", "-i", str(src),
                     "-map", "0:v:0", "-an", "-sn", "-dn", "-frames:v", "1",
                     "-vf", "scale=w='min(768,iw)':h=-2", "-q:v", "5",
                     "-threads", "1", str(output)],
                    capture_output=True, timeout=30)
                if rendered.returncode != 0 or not output.is_file():
                    continue
                frame = output.read_bytes()
                if not frame or len(frame) > 1_000_000:
                    continue
                timestamp_label = round(timestamp, 2)
                if timestamp_label in seen_timestamps:
                    continue
                seen_timestamps.add(timestamp_label)
                frames.append({
                    "name": f"{safe_name} · frame {len(frames) + 1} · {timestamp_label:.2f}s",
                    "timestamp_s": timestamp_label,
                    "mime_type": "image/jpeg",
                    "data": base64.b64encode(frame).decode("ascii"),
                })
                if len(frames) == frame_count:
                    break
            frames.sort(key=lambda frame: frame["timestamp_s"])
            frames = frames[:frame_count]
            if not frames:
                return {"status": "error", "error": "No video frames could be extracted."}
            return {"status": "ok", "filename": safe_name,
                    "duration_s": round(duration, 2), "has_audio": has_audio,
                    "frames": frames, "location": "local",
                    "persisted": False}
        except (subprocess.TimeoutExpired, ValueError, TypeError):
            return {"status": "error", "error": "Video metadata or frame extraction failed."}


def _whisper_model() -> str | None:
    for cand in (os.environ.get("RAMA_WHISPER_MODEL"),
                 os.environ.get("WHISPER_MODEL"),
                 str(Path.home() / ".cache" / "whisper.cpp" / "ggml-base.en.bin"),
                 str(Path.home() / "models" / "ggml-base.en.bin"),
                 str(Path.home() / ".cache" / "whisper" / "ggml-base.en.bin")):
        if cand and Path(cand).is_file():
            return cand
    # repo-root models/ dir (backend cwd is rama-platform/backend → root is
    # two levels up); also cwd-relative for other launch modes
    root_models = [Path.cwd() / "models",
                   Path.cwd().parent / "models",
                   Path.cwd().parent.parent / "models"]
    for d in root_models:
        if d.is_dir():
            hits = sorted(d.glob("ggml-*.bin"))
            if hits:
                return str(hits[0])
    # common whisper.cpp model dir
    for d in (Path.home() / ".cache" / "whisper.cpp",
              Path.home() / "models", Path("models")):
        if d.is_dir():
            hits = sorted(d.glob("ggml-*.bin"))
            if hits:
                return str(hits[0])
    return None


def ocr_image(data: bytes, filename: str) -> dict[str, Any]:
    """Tesseract OCR on uploaded image bytes. Ephemeral: temp file only."""
    if len(data) > MAX_UPLOAD_BYTES:
        return {"status": "error", "error": "Image exceeds 25 MB limit."}
    ext = Path(filename or "").suffix.lower() or ".png"
    if ext not in _EXT_OCR:
        return {"status": "error", "error": f"Unsupported image type: {ext}"}
    st = _engine_status(include_stt_model=False)
    if not st["ocr"]:
        return {"status": "unavailable",
                "error": "No local OCR engine (tesseract) is installed.",
                "location": "local"}
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        proc = subprocess.run(
            [st["tesseract"], tmp_path, "stdout", "--psm", "6"],
            capture_output=True, timeout=TESSERACT_TIMEOUT)
        text = proc.stdout.decode("utf-8", "replace").strip()
        if proc.returncode != 0:
            return {"status": "error",
                    "error": proc.stderr.decode("utf-8", "replace")[:300] or "OCR failed."}
        # tesseract TSV gives per-word confidence; use stdout text + a
        # coarse confidence from tsv if available
        conf = None
        try:
            tsv = subprocess.run(
                [st["tesseract"], tmp_path, "stdout", "tsv"],
                capture_output=True, timeout=TESSERACT_TIMEOUT)
            confs = [float(line.split("\t")[10]) for line in
                     tsv.stdout.decode("utf-8", "replace").splitlines()[1:]
                     if len(line.split("\t")) > 10
                     and line.split("\t")[10].strip().isdigit()
                     and float(line.split("\t")[10]) >= 0]
            if confs:
                conf = round(sum(confs) / len(confs), 1)
        except Exception:
            pass
        return {"status": "ok", "text": text[:50000],
                "engine": "tesseract", "location": "local",
                "confidence": conf,
                "content_hash": _sha256(data),
                "persisted": False,
                "chars": len(text)}
    except subprocess.TimeoutExpired:
        return {"status": "error", "error": "OCR timed out."}
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def transcribe_audio(data: bytes, filename: str) -> dict[str, Any]:
    """whisper.cpp STT on uploaded audio bytes via ffmpeg→16kHz mono WAV."""
    if len(data) > MAX_UPLOAD_BYTES:
        return {"status": "error", "error": "Audio exceeds 25 MB limit."}
    ext = Path(filename or "").suffix.lower() or ".wav"
    if ext not in _EXT_AUDIO:
        return {"status": "error", "error": f"Unsupported audio type: {ext}"}
    st = _engine_status()
    if not st["stt_engine"]:
        return {"status": "unavailable",
                "error": "Local STT requires whisper.cpp, ffmpeg, and ffprobe.",
                "location": "local"}
    model = st["whisper_model"]
    if not model:
        return {"status": "unavailable",
                "error": "No whisper.cpp model found (set RAMA_WHISPER_MODEL).",
                "location": "local"}
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / f"in{ext}"
        wav = Path(td) / "out.wav"
        src.write_bytes(data)
        try:
            probe = subprocess.run(
                [st["ffprobe"], "-v", "error", "-show_entries",
                 "format=duration", "-of", "default=noprint_wrappers=1:nokey=1",
                 str(src)], capture_output=True, timeout=15)
            if probe.returncode != 0:
                return {"status": "error",
                        "error": "ffprobe could not read the audio duration."}
            try:
                duration = float(probe.stdout.decode("ascii", "replace").strip())
            except ValueError:
                return {"status": "error",
                        "error": "Audio duration metadata is invalid."}
            if not math.isfinite(duration) or duration <= 0:
                return {"status": "error",
                        "error": "Audio duration metadata is invalid."}
            if duration > MAX_AUDIO_SECONDS:
                return {"status": "error",
                        "error": "Audio duration exceeds 10 minutes."}
            conv = subprocess.run(
                [st["ffmpeg"], "-y", "-i", str(src), "-ar", "16000", "-ac", "1",
                 "-t", str(MAX_AUDIO_SECONDS), str(wav)],
                capture_output=True, timeout=120)
            if conv.returncode != 0 or not wav.exists():
                return {"status": "error",
                        "error": "ffmpeg could not decode the audio."}
            proc = subprocess.run(
                [st["whisper_cli"], "-m", model, "-f", str(wav),
                 "-nt", "-np"],
                capture_output=True, timeout=WHISPER_TIMEOUT)
            text = proc.stdout.decode("utf-8", "replace").strip()
            if proc.returncode != 0 or not text:
                return {"status": "error",
                        "error": "Transcription produced no text."}
            return {"status": "ok", "text": text[:50000],
                    "engine": "whisper.cpp", "location": "local",
                    "model": Path(model).name,
                    "content_hash": _sha256(data),
                    "persisted": False,
                    "chars": len(text)}
        except subprocess.TimeoutExpired:
            return {"status": "error", "error": "Transcription timed out."}
