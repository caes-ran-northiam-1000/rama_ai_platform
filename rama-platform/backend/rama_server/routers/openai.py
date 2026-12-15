"""OpenAI-compatible API (/v1). Authenticate with a scoped API key: `Authorization: Bearer rk_...`.

Legacy reused browser session tokens as bearer credentials; keys here are hashed, scoped, expirable
and revocable. Optional extension field `rama: {collection_ids: [...]}` turns on grounded answers.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from ..llm.base import BackendError, ChatMessage, GenParams
from ..rag.pipeline import AnswerRequest
from ..security import Principal, require_scope
from .. import quotas

router = APIRouter(prefix="/v1", tags=["openai"])
chat_dep = require_scope("chat")


class OAIMessage(BaseModel):
    role: str = Field(pattern=r"^(system|user|assistant|tool|developer)$")
    content: str | list[dict[str, Any]] | None = None

    def text(self) -> str:
        if isinstance(self.content, list):
            return "\n".join(str(p.get("text", "")) for p in self.content if p.get("type") in {"text", "input_text"})
        return self.content or ""


class RamaExt(BaseModel):
    collection_ids: list[str] | None = None
    use_knowledge: bool = True
    depth: str = "auto"


class ChatCompletionBody(BaseModel):
    model: str = Field(default="rama", max_length=200)
    messages: list[OAIMessage] = Field(min_length=1, max_length=500)
    stream: bool = False
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    max_completion_tokens: int | None = Field(default=None, ge=1, le=32768)
    stop: str | list[str] | None = None
    seed: int | None = None
    rama: RamaExt | None = None


class EmbeddingsBody(BaseModel):
    model: str = Field(default="rama-embed", max_length=200)
    input: str | list[str]


class SpeechBody(BaseModel):
    model: str = Field(default="tts-1", max_length=200)
    input: str = Field(min_length=1, max_length=20000)
    voice: str = Field(default="alloy", max_length=80)
    response_format: str = Field(default="auto", pattern=r"^(auto|mp3|opus|aac|flac|wav|pcm)$")
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    profile_id: str | None = Field(default=None, max_length=80)


class ImageGenerationBody(BaseModel):
    model: str = Field(default="gpt-image-1", max_length=200)
    prompt: str = Field(min_length=1, max_length=20000)
    n: int = Field(default=1, ge=1, le=4)
    size: str = Field(default="1024x1024", pattern=r"^(256x256|512x512|1024x1024|1536x1024|1024x1536)$")
    profile_id: str | None = Field(default=None, max_length=80)


def _supports_media_operation(backend: Any, operation: str) -> bool:
    """Only expose media routes for adapters with a real native implementation."""
    return (
        getattr(backend, "name", "") in {"openai", "gemini"}
        and callable(getattr(backend, operation, None))
    )


def _check_media_rate_limit(request: Request, user_id: str) -> None:
    settings = request.app.state.settings
    if not request.app.state.limiter.check(
        f"v1:{user_id}", settings.api_rate_per_minute
    ):
        raise HTTPException(429, "Rate limit exceeded.")


def _media_profile(request: Request, user_id: str, profile_id: str | None):
    """Resolve the caller's default profile and enforce ownership before routing."""
    profiles = request.app.state.platform.list_profiles()
    if profile_id is None:
        default = next((profile for profile in profiles
                        if str(profile.get("owner_id")) == user_id
                        and profile.get("is_default")), None)
        if default is not None:
            profile_id = str(default["profile_id"])
    if profile_id is not None:
        owned = any(
            str(profile.get("profile_id")) == profile_id
            and str(profile.get("owner_id")) == user_id
            for profile in profiles
        )
        if not owned:
            raise HTTPException(404, "Model profile not found.")
        if not request.app.state.models.profile_loaded(profile_id):
            raise HTTPException(409, "Selected model profile is not warm yet.")
    return request.app.state.models.route_profile(profile_id)


def _params(body: ChatCompletionBody) -> dict:
    stop = [body.stop] if isinstance(body.stop, str) else (body.stop or None)
    return {"temperature": body.temperature, "top_p": body.top_p,
            "max_new_tokens": body.max_completion_tokens or body.max_tokens, "stop": stop, "seed": body.seed}


def _chunk(cid: str, model: str, delta: dict, finish: str | None = None, extra: dict | None = None) -> bytes:
    payload = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
               "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if extra:
        payload["rama"] = extra
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


