"""Bounded, owner-scoped background work for attachment previews."""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from typing import Any


_JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.RLock()
_JOB_TTL_SECONDS = 2 * 60 * 60
_MAX_RETAINED_JOBS = 256
_MAX_ACTIVE_PER_USER = 2
_MAX_ACTIVE_TOTAL = 4


class VideoJobNotFound(ValueError):
    """The job does not exist or belongs to another account."""


class VideoJobLimit(ValueError):
    """The account already has its maximum number of active analyses."""


def create_video_job(user_id: str, attachment_id: str) -> str:
    now = time.time()
    with _LOCK:
        for job_id, job in list(_JOBS.items()):
            if now - float(job.get("created_at", now)) > _JOB_TTL_SECONDS:
                _JOBS.pop(job_id, None)
        active = sum(1 for job in _JOBS.values()
                     if job["user_id"] == user_id
                     and job["status"] in {"queued", "running"})
        active_total = sum(1 for job in _JOBS.values()
                           if job["status"] in {"queued", "running"})
        if active >= _MAX_ACTIVE_PER_USER or active_total >= _MAX_ACTIVE_TOTAL:
            raise VideoJobLimit("Wait for an active video analysis to finish first.")
        if len(_JOBS) >= _MAX_RETAINED_JOBS:
            finished = sorted(
                ((float(job.get("created_at", now)), job_id)
                 for job_id, job in _JOBS.items()
                 if job["status"] not in {"queued", "running"}),
            )
            for _, old_job_id in finished[:len(_JOBS) - _MAX_RETAINED_JOBS + 1]:
                _JOBS.pop(old_job_id, None)
        job_id = f"vjob_{uuid.uuid4().hex}"
        _JOBS[job_id] = {
            "job_id": job_id,
            "user_id": user_id,
            "attachment_id": attachment_id,
            "status": "queued",
            "progress": 0.0,
            "created_at": now,
        }
        return job_id


def video_job(user_id: str, job_id: str) -> dict[str, Any]:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job or job["user_id"] != user_id:
            raise VideoJobNotFound("Video analysis job not found.")
        return {key: value for key, value in job.items()
                if key not in {"user_id", "attachment_id", "created_at"}}


def cancel_video_job(user_id: str, job_id: str) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job or job["user_id"] != user_id:
            raise VideoJobNotFound("Video analysis job not found.")
        if job["status"] in {"queued", "running"}:
            job["status"] = "cancelled"
            job["progress"] = None


def _update(job_id: str, **changes: Any) -> bool:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job or job["status"] == "cancelled":
            return False
        job.update(changes)
        return True


def _is_cancelled(job_id: str) -> bool:
    with _LOCK:
        job = _JOBS.get(job_id)
        return not job or job["status"] == "cancelled"


async def run_video_analysis(accounts: Any, user_id: str,
                             attachment_id: str, job_id: str) -> None:
    """Extract a small bounded set of frames and an optional transcript."""
    if not _update(job_id, status="running", progress=0.02):
        return
    try:
        from .chat_attachments import ChatAttachmentStore
        from .media import extract_video_frames, transcribe_audio

        store = ChatAttachmentStore(accounts)
        attachment, data = await asyncio.to_thread(store.read, user_id, attachment_id)
        if _is_cancelled(job_id):
            return
        frames_result = await asyncio.to_thread(
            extract_video_frames, data, attachment["name"], 4)
        if frames_result.get("status") != "ok" or not frames_result.get("frames"):
            raise RuntimeError(str(frames_result.get("error") or "No video frames could be extracted."))
        _update(job_id, progress=0.7)

        transcript = ""
        segments: list[dict[str, Any]] = []
        if frames_result.get("has_audio"):
            audio_result = await asyncio.to_thread(transcribe_audio, data, attachment["name"])
            if audio_result.get("status") == "ok":
                transcript = str(audio_result.get("text") or "")[:50_000]
                raw_segments = audio_result.get("segments")
                if isinstance(raw_segments, list):
                    segments = [item for item in raw_segments if isinstance(item, dict)][:10_000]

        if _is_cancelled(job_id):
            return
        result = {
            "status": "ok",
            "duration_s": frames_result.get("duration_s", 0),
            "scene_timestamps_s": frames_result.get("scene_timestamps_s", []),
            "frames": frames_result.get("frames", [])[:4],
            "audio_transcript": transcript,
            "audio_transcript_segments": segments,
        }
        _update(job_id, status="succeeded", progress=1.0, result=result)
    except Exception as exc:
        _update(job_id, status="failed", progress=None,
                error=str(exc)[:1000] or "Video analysis failed.")
