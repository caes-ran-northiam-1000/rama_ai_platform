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
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import warnings
from pathlib import Path
from typing import Any

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_DOCUMENT_TEXT_CHARS = 100_000
MAX_AUDIO_SECONDS = 600
MAX_VIDEO_SECONDS = 600
VIDEO_FRAME_COUNT = 4
MAX_IMAGE_PIXELS = 25_000_000
MAX_MODEL_IMAGE_BYTES = 4 * 1024 * 1024
TESSERACT_TIMEOUT = 60
WHISPER_TIMEOUT = 300

_EXT_OCR = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif",
            ".heic", ".heif"}
_IMAGE_MIME_BY_FORMAT = {
    "PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp",
}
_IMAGE_EXTENSION_BY_MIME = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
    "image/gif": ".gif", "image/tiff": ".tiff", "image/bmp": ".bmp",
    "image/heic": ".heic", "image/heif": ".heif",
}
_HEIC_EXTENSIONS = {".heic", ".heif"}
_EXT_AUDIO = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus",
              ".flac", ".webm", ".mp4", ".mov"}
_EXT_VIDEO = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}
_SCENE_TIMESTAMP = re.compile(r"pts_time:([+-]?\d+(?:\.\d+)?)")
_SRT_TIMECODE = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}[,.]\d{3})\s+-->\s+"
    r"(?P<end>\d{2}:\d{2}:\d{2}[,.]\d{3})")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_ocr_tsv(tsv: str) -> tuple[float | None, list[dict[str, Any]], int, int]:
    reader = csv.DictReader(io.StringIO(tsv), delimiter="\t")
    rows = list(reader)
    page = next((row for row in rows if row.get("level") == "1"), {})
    try:
        image_width = max(0, int(page.get("width", "0")))
        image_height = max(0, int(page.get("height", "0")))
    except (TypeError, ValueError):
        image_width = image_height = 0

    confidence_values: list[float] = []
    regions: list[dict[str, Any]] = []
    if image_width and image_height:
        for row in rows:
            if row.get("level") != "5":
                continue
            text = (row.get("text") or "").strip()
            try:
                left = int(row["left"])
                top = int(row["top"])
                width = int(row["width"])
                height = int(row["height"])
                confidence = float(row["conf"])
            except (KeyError, TypeError, ValueError):
                continue
            if not text or width <= 0 or height <= 0 or confidence < 0:
                continue
            left = min(max(0, left), image_width)
            top = min(max(0, top), image_height)
            width = min(width, image_width - left)
            height = min(height, image_height - top)
            if width <= 0 or height <= 0:
                continue
            confidence_values.append(confidence)
            regions.append({
                "text": text,
                "x": round(left / image_width, 6),
                "y": round(top / image_height, 6),
                "width": round(width / image_width, 6),
                "height": round(height / image_height, 6),
                "confidence": round(confidence, 1),
            })
            if len(regions) >= 1000:
                break
    confidence = round(sum(confidence_values) / len(confidence_values), 1) if confidence_values else None
    return confidence, regions, image_width, image_height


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


def normalize_image_for_model(data: bytes, filename: str,
                              media_type: str) -> dict[str, Any]:
    """Validate raster bounds and convert non-native formats to bounded JPEG."""
    if len(data) > MAX_UPLOAD_BYTES:
        return {"status": "error", "error": "Image exceeds 25 MB limit."}
    safe_name = Path((filename or "image").replace("\\", "/")).name
    ext = Path(safe_name).suffix.lower()
    declared_type = (media_type or "").split(";", 1)[0].strip().lower()
    if declared_type and declared_type != "application/octet-stream" \
            and not declared_type.startswith("image/"):
        return {"status": "error", "error": "Uploaded content type is not an image."}
    if ext not in _EXT_OCR:
        ext = _IMAGE_EXTENSION_BY_MIME.get(declared_type, "")
    if ext not in _EXT_OCR:
        return {"status": "error", "error": f"Unsupported image type: {ext or 'unknown'}"}
    try:
        from PIL import Image, ImageOps
        if ext in _HEIC_EXTENSIONS:
            from pillow_heif import register_heif_opener
            register_heif_opener()
    except ImportError as exc:
        return {"status": "unavailable",
                "error": f"Image decoding dependency is missing: {exc.name}."}

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as source:
                width, height = source.size
                if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                    return {"status": "error",
                            "error": "Image exceeds the 25-megapixel processing limit."}
                source.seek(0)
                source.load()
                image_format = str(source.format or "").upper()
                frame_count = int(getattr(source, "n_frames", 1))
                if image_format in _IMAGE_MIME_BY_FORMAT and frame_count == 1:
                    return {"status": "ok", "data": data,
                            "mime_type": _IMAGE_MIME_BY_FORMAT[image_format],
                            "converted": False}
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((3072, 3072), Image.Resampling.LANCZOS)
                output = io.BytesIO()
                for quality in (85, 75, 65, 55):
                    output.seek(0)
                    output.truncate()
                    image.save(output, format="JPEG", quality=quality, optimize=True)
                    if output.tell() <= MAX_MODEL_IMAGE_BYTES:
                        break
                if output.tell() > MAX_MODEL_IMAGE_BYTES:
                    return {"status": "error",
                            "error": "Converted image exceeds the 4 MiB model input limit."}
                return {"status": "ok", "data": output.getvalue(),
                        "mime_type": "image/jpeg", "converted": True}
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError,
                Image.DecompressionBombWarning):
        return {"status": "error", "error": "Image could not be decoded safely."}