@router.get("/models")
def list_models(request: Request, p: Principal = Depends(chat_dep)) -> dict:
    st = request.app.state.models.status()
    data = [{"id": "rama", "object": "model", "owned_by": "rama", "backend": st.get("backend"),
             "served_model": st.get("model")}]
    if st.get("embeddings"):
        data.append({"id": "rama-embed", "object": "model", "owned_by": "rama"})
    return {"object": "list", "data": data}


@router.post("/chat/completions")
async def chat_completions(body: ChatCompletionBody, request: Request, p: Principal = Depends(chat_dep)):
    s = request.app.state.settings
    if not request.app.state.limiter.check(f"v1:{p.user_id}", s.api_rate_per_minute):
        raise HTTPException(429, "Rate limit exceeded.")
    models, pipeline = request.app.state.models, request.app.state.pipeline
    cid = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    model_name = str(models.status().get("model") or body.model)
    cancel = threading.Event()
    grounded = body.rama is not None and body.rama.use_knowledge
    started = time.time()

    _q = quotas.quota_check(request.app.state.settings, getattr(p, "user_id", None) or "")
    if p is not None and not _q["allowed"]:
        raise HTTPException(429, {"detail": "Daily token quota exceeded.",
                                  "quota": {"used": _q["used"], "budget": _q["budget"],
                                            "reset_at": _q["reset_at"]}})

    if grounded:
        from .chat import visible_collection_ids
        last_user = next((m for m in reversed(body.messages) if m.role == "user"), None)
        if last_user is None:
            raise HTTPException(400, "A user message is required.")
        idx = len(body.messages) - 1 - body.messages[::-1].index(last_user)
        history = [{"role": m.role, "content": m.text()} for m in body.messages[:idx] if m.role in {"user", "assistant"}]
        areq = AnswerRequest(question=last_user.text(), user_id=getattr(p, "user_id", None), history=history, depth=body.rama.depth,
                             collection_ids=visible_collection_ids(request, p, body.rama.collection_ids),
                             generation={k: v for k, v in _params(body).items() if v is not None})

        async def token_source():
            async for ev in pipeline.run(areq, cancel):
                yield ev
    else:
        msgs = [ChatMessage("system" if m.role == "developer" else m.role, m.text())
                for m in body.messages if m.role in {"system", "developer", "user", "assistant"}]
        params = GenParams.from_mapping({k: v for k, v in _params(body).items() if v is not None},
                                        (request.app.state.settings.raw.get("generation") or {}))

        async def token_source():
            parts = []
            try:
                _gw = getattr(request.app.state, "v5_gateway", None)
                _stream_src = _gw.stream(msgs, params, cancel) if _gw is not None else models.stream(msgs, params, cancel)
                async for t in _stream_src:
                    parts.append(t)
                    yield {"type": "token", "text": t}
            except BackendError as exc:
                yield {"type": "error", "error": str(exc)}
            yield {"type": "done", "answer": "".join(parts), "error": None}

    def record(final: dict) -> None:
        try:
            request.app.state.platform.record_metric(
                user_id=p.user_id, kind="v1.chat", model=model_name, latency_ms=(time.time() - started) * 1000,
                stage_ms=json.dumps(final.get("timings") or {}, default=str) if final.get("timings") else None,
                completion_tokens=len(str(final.get("answer", "")).split()), error=final.get("error"))
        except Exception:
            pass

    if body.stream:
        async def gen():
            yield _chunk(cid, model_name, {"role": "assistant", "content": ""})
            final: dict = {}
            sources: list = []
            try:
                async for ev in token_source():
                    if ev["type"] == "token":
                        yield _chunk(cid, model_name, {"content": ev["text"]})
                    elif ev["type"] == "sources":
                        sources = ev["records"]
                    elif ev["type"] == "error":
                        yield f"data: {json.dumps({'error': {'message': ev['error'], 'type': 'backend_error'}})}\n\n".encode()
                    elif ev["type"] == "done":
                        final = ev
                    if await request.is_disconnected():
                        cancel.set()
                        return
            finally:
                cancel.set()
            extra = {"sources": sources, "citations": final.get("citations")} if grounded else None
            yield _chunk(cid, model_name, {}, "stop", extra)
            yield b"data: [DONE]\n\n"
            record(final)
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    final, sources, error = {}, [], None
    async for ev in token_source():
        if ev["type"] == "done":
            final = ev
        elif ev["type"] == "sources":
            sources = ev["records"]
        elif ev["type"] == "error":
            error = ev["error"]
    record(final)
    if error and not final.get("answer"):
        raise HTTPException(502, error)
    answer = str(final.get("answer", ""))
    prompt_words = sum(len(m.text().split()) for m in body.messages)
    out: dict[str, Any] = {
        "id": cid, "object": "chat.completion", "created": int(time.time()), "model": model_name,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": prompt_words, "completion_tokens": len(answer.split()),
                  "total_tokens": prompt_words + len(answer.split()), "approximate": True},
    }
    if grounded:
        out["rama"] = {"sources": sources, "citations": final.get("citations"), "follow_ups": final.get("follow_ups")}
    return out


