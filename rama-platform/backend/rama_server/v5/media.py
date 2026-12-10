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
- STT: ``whisper-cli`` (whisper.cpp) + ``ffmpeg`` to normalize to 16 kHz
  mono WAV. Model path resolved from settings/env
  (``RAMA_WHISPER_MODEL``) with a small search list; no model → unavailable.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_AUDIO_SECONDS = 600
TESSERACT_TIMEOUT = 60
WHISPER_TIMEOUT = 300

_EXT_OCR = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif"}
_EXT_AUDIO = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus",
              ".flac", ".webm", ".mp4", ".mov"}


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


def _engine_status() -> dict[str, Any]:
    whisper = (_which("whisper-cli") or _which("whisper.cpp")
               or _which("whisper"))
    ffmpeg = _which("ffmpeg")
    tesseract = _which("tesseract")
    return {"ocr": bool(tesseract), "stt": bool(whisper and ffmpeg),
            "whisper_cli": whisper, "ffmpeg": ffmpeg,
            "tesseract": tesseract}


def engines() -> dict[str, Any]:
    """Public capability probe for the UI (no secrets, just availability)."""
    st = _engine_status()
    return {"ocr_available": st["ocr"], "stt_available": st["stt"],
            "location": "local", "engines": {
                "ocr": "tesseract" if st["ocr"] else None,
                "stt": "whisper.cpp" if st["stt"] else None}}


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
    st = _engine_status()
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
    if not st["stt"]:
        return {"status": "unavailable",
                "error": "No local STT engine (whisper.cpp + ffmpeg) is installed.",
                "location": "local"}
    model = _whisper_model()
    if not model:
        return {"status": "unavailable",
                "error": "No whisper.cpp model found (set RAMA_WHISPER_MODEL).",
                "location": "local"}
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / f"in{ext}"
        wav = Path(td) / "out.wav"
        src.write_bytes(data)
        try:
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