def render_pdf_pages_for_vision(data: bytes, filename: str,
                                    page_limit: int = 4) -> dict[str, Any]:
    """Render a few PDF pages for the normal image-capability/sidecar route."""
    if len(data) > MAX_UPLOAD_BYTES:
        return {"status": "error", "error": "Document exceeds 25 MB limit."}
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return {"status": "unavailable",
                    "error": "PDF page vision requires the optional 'pdf-ocr' extra."}

    safe_name = Path((filename or "document.pdf").replace("\\", "/")).name[:180]
    page_limit = max(1, min(int(page_limit), VIDEO_FRAME_COUNT))
    with tempfile.TemporaryDirectory(prefix="rama-pdf-vision-") as temp_dir:
        path = Path(temp_dir) / "document.pdf"
        path.write_bytes(data)
        try:
                document = pdfium.PdfDocument(str(path))
        except Exception:
                return {"status": "error", "error": "PDF pages could not be opened."}
        frames = []
        skipped_pages = 0
        try:
                page_count = len(document)
                for index in range(min(page_count, page_limit)):
                    page = document[index]
                    try:
                        width, height = page.get_size()
                        scale = min(1.5, 1600 / max(width, height))
                        image = page.render(scale=scale).to_pil().convert("RGB")
                        output = io.BytesIO()
                        image.save(output, format="JPEG", quality=78, optimize=True)
                        normalized = normalize_image_for_model(
                            output.getvalue(), "page.jpg", "image/jpeg")
                        if normalized["status"] != "ok":
                            skipped_pages += 1
                            continue
                        page_number = index + 1
                        frames.append({
                            "name": f"{safe_name} · page {page_number}",
                            "timestamp_s": None,
                            "mime_type": normalized["mime_type"],
                            "data": base64.b64encode(normalized["data"]).decode("ascii"),
                        })
                    except Exception:
                        skipped_pages += 1
                    finally:
                        page.close()
        finally:
                document.close()
    if not frames:
        return {"status": "error", "error": "No PDF pages could be rendered for vision."}
    return {"status": "ok", "frames": frames, "skipped_pages": skipped_pages,
                "location": "local", "persisted": False}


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


def _detect_video_scene_times(ffmpeg: str, source: Path) -> tuple[list[float], str | None]:
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-loglevel", "info",
             "-i", str(source), "-map", "0:v:0",
             "-vf", r"select=gt(scene\,0.3),showinfo",
             "-an", "-sn", "-dn", "-f", "null", "-"],
            capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        return [], "Scene detection timed out; used even frame sampling."
    except OSError:
        return [], "Scene detection could not start; used even frame sampling."
    if result.returncode != 0:
        return [], "Scene detection failed; used even frame sampling."
    times = []
    for match in _SCENE_TIMESTAMP.finditer(
            result.stderr.decode("utf-8", "replace")):
        try:
            timestamp = float(match.group(1))
        except ValueError:
            continue
        if math.isfinite(timestamp) and timestamp > 0:
            times.append(round(timestamp, 3))
    return sorted(set(times))[:2000], None