@router.post("/audio/transcriptions")
async def audio_transcriptions(
    request: Request,
    file: UploadFile = File(...),
    model: str = Form(default="whisper-1"),
    language: str | None = Form(default=None),
    profile_id: str | None = Form(default=None),
    p: Principal = Depends(chat_dep),
) -> dict:
    """Transcribe an uploaded audio file using the selected provider profile."""
    _check_media_rate_limit(request, p.user_id)
    payload = await file.read()
    if not payload:
        raise HTTPException(400, "Audio file is empty.")
    if len(payload) > request.app.state.settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, "Audio file exceeds the configured upload limit.")
    async with _media_profile(request, p.user_id, profile_id):
        backend = request.app.state.models.current_backend
        transcribe = getattr(backend, "transcribe_audio", None)
        if not _supports_media_operation(backend, "transcribe_audio"):
            raise HTTPException(501, "The selected model provider does not support audio transcription.")
        try:
            return await transcribe(
                payload, filename=file.filename or "audio.wav",
                media_type=file.content_type or "application/octet-stream",
                model=model, language=language)
        except BackendError as exc:
            raise HTTPException(502, str(exc)) from None


@router.post("/audio/speech")
async def audio_speech(
    body: SpeechBody, request: Request,
    p: Principal = Depends(chat_dep),
) -> Response:
    """Synthesize speech with an audio-capable selected provider profile."""
    _check_media_rate_limit(request, p.user_id)
    async with _media_profile(request, p.user_id, body.profile_id):
        backend = request.app.state.models.current_backend
        synthesize = getattr(backend, "synthesize_speech", None)
        if not _supports_media_operation(backend, "synthesize_speech"):
            raise HTTPException(501, "The selected model provider does not support speech synthesis.")
        try:
            audio, media_type = await synthesize(
                body.input, model=body.model, voice=body.voice,
                response_format=body.response_format, speed=body.speed)
        except BackendError as exc:
            raise HTTPException(502, str(exc)) from None
    return Response(content=audio, media_type=media_type,
                    headers={"Cache-Control": "no-store"})


@router.post("/images/generations")
async def image_generations(
    body: ImageGenerationBody, request: Request,
    p: Principal = Depends(chat_dep),
) -> dict:
    """Generate images with an image-capable selected provider profile."""
    _check_media_rate_limit(request, p.user_id)
    async with _media_profile(request, p.user_id, body.profile_id):
        backend = request.app.state.models.current_backend
        generate = getattr(backend, "generate_image", None)
        if not _supports_media_operation(backend, "generate_image"):
            raise HTTPException(501, "The selected model provider does not support image generation.")
        try:
            return await generate(
                body.prompt, model=body.model, size=body.size, n=body.n)
        except BackendError as exc:
            raise HTTPException(502, str(exc)) from None



@router.post("/embeddings")
async def embeddings(body: EmbeddingsBody, request: Request, p: Principal = Depends(chat_dep)) -> dict:
    texts = [body.input] if isinstance(body.input, str) else body.input
    if not texts or len(texts) > 256 or any(len(t) > 32000 for t in texts):
        raise HTTPException(400, "input must be 1-256 strings of at most 32k characters.")
    try:
        _gw = getattr(request.app.state, "v5_gateway", None)
        vecs = await (_gw.embed(texts) if _gw is not None
                      else request.app.state.models.embed(texts))
    except BackendError as exc:
        raise HTTPException(502, str(exc)) from None
    if vecs is None:
        raise HTTPException(409, "No embedding backend is active.")
    return {"object": "list", "model": body.model,
            "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vecs)],
            "usage": {"prompt_tokens": sum(len(t.split()) for t in texts), "total_tokens": sum(len(t.split()) for t in texts)}}
