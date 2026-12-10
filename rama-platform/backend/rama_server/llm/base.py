"""Model backend contract used by the API layer.

Every backend streams text chunks asynchronously and may optionally embed.
Blocking engines (llama.cpp, Transformers, rama_slm engines) run on worker
threads and are cancelled through a ``threading.Event``.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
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


ContentPart = TextPart | ImagePart


@dataclass
class ChatMessage:
    role: str      # system | user | assistant
    content: str | list[ContentPart]


def message_text(message: ChatMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    return "".join(part.text for part in message.content if isinstance(part, TextPart))


def message_images(message: ChatMessage) -> list[ImagePart]:
    if isinstance(message.content, str):
        return []
    return [part for part in message.content if isinstance(part, ImagePart)]


def has_images(message: ChatMessage) -> bool:
    return bool(message_images(message))


def serialize_message(message: ChatMessage) -> dict[str, Any]:
    if isinstance(message.content, str):
        return {"role": message.role, "content": message.content}
    return {"role": message.role, "content": [part.__dict__.copy() for part in message.content]}


def openai_content(message: ChatMessage) -> str | list[dict[str, Any]]:
    if isinstance(message.content, str):
        return message.content
    parts: list[dict[str, Any]] = []
    for part in message.content:
        if isinstance(part, TextPart):
            parts.append({"type": "text", "text": part.text})
        elif isinstance(part, ImagePart):
            parts.append({"type": "image_url", "image_url": {
                "url": f"data:{part.media_type};base64,{part.data}"}})
    return parts


def anthropic_content(message: ChatMessage) -> str | list[dict[str, Any]]:
    if isinstance(message.content, str):
        return message.content
    parts: list[dict[str, Any]] = []
    for part in message.content:
        if isinstance(part, TextPart):
            parts.append({"type": "text", "text": part.text})
        elif isinstance(part, ImagePart):
            parts.append({"type": "image", "source": {
                "type": "base64", "media_type": part.media_type, "data": part.data}})
    return parts


def gemini_content(message: ChatMessage) -> list[dict[str, Any]]:
    if isinstance(message.content, str):
        return [{"text": message.content}]
    parts: list[dict[str, Any]] = []
    for part in message.content:
        if isinstance(part, TextPart):
            parts.append({"text": part.text})
        elif isinstance(part, ImagePart):
            parts.append({"inline_data": {"mime_type": part.media_type, "data": part.data}})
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
