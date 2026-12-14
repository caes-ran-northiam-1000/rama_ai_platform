"""Model backend contract used by the API layer.

Every backend streams text chunks asynchronously and may optionally embed.
Blocking engines (llama.cpp, Transformers, rama_slm engines) run on worker
threads and are cancelled through a ``threading.Event``.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import asdict, dataclass, field
from typing import Any
from collections.abc import AsyncIterator, Callable, Iterator


@dataclass
class TextPart:
    type: str
    text: str


@dataclass
class ImagePart:
    type: str
    media_type: str
    data: str
    attachment_id: str | None = None
    width: int | None = None
    height: int | None = None
    token_estimate: int = 768


@dataclass
class AudioPart:
    type: str
    media_type: str
    data: str
    transcript: str | None = None
    attachment_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class VideoPart:
    type: str
    media_type: str
    data: str | None = None
    frames: list[ImagePart] = field(default_factory=list)
    transcript: str | None = None
    attachment_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class DocumentPart:
    type: str
    media_type: str
    filename: str
    text: str
    attachment_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    data: str | None = None


@dataclass
class ChartPart:
    type: str
    data: dict[str, Any]
    alt_text: str = ""
    attachment_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


ContentPart = TextPart | ImagePart | AudioPart | VideoPart | DocumentPart | ChartPart


@dataclass
class ChatMessage:
    role: str      # system | user | assistant
    content: str | list[ContentPart]


def message_text(message: ChatMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    return "".join(
        part.text if isinstance(part, (TextPart, DocumentPart))
        else part.transcript if isinstance(part, (AudioPart, VideoPart)) and part.transcript
        else part.alt_text if isinstance(part, ChartPart)
        else ""
        for part in message.content
    )


def message_images(message: ChatMessage) -> list[ImagePart]:
    if isinstance(message.content, str):
        return []
    return [part for part in message.content if isinstance(part, ImagePart)]


def has_images(message: ChatMessage) -> bool:
    return bool(message_images(message))


def serialize_message(message: ChatMessage) -> dict[str, Any]:
    if isinstance(message.content, str):
        return {"role": message.role, "content": message.content}
    return {"role": message.role, "content": [
        asdict(part) for part in message.content]}


def _require_adapter_parts(message: ChatMessage, adapter: str,
                           supported: tuple[type, ...]) -> None:
    if isinstance(message.content, str):
        return
    unsupported = sorted({
        part.type for part in message.content
        if not isinstance(part, supported)
    })
    if unsupported:
        names = ", ".join(unsupported)
        raise BackendError(
            f"{adapter} adapter cannot encode {names}; extract or route those "
            "modalities before calling the language model.")


def openai_content(message: ChatMessage) -> str | list[dict[str, Any]]:
    if isinstance(message.content, str):
        return message.content
    _require_adapter_parts(message, "OpenAI-compatible", (TextPart, ImagePart, AudioPart))
    parts: list[dict[str, Any]] = []
    for part in message.content:
        if isinstance(part, TextPart):
            parts.append({"type": "text", "text": part.text})
        elif isinstance(part, ImagePart):
            parts.append({"type": "image_url", "image_url": {
                "url": f"data:{part.media_type};base64,{part.data}"}})
        elif isinstance(part, AudioPart):
            if part.media_type in {"audio/wav", "audio/x-wav"}:
                audio_format = "wav"
            elif part.media_type in {"audio/mpeg", "audio/mp3"}:
                audio_format = "mp3"
            else:
                raise BackendError(
                    f"OpenAI-compatible audio input does not support {part.media_type!r}; use WAV or MP3.")
            parts.append({"type": "input_audio", "input_audio": {
                "data": part.data, "format": audio_format}})
    return parts


def anthropic_content(message: ChatMessage) -> str | list[dict[str, Any]]:
    if isinstance(message.content, str):
        return message.content
    _require_adapter_parts(message, "Anthropic", (TextPart, ImagePart, DocumentPart))
    parts: list[dict[str, Any]] = []
    for part in message.content:
        if isinstance(part, TextPart):
            parts.append({"type": "text", "text": part.text})
        elif isinstance(part, ImagePart):
            parts.append({"type": "image", "source": {
                "type": "base64", "media_type": part.media_type, "data": part.data}})
        elif isinstance(part, DocumentPart):
            if part.media_type != "application/pdf" or not part.data:
                raise BackendError("Anthropic adapter accepts native PDF attachments only.")
            parts.append({"type": "document", "source": {
                "type": "base64", "media_type": part.media_type, "data": part.data}})
    return parts


def gemini_content(message: ChatMessage) -> list[dict[str, Any]]:
    if isinstance(message.content, str):
        return [{"text": message.content}]
    _require_adapter_parts(message, "Gemini", (TextPart, ImagePart, AudioPart, VideoPart, DocumentPart))
    parts: list[dict[str, Any]] = []
    for part in message.content:
        if isinstance(part, TextPart):
            parts.append({"text": part.text})
        elif isinstance(part, ImagePart):
            parts.append({"inline_data": {"mime_type": part.media_type, "data": part.data}})
        elif isinstance(part, AudioPart):
            if not part.media_type.startswith("audio/") or not part.data:
                raise BackendError("Gemini audio input requires audio/* media type and base64 data.")
            parts.append({"inline_data": {
                "mime_type": part.media_type, "data": part.data}})
        elif isinstance(part, VideoPart):
            if part.data:
                if not part.media_type.startswith("video/"):
                    raise BackendError("Gemini video input requires a video/* media type.")
                parts.append({"inline_data": {
                    "mime_type": part.media_type, "data": part.data}})
            elif part.frames:
                parts.extend({"inline_data": {
                    "mime_type": frame.media_type, "data": frame.data}}
                    for frame in part.frames)
            elif part.transcript:
                parts.append({"text": part.transcript})
            else:
                raise BackendError("Gemini video input requires video data, sampled frames, or a transcript.")
        elif isinstance(part, DocumentPart):
            if part.media_type != "application/pdf" or not part.data:
                raise BackendError("Gemini adapter accepts native PDF attachments only.")
            parts.append({"inline_data": {
                "mime_type": part.media_type, "data": part.data}})
    return parts


@dataclass
class GenParams:
    max_new_tokens: int = 32768
    temperature: float = 0.7
    top_p: float = 0.9
    top_k: int = 40
    repetition_penalty: float = 1.0
    context_length: int = 8192
    stop: list[str] = field(default_factory=list)
    seed: int | None = None

    @classmethod
    def from_mapping(cls, data: dict[str, Any] | None, defaults: dict[str, Any] | None = None) -> GenParams:
        merged = {**(defaults or {}), **{k: v for k, v in (data or {}).items() if v is not None}}
        p = cls()
        for key in ("max_new_tokens", "top_k", "context_length", "seed"):
            if merged.get(key) is not None:
                setattr(p, key, int(merged[key]))
        for key in ("temperature", "top_p", "repetition_penalty"):
            if merged.get(key) is not None:
                setattr(p, key, float(merged[key]))
        p.max_new_tokens = max(1, min(p.max_new_tokens, 32768))
        p.temperature = max(0.0, min(p.temperature, 2.0))
        p.top_p = max(0.0, min(p.top_p, 1.0))
        p.top_k = max(0, min(p.top_k, 1000))
        if isinstance(merged.get("stop"), list):
            p.stop = [str(s)[:50] for s in merged["stop"][:8]]
        return p


class BackendError(RuntimeError):
    pass


class ModelBackend:
    name = "base"
    supports_embeddings = False

    @property
    def is_local(self) -> bool:
        """True iff inference happens on this host (no network egress).

        Fail-safe default False: unknown/custom backends are treated as
        remote by the V5 provider gateway's locality rules.
        """
        return False

    def info(self) -> dict[str, Any]:
        return {"backend": self.name, "model": None, "loaded": False}

    async def health(self) -> dict[str, Any]:
        return {"ok": True}

    def stream(self, messages: list[ChatMessage], params: GenParams,
               cancel: threading.Event) -> AsyncIterator[str]:
        raise NotImplementedError

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise BackendError(f"{self.name} backend does not provide embeddings.")

    async def close(self) -> None:
        return None


def render_chat_template(messages: list[ChatMessage]) -> str:
    """Neutral ChatML transcript for engines that only accept a raw prompt."""
    for message in messages:
        _require_adapter_parts(message, "text-only prompt", (TextPart,))
    parts = [f"<|im_start|>{m.role}\n{message_text(m)}<|im_end|>" for m in messages]
    parts.append("<|im_start|>assistant\n")
    return "\n".join(parts)


async def iterate_in_thread(factory: Callable[[], Iterator[str]], cancel: threading.Event) -> AsyncIterator[str]:
    """Bridge a blocking token iterator into an async generator."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    def push(item: tuple[str, Any]) -> None:
        # unbounded + non-blocking: the worker never deadlocks if the client leaves
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:  # event loop already closed
            cancel.set()

    def worker() -> None:
        try:
            for chunk in factory():
                if cancel.is_set():
                    break
                push(("tok", chunk))
        except Exception as exc:  # surfaced to the caller
            push(("err", exc))
        finally:
            push(("end", None))

    thread = threading.Thread(target=worker, daemon=True, name="model-stream")
    thread.start()
    finished = False
    try:
        while True:
            kind, value = await queue.get()
            if kind == "tok":
                yield value
            elif kind == "err":
                raise BackendError(str(value)) from value
            else:
                finished = True
                break
    finally:
        if not finished:
            cancel.set()
