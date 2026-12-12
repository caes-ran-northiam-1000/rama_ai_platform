"""Deterministic attachment routing shared by preflight and chat execution."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ..llm.capabilities import model_adapter_supports
from ..llm.vision_routing import select_image_path
from ..rag.parsers import SUPPORTED_EXTENSIONS
from . import media


def _modality(filename: str, media_type: str) -> str:
    mime = (media_type or "").split(";", 1)[0].strip().lower()
    suffix = Path(filename or "").suffix.lower()
    if mime.startswith("image/") or suffix in media._EXT_OCR:
        return "image"
    if mime.startswith("audio/") or suffix in media._EXT_AUDIO:
        return "audio"
    if mime.startswith("video/") or suffix in media._EXT_VIDEO:
        return "video"
    return "document" if suffix in SUPPORTED_EXTENSIONS else "unknown"


def _image_route(model: dict[str, Any], vision: dict[str, Any],
                 helper_available: bool, engines: dict[str, Any]) -> dict[str, Any]:
    route = select_image_path(model, [{}], vision, helper_available)
    if route.path == "native":
        return {
            "status": "ready",
            "step": {"stage": "vision", "engine": "selected model",
                     "reason": route.reason},
            "reason": None,
            "alternatives": [],
        }
    if route.path == "helper":
        return {
            "status": "degraded",
            "step": {"stage": "vision", "engine": "local vision helper",
                     "reason": route.reason},
            "reason": "The selected chat model will receive the helper's description, not the image.",
            "alternatives": ["Choose a model with native vision"],
        }
    if engines.get("ocr_available"):
        return {
            "status": "degraded",
            "step": {"stage": "vision", "engine": "local OCR",
                     "reason": "Only visible text can be extracted; visual reasoning is unavailable."},
            "reason": "This route can read image text but cannot interpret the full image.",
            "alternatives": ["Enable a local vision helper", "Choose a model with native vision"],
        }
    return {
        "status": "blocked",
        "step": None,
        "reason": "No native vision model, local vision helper, or OCR engine is available.",
        "alternatives": ["Choose a model with native vision"],
    }


def resolve_attachment_route(
    *,
    filename: str,
    media_type: str,
    size_bytes: int,
    model: dict[str, Any],
    vision: dict[str, Any],
    helper_available: bool,
    engines: dict[str, Any],
) -> dict[str, Any]:
    """Return a stable, secret-free route plan for an attachment.

    The route id fingerprints the input metadata and chosen route. Execution
    recomputes it before accepting a client preflight plan.
    """
    safe_name = Path((filename or "attachment").replace("\\", "/")).name[:255]
    media_type = (media_type or "application/octet-stream")[:150]
    size_bytes = max(0, int(size_bytes))
    modality = _modality(safe_name, media_type)
    steps: list[dict[str, str]] = []
    reasons: list[str] = []
    alternatives: list[str] = []
    status = "ready"
    limit = media.MAX_UPLOAD_BYTES

    if size_bytes > limit:
        status = "blocked"
        reasons.append(f"File exceeds the {limit // (1024 * 1024)} MB processing limit.")
        alternatives.append("Choose a smaller file")
    elif modality == "image":
        result = _image_route(model, vision, helper_available, engines)
        status = result["status"]
        if result["step"]:
            steps.append(result["step"])
        if result["reason"]:
            reasons.append(result["reason"])
        alternatives.extend(result["alternatives"])
    elif modality == "audio":
        if engines.get("stt_available"):
            steps.append({"stage": "transcribe", "engine": "local whisper.cpp",
                          "reason": "Audio is transcribed locally with timestamps."})
        else:
            status = "blocked"
            reasons.append("Local speech recognition is unavailable.")
            alternatives.append("Use browser dictation or attach a transcript")
    elif modality == "video":
        if not engines.get("video_frames_available"):
            status = "blocked"
            reasons.append("Local video decoding requires ffmpeg and ffprobe.")
            alternatives.append("Extract and attach a few keyframes")
        else:
            steps.append({"stage": "sample frames", "engine": "local ffmpeg",
                          "reason": "Scene-aware keyframes are sampled locally."})
            image = _image_route(model, vision, helper_available, engines)
            if image["step"]:
                steps.append(image["step"])
            if image["status"] == "blocked":
                status = "blocked"
            elif image["status"] == "degraded":
                status = "degraded"
            if image["reason"]:
                reasons.append(image["reason"])
            alternatives.extend(image["alternatives"])
            if not engines.get("stt_available"):
                status = "degraded" if status == "ready" else status
                reasons.append("Speech in the clip cannot be transcribed locally.")
    elif modality == "document":
        if Path(safe_name).suffix.lower() not in SUPPORTED_EXTENSIONS:
            status = "blocked"
            reasons.append("This document format has no local text parser.")
            alternatives.append("Export the file as PDF, DOCX, XLSX, CSV, or text")
        else:
            suffix = Path(safe_name).suffix.lower()
            steps.append({"stage": "extract content", "engine": "local document parser",
                          "reason": "Text and supported structure are extracted locally."})
            if suffix == ".pdf":
                if model_adapter_supports(model, "document-in"):
                    steps.append({"stage": "analyze pages", "engine": "selected model",
                                  "reason": "The selected provider supports native PDF input."})
                else:
                    image = _image_route(model, vision, helper_available, engines)
                    if image["step"]:
                        steps.append(image["step"])
                    if image["status"] != "ready":
                        status = "degraded"
                        reasons.append("PDF text is available, but full-page visual analysis is not.")
                        alternatives.extend(image["alternatives"])
    else:
        status = "degraded"
        reasons.append("The original can be retained, but this format has no verified analysis route.")
        alternatives.append("Convert the file to a supported text or document format")

    route_key = {
        "name": safe_name,
        "media_type": media_type,
        "size_bytes": size_bytes,
        "modality": modality,
        "status": status,
        "steps": steps,
        "backend": str(model.get("backend") or ""),
        "model": str(model.get("model") or ""),
    }
    plan_id = hashlib.sha256(
        json.dumps(route_key, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:24]
    route_label = " → ".join(step["engine"] for step in steps) or "No analysis route"
    return {
        "plan_id": plan_id,
        "filename": safe_name,
        "media_type": media_type,
        "size_bytes": size_bytes,
        "modality": modality,
        "status": status,
        "label": route_label,
        "steps": steps,
        "reasons": reasons,
        "alternatives": list(dict.fromkeys(alternatives)),
        "max_bytes": limit,
    }