def _sample_scene_times(scene_times: list[float],
                        frame_count: int) -> list[float]:
    if len(scene_times) <= frame_count:
        return scene_times
    if frame_count == 1:
        return [scene_times[len(scene_times) // 2]]
    indexes = {
        round(index * (len(scene_times) - 1) / (frame_count - 1))
        for index in range(frame_count)
    }
    return [scene_times[index] for index in sorted(indexes)]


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
            scene_times, scene_note = _detect_video_scene_times(st["ffmpeg"], src)
            frames: list[dict[str, Any]] = []
            if scene_times:
                probe_times = _sample_scene_times(scene_times, frame_count)
            else:
                # Probe from the beginning first: short clips and sparse
                # keyframes can make even seeks land between decodable frames.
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
                    "scene_timestamps_s": scene_times[:100],
                    "sampling_strategy": ("scene_changes" if scene_times
                                          else "uniform"),
                    "scene_detection_note": scene_note,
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


def _srt_seconds(timecode: str) -> float:
    hours, minutes, seconds = timecode[:8].split(":")
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(
        timecode[-3:]) / 1000


def _parse_srt_segments(content: str) -> list[dict[str, Any]]:
    segments = []
    for block in re.split(r"\n\s*\n", content.strip()):
        lines = block.splitlines()
        timing_index = next(
            (index for index, line in enumerate(lines)
             if _SRT_TIMECODE.search(line)), None)
        if timing_index is None:
            continue
        timing = _SRT_TIMECODE.search(lines[timing_index])
        if timing is None:
            continue
        text = " ".join(line.strip() for line in lines[timing_index + 1:]
                        if line.strip())
        if not text:
            continue
        segments.append({
            "start": _srt_seconds(timing.group("start")),
            "end": _srt_seconds(timing.group("end")),
            "text": text[:2000],
        })
        if len(segments) >= 5000:
            break
    return segments


def ocr_image(data: bytes, filename: str) -> dict[str, Any]:
    """Tesseract OCR on uploaded image bytes. Ephemeral: temp file only."""
    if len(data) > MAX_UPLOAD_BYTES:
        return {"status": "error", "error": "Image exceeds 25 MB limit."}
    ext = Path(filename or "").suffix.lower() or ".png"
    if ext not in _EXT_OCR:
        return {"status": "error", "error": f"Unsupported image type: {ext}"}
    original_hash = _sha256(data)
    st = _engine_status(include_stt_model=False)
    if not st["ocr"]:
        return {"status": "unavailable",
                "error": "No local OCR engine (tesseract) is installed.",
                "location": "local"}
    if ext in _HEIC_EXTENSIONS:
        normalized = normalize_image_for_model(data, filename, "image/heic")
        if normalized["status"] != "ok":
            return {key: value for key, value in normalized.items() if key != "data"}
        data = normalized["data"]
        ext = ".jpg"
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
        # Tesseract TSV gives normalized word boxes for the annotation view.
        conf = None
        regions: list[dict[str, Any]] = []
        image_width = image_height = 0
        tsv = subprocess.run(
            [st["tesseract"], tmp_path, "stdout", "tsv"],
            capture_output=True, timeout=TESSERACT_TIMEOUT)
        if tsv.returncode == 0:
            conf, regions, image_width, image_height = _parse_ocr_tsv(
                tsv.stdout[:1_000_000].decode("utf-8", "replace"))
        return {"status": "ok", "text": text[:50000],
                "engine": "tesseract", "location": "local",
                "confidence": conf,
                "regions": regions,
                "image_width": image_width,
                "image_height": image_height,
                "content_hash": original_hash,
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
            output_base = Path(td) / "transcript"
            proc = subprocess.run(
                [st["whisper_cli"], "-m", model, "-f", str(wav),
                 "-osrt", "-of", str(output_base), "-np"],
                capture_output=True, timeout=WHISPER_TIMEOUT)
            srt_path = output_base.with_suffix(".srt")
            segments = _parse_srt_segments(
                srt_path.read_text(encoding="utf-8", errors="replace")
            ) if srt_path.is_file() else []
            text = ("\n".join(segment["text"] for segment in segments)
                    or proc.stdout.decode("utf-8", "replace").strip())
            if proc.returncode != 0 or not text:
                return {"status": "error",
                        "error": "Transcription produced no text."}
            return {"status": "ok", "text": text[:50000],
                    "segments": segments,
                    "engine": "whisper.cpp", "location": "local",
                    "model": Path(model).name,
                    "content_hash": _sha256(data),
                    "persisted": False,
                    "chars": len(text)}
        except subprocess.TimeoutExpired:
            return {"status": "error", "error": "Transcription timed out."}
