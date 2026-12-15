"""Concrete model backends.

- ``ollama``: local or remote Ollama daemon (HTTP).
- ``openai``: any OpenAI-compatible server (llama.cpp server, LM Studio, vLLM,
  text-generation-inference, hosted providers).
- ``llamacpp``: in-process GGUF via ``llama-cpp-python`` (optional extra).
- ``transformers``: in-process Hugging Face model (optional extra).
- ``rama``: adapter for any ``rama_slm.model.contracts.ModelEngine``.
- ``echo``: dependency-free development backend; deterministic, for tests.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import threading
from pathlib import Path
from typing import Any
from collections.abc import AsyncIterator
from urllib.parse import urlparse

import httpx

from .base import (BackendError, ModelBackend, iterate_in_thread,
                   render_chat_template, message_text, message_images, openai_content,
                   anthropic_content, gemini_content)


# ---------------------------------------------------------------------------
# URL policy for remote backends (SSRF guard)
# ---------------------------------------------------------------------------

def validate_backend_url(url: str, allowed_hosts: list[str]) -> str:
    """Only http(s) URLs whose host is explicitly allowlisted by the operator.

    ``allowed_hosts`` entries may be hostnames, IPs, CIDR ranges, or ``*``.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise BackendError("Backend URL must be http(s)://host[:port].")
    if parsed.username or parsed.password:
        raise BackendError("Credentials in backend URLs are not allowed; use the API key field.")
    host = parsed.hostname.lower()
    if "*" in allowed_hosts:
        return url.rstrip("/")
    if host in {h.lower() for h in allowed_hosts}:
        return url.rstrip("/")
    try:
        addrs = {ipaddress.ip_address(ai[4][0]) for ai in socket.getaddrinfo(host, None)}
    except (socket.gaierror, ValueError):
        addrs = set()
    for entry in allowed_hosts:
        try:
            net = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        if addrs and all(a in net for a in addrs):
            return url.rstrip("/")
    raise BackendError(f"Host '{host}' is not in server.allowed_model_hosts.")


# ---------------------------------------------------------------------------
# Echo (dev/test)
# ---------------------------------------------------------------------------

class EchoBackend(ModelBackend):
    """Deterministic backend for development and automated tests.

    It summarises supplied evidence records so the full RAG and citation path
    can be exercised without model weights.
    """
    name = "echo"
    supports_embeddings = True
    is_local = True

    def info(self) -> dict[str, Any]:
        return {"backend": self.name, "model": "rama-echo", "loaded": True,
                "note": "Development backend. Configure Ollama, an OpenAI-compatible server, or a GGUF model for real answers."}

    async def stream(self, messages, params, cancel) -> AsyncIterator[str]:
        system = "\n".join(message_text(m) for m in messages if m.role == "system")
        question = next((message_text(m) for m in reversed(messages) if m.role == "user"), "")
        ids = re.findall(r"\[(K\d+|F\d+|D\d+)\]", system)
        if ids:
            text = (f"Based on the supplied records, here is what they say about: {question.strip()[:200]}\n\n"
                    + "\n".join(f"- Evidence from record [{i}]." for i in dict.fromkeys(ids)))
        else:
            text = f"(echo backend) You asked: {question.strip()[:500]}"
        for word in re.findall(r"\S+\s*", text)[: params.max_new_tokens]:
            if cancel.is_set():
                break
            yield word

    async def embed(self, texts: list[str]) -> list[list[float]]:
        import hashlib
        out = []
        for t in texts:
            vec = [0.0] * 64
            for tok in re.findall(r"\w+", t.casefold()):
                h = int(hashlib.md5(tok.encode()).hexdigest(), 16)  # noqa: S324 - not security
                vec[h % 64] += 1.0
            norm = sum(v * v for v in vec) ** 0.5 or 1.0
            out.append([v / norm for v in vec])
        return out


# ---------------------------------------------------------------------------
# Ollama
# ---------------------------------------------------------------------------

class OllamaBackend(ModelBackend):
    name = "ollama"
    supports_embeddings = True

    @property
    def is_local(self) -> bool:
        """Ollama is local only when its HTTP endpoint is loopback."""
        host = (urlparse(self.base_url).hostname or "").lower()
        return host in {"localhost", "127.0.0.1", "::1", "::ffff:127.0.0.1"}

    def __init__(self, base_url: str, model: str, embedding_model: str | None = None,
                 timeout: float = 600, keep_alive: str | int | None = -1):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.embedding_model = embedding_model
        self.keep_alive = keep_alive
        self.client = httpx.AsyncClient(base_url=self.base_url, timeout=httpx.Timeout(timeout, connect=10))

    def info(self) -> dict[str, Any]:
        return {"backend": self.name, "model": self.model, "loaded": True, "base_url": self.base_url,
                "embedding_model": self.embedding_model}

    async def health(self) -> dict[str, Any]:
        try:
            r = await self.client.get("/api/tags")
            r.raise_for_status()
            names = [m.get("name") for m in r.json().get("models", [])]
            return {"ok": True, "models": names, "model_installed": self.model in names}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    async def warm(self) -> None:
        """Load the model into Ollama and keep it resident for this process."""
        try:
            response = await self.client.post("/api/generate", json={
                "model": self.model, "prompt": "", "stream": False,
                "keep_alive": self.keep_alive, "options": {"num_predict": 1},
            })
            if response.is_error:
                raise BackendError(f"Ollama warmup HTTP {response.status_code}: {response.text[:300]}")
        except httpx.HTTPError as exc:
            raise BackendError(f"Ollama warmup failed at {self.base_url}: {exc}") from exc

    async def stream(self, messages, params, cancel) -> AsyncIterator[str]:
        payload = {
            "model": self.model, "stream": True, "keep_alive": self.keep_alive,
            "messages": [{"role": m.role, "content": openai_content(m)} for m in messages],
            "options": {"temperature": params.temperature, "top_p": params.top_p, "top_k": params.top_k,
                        "repeat_penalty": params.repetition_penalty, "num_predict": params.max_new_tokens,
                        "num_ctx": params.context_length, **({"seed": params.seed} if params.seed is not None else {}),
                        **({"stop": params.stop} if params.stop else {})},
        }
        try:
            async with self.client.stream("POST", "/api/chat", json=payload) as r:
                if r.status_code >= 400:
                    raise BackendError(f"Ollama HTTP {r.status_code}: {(await r.aread())[:300].decode('utf-8', 'ignore')}")
                async for line in _iter_lines_with_cancellation(r.aiter_lines(), cancel):
                    if cancel.is_set():
                        break
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if data.get("error"):
                        raise BackendError(str(data["error"]))
                    chunk = (data.get("message") or {}).get("content") or ""
                    if chunk:
                        yield chunk
                    if data.get("done"):
                        break
        except httpx.HTTPError as exc:
            raise BackendError(f"Ollama unreachable at {self.base_url}: {exc}") from exc

    async def stream_events(self, request) -> AsyncIterator[Any]:
        """Execute Ollama's native tool and JSON-schema chat contract."""
        from .contracts import (
            Completed, StructuredOutput, TextDelta, ToolCall, Usage,
            parse_structured_output,
        )

        if request.cancellation is not None and request.cancellation.is_set():
            return
        text_only = all(
            part.type == "text"
            for message in request.messages
            if isinstance(message.content, list)
            for part in message.content
        )
        if not request.tools and request.response_format is None and text_only:
            async for chunk in self.stream(
                request.messages, request.params,
                request.cancellation or threading.Event()
            ):
                if request.cancellation is not None and request.cancellation.is_set():
                    return
                if chunk:
                    yield TextDelta(str(chunk))
            if request.cancellation is None or not request.cancellation.is_set():
                yield Completed()
            return
        messages = []
        for message in request.messages:
            row: dict[str, Any] = {
                "role": message.role,
                "content": message_text(message),
            }
            images = []
            for image in message_images(message):
                data = image.data
                if data.startswith("data:") and "," in data:
                    data = data.split(",", 1)[1]
                images.append(data)
            if images:
                row["images"] = images
            messages.append(row)

        payload: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "keep_alive": self.keep_alive,
            "messages": messages,
            "options": {
                "temperature": request.params.temperature,
                "top_p": request.params.top_p,
                "top_k": request.params.top_k,
                "repeat_penalty": request.params.repetition_penalty,
                "num_predict": request.params.max_new_tokens,
                "num_ctx": request.params.context_length,
                **({"seed": request.params.seed}
                   if request.params.seed is not None else {}),
                **({"stop": request.params.stop}
                   if request.params.stop else {}),
            },
        }
        if request.tools and request.tool_choice != "none":
            payload["tools"] = [{
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": dict(tool.parameters),
                },
            } for tool in request.tools]
        if request.response_format is not None:
            payload["format"] = dict(request.response_format.schema)

        try:
            response = await _post_with_cancellation(
                self.client, "/api/chat", cancellation=request.cancellation,
                json=payload)
            if response is None:
                return
            if response.is_error:
                raise BackendError(
                    f"Ollama HTTP {response.status_code}: {response.text[:500]}")
            body = response.json()
            message = body.get("message") or {}
            text = str(message.get("content") or "")
            if text:
                if request.response_format is not None:
                    yield parse_structured_output(text, request.response_format)
                else:
                    yield TextDelta(text)

            tool_calls = message.get("tool_calls") or []
            if request.tool_choice == "required" and not tool_calls:
                raise BackendError(
                    "Ollama did not return a required tool call.")
            for index, call in enumerate(tool_calls):
                function = call.get("function") or {}
                arguments = function.get("arguments") or {}
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except json.JSONDecodeError as exc:
                        raise BackendError(
                            "Ollama returned invalid JSON tool arguments.") from exc
                if not isinstance(arguments, dict):
                    raise BackendError(
                        "Ollama tool arguments must be a JSON object.")
                yield ToolCall(
                    call_id=str(call.get("id") or f"ollama-call-{index + 1}"),
                    name=str(function.get("name") or ""),
                    arguments=arguments,
                )

            prompt_tokens = int(body.get("prompt_eval_count") or 0)
            output_tokens = int(body.get("eval_count") or 0)
            if prompt_tokens or output_tokens:
                yield Usage(
                    input_tokens=prompt_tokens,
                    output_tokens=output_tokens,
                    total_tokens=prompt_tokens + output_tokens,
                )
            if request.cancellation is None or not request.cancellation.is_set():
                yield Completed(finish_reason=str(body.get("done_reason") or "stop"))
        except httpx.HTTPError as exc:
            raise BackendError(
                f"Ollama unreachable at {self.base_url}: {exc}") from exc

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.embedding_model:
            raise BackendError("No Ollama embedding model configured.")
        r = await self.client.post("/api/embed", json={"model": self.embedding_model, "input": texts})
        if r.status_code >= 400:
            raise BackendError(f"Ollama embed HTTP {r.status_code}")
        return r.json()["embeddings"]

    async def close(self) -> None:
        await self.client.aclose()


# ---------------------------------------------------------------------------
# OpenAI-compatible
# ---------------------------------------------------------------------------

class OpenAICompatBackend(ModelBackend):
    name = "openai"
    supports_embeddings = True
    # OpenAI-compatible endpoints are remote transports even when pointed at
    # loopback — locality follows the transport class, not the URL host.
    is_local = False

    def __init__(self, base_url: str, model: str, api_key: str | None = None,
                 embedding_model: str | None = None, timeout: float = 600):
        self.base_url = base_url.rstrip("/")
        if not self.base_url.endswith("/v1"):
            self.base_url += "/v1"
        self.model = model
        self.embedding_model = embedding_model
        key = api_key or os.environ.get("RAMA_OPENAI_API_KEY")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self.client = httpx.AsyncClient(base_url=self.base_url, headers=headers,
                                        timeout=httpx.Timeout(timeout, connect=10))

    def info(self) -> dict[str, Any]:
        return {"backend": self.name, "model": self.model, "loaded": True, "base_url": self.base_url,
                "embedding_model": self.embedding_model}

    async def health(self) -> dict[str, Any]:
        try:
            r = await self.client.get("/models")
            r.raise_for_status()
            return {"ok": True, "models": [m.get("id") for m in r.json().get("data", [])]}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    async def stream(self, messages, params, cancel) -> AsyncIterator[str]:
        payload: dict[str, Any] = {
            "model": self.model, "stream": True,
            "messages": [{"role": m.role, "content": openai_content(m)} for m in messages],
            "temperature": params.temperature, "top_p": params.top_p, "max_tokens": params.max_new_tokens,
        }
        if params.stop:
            payload["stop"] = params.stop
        if params.seed is not None:
            payload["seed"] = params.seed
        try:
            async with self.client.stream("POST", "/chat/completions", json=payload) as r:
                if r.status_code >= 400:
                    raise BackendError(f"Upstream HTTP {r.status_code}: {(await r.aread())[:300].decode('utf-8', 'ignore')}")
                async for line in _iter_lines_with_cancellation(r.aiter_lines(), cancel):
                    if cancel.is_set():
                        break
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    obj = json.loads(data)
                    for choice in obj.get("choices", []):
                        delta = (choice.get("delta") or {}).get("content")
                        if delta:
                            yield delta
        except httpx.HTTPError as exc:
            raise BackendError(f"OpenAI-compatible server unreachable at {self.base_url}: {exc}") from exc

    async def stream_events(self, request) -> AsyncIterator[Any]:
        """Native non-streaming completion normalized to provider events.

        OpenAI-compatible servers differ in their support for tools and
        response_format. The adapter sends these features only when requested;
        an upstream rejection is surfaced instead of silently dropping them.
        """
        from .contracts import (
            Completed, TextDelta, ToolCall,
            Usage, parse_structured_output,
        )

        if request.cancellation is not None and request.cancellation.is_set():
            return
        if not request.tools and request.response_format is None:
            async for chunk in self.stream(
                request.messages, request.params,
                request.cancellation or threading.Event()
            ):
                if request.cancellation is not None and request.cancellation.is_set():
                    return
                if chunk:
                    yield TextDelta(str(chunk))
            if request.cancellation is None or not request.cancellation.is_set():
                yield Completed()
            return
        payload: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "messages": [{"role": message.role, "content": openai_content(message)}
                         for message in request.messages],
            "temperature": request.params.temperature,
            "top_p": request.params.top_p,
            "max_tokens": request.params.max_new_tokens,
        }
        if request.params.stop:
            payload["stop"] = request.params.stop
        if request.params.seed is not None:
            payload["seed"] = request.params.seed
        if request.tools:
            payload["tools"] = [{
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": dict(tool.parameters),
                    "strict": tool.strict,
                },
            } for tool in request.tools]
            payload["tool_choice"] = request.tool_choice
        if request.response_format is not None:
            spec = request.response_format
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": spec.name,
                    "strict": spec.strict,
                    "schema": dict(spec.schema),
                },
            }
        try:
            response = await _post_with_cancellation(
                self.client, "/chat/completions",
                cancellation=request.cancellation, json=payload)
            if response is None:
                return
            if response.status_code >= 400:
                raise BackendError(
                    f"OpenAI-compatible HTTP {response.status_code}: {response.text[:500]}")
            body = response.json()
            choices = body.get("choices") or []
            if not choices:
                raise BackendError("OpenAI-compatible provider returned no choices.")
            message = choices[0].get("message") or {}
            content = message.get("content")
            if isinstance(content, list):
                content = "".join(
                    str(part.get("text") or "") for part in content
                    if isinstance(part, dict) and part.get("type") == "text")
            if content:
                if request.response_format is not None:
                    yield parse_structured_output(str(content), request.response_format)
                else:
                    yield TextDelta(str(content))
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                except json.JSONDecodeError as exc:
                    raise BackendError(
                        f"Provider returned malformed arguments for tool {function.get('name')!r}.") from exc
                if not isinstance(arguments, dict):
                    raise BackendError("Provider tool arguments must decode to a JSON object.")
                yield ToolCall(
                    call_id=str(call.get("id") or ""),
                    name=str(function.get("name") or ""),
                    arguments=arguments,
                )
            usage = body.get("usage") or {}
            if usage:
                prompt_details = usage.get("prompt_tokens_details") or {}
                completion_details = usage.get("completion_tokens_details") or {}
                cached_tokens = int(prompt_details.get("cached_tokens") or 0)
                reasoning_tokens = int(completion_details.get("reasoning_tokens") or 0)
                prompt_tokens = int(usage.get("prompt_tokens") or 0)
                completion_tokens = int(usage.get("completion_tokens") or 0)
                yield Usage(
                    input_tokens=max(0, prompt_tokens - cached_tokens),
                    cached_input_tokens=cached_tokens,
                    output_tokens=max(0, completion_tokens - reasoning_tokens),
                    reasoning_tokens=reasoning_tokens,
                    total_tokens=int(usage.get("total_tokens") or prompt_tokens + completion_tokens),
                    provider_metadata=dict(usage),
                )
            if request.cancellation is None or not request.cancellation.is_set():
                yield Completed(finish_reason=str(choices[0].get("finish_reason") or "stop"))
        except httpx.HTTPError as exc:
            raise BackendError(
                f"OpenAI-compatible server unreachable at {self.base_url}: {exc}") from exc

    async def _gemini_upload_audio(
        self, audio: bytes, filename: str, media_type: str,
    ) -> tuple[str, str]:
        """Upload audio using Google's resumable Files API; return URI and file name."""
        root = self.base_url.removesuffix("/").removesuffix("/v1beta")
        start = await self.client.post(
            f"{root}/upload/v1beta/files",
            headers={
                "x-goog-api-key": self.api_key,
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": str(len(audio)),
                "X-Goog-Upload-Header-Content-Type": media_type,
                "Content-Type": "application/json",
            },
            json={"file": {"display_name": filename}},
        )
        if start.status_code >= 400:
            raise BackendError(
                f"Gemini audio upload initialization HTTP {start.status_code}: {start.text[:500]}")
        upload_url = start.headers.get("x-goog-upload-url")
        if not upload_url:
            raise BackendError("Gemini Files API did not return a resumable upload URL.")
        upload_target = urlparse(upload_url)
        root_host = (urlparse(root).hostname or "").lower()
        upload_host = (upload_target.hostname or "").lower()
        if (upload_target.scheme != "https" or not upload_host
                or not (upload_host == root_host
                        or upload_host.endswith(".googleapis.com"))):
            raise BackendError("Gemini Files API returned an untrusted upload URL.")
        # The resumable URL is an upload capability. Do not forward the API
        # key to it; Google's upload step is authorized by the URL itself.
        uploaded = await self.client.post(
            upload_url,
            headers={
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
                "Content-Length": str(len(audio)),
            },
            content=audio,
        )
        if uploaded.status_code >= 400:
            raise BackendError(
                f"Gemini audio upload HTTP {uploaded.status_code}: {uploaded.text[:500]}")
        try:
            payload = uploaded.json()
            file_data = payload.get("file") or payload
            uri = file_data.get("uri")
            name = file_data.get("name")
        except (AttributeError, ValueError, TypeError) as exc:
            raise BackendError("Gemini Files API returned invalid upload metadata.") from exc
        if not uri or not name:
            raise BackendError("Gemini Files API response is missing file URI or name.")
        return str(uri), str(name)

    async def _gemini_delete_file(self, name: str) -> None:
        """Best-effort cleanup; Gemini also expires uploaded files automatically."""
        root = self.base_url.removesuffix("/").removesuffix("/v1beta")
        try:
            response = await self.client.delete(
                f"{root}/v1beta/{name}",
                headers={"x-goog-api-key": self.api_key},
            )
            if response.status_code >= 400:
                log.warning("Gemini uploaded file cleanup failed (HTTP %s)",
                            response.status_code)
        except httpx.HTTPError:
            log.warning("Gemini uploaded file cleanup request failed")

    async def transcribe_audio(
        self, audio: bytes, *, filename: str = "audio.wav",
        media_type: str = "audio/wav", model: str = "whisper-1",
        language: str | None = None,
    ) -> dict[str, Any]:
        """Transcribe an audio payload through an OpenAI-compatible audio API."""
        if not audio:
            raise BackendError("Audio transcription requires a non-empty file.")
        data: dict[str, str] = {"model": model}
        if language:
            data["language"] = language
        try:
            response = await self.client.post(
                "/audio/transcriptions", data=data,
                files={"file": (filename, audio, media_type)})
            if response.status_code >= 400:
                raise BackendError(
                    f"Audio transcription HTTP {response.status_code}: {response.text[:500]}")
            result = response.json()
            if not isinstance(result, dict) or not isinstance(result.get("text"), str):
                raise BackendError("Audio transcription provider returned no transcript.")
            return result
        except httpx.HTTPError as exc:
            raise BackendError(f"Audio transcription request failed: {exc}") from exc

    async def synthesize_speech(
        self, text: str, *, model: str = "tts-1",
        voice: str = "alloy", response_format: str = "mp3",
        speed: float = 1.0,
    ) -> tuple[bytes, str]:
        """Generate speech audio; return bytes and the provider media type."""
        if not text.strip():
            raise BackendError("Speech synthesis requires non-empty text.")
        if response_format == "auto":
            response_format = "mp3"
        if response_format not in {"mp3", "opus", "aac", "flac", "wav", "pcm"}:
            raise BackendError("Unsupported speech response format.")
        if not 0.25 <= speed <= 4.0:
            raise BackendError("Speech speed must be between 0.25 and 4.0.")
        try:
            response = await self.client.post(
                "/audio/speech",
                json={"model": model, "input": text, "voice": voice,
                      "response_format": response_format, "speed": speed})
            if response.status_code >= 400:
                raise BackendError(
                    f"Speech synthesis HTTP {response.status_code}: {response.text[:500]}")
            if not response.content:
                raise BackendError("Speech synthesis provider returned empty audio.")
            media_type = response.headers.get("content-type", "").split(";", 1)[0]
            if not media_type.startswith("audio/"):
                raise BackendError(
                    f"Speech synthesis returned unexpected media type {media_type or 'unknown'}.")
            return response.content, media_type
        except httpx.HTTPError as exc:
            raise BackendError(f"Speech synthesis request failed: {exc}") from exc

    async def generate_image(
        self, prompt: str, *, model: str = "gpt-image-1",
        size: str = "1024x1024", n: int = 1,
    ) -> dict[str, Any]:
        """Generate images through an OpenAI-compatible image-generation API."""
        if not prompt.strip():
            raise BackendError("Image generation requires a non-empty prompt.")
        if size not in {"256x256", "512x512", "1024x1024", "1536x1024", "1024x1536"}:
            raise BackendError("Unsupported image size.")
        if not 1 <= n <= 4:
            raise BackendError("Image generation count must be between 1 and 4.")
        try:
            response = await self.client.post(
                "/images/generations",
                json={"model": model, "prompt": prompt, "size": size, "n": n})
            if response.status_code >= 400:
                raise BackendError(
                    f"Image generation HTTP {response.status_code}: {response.text[:500]}")
            result = response.json()
            if not isinstance(result, dict) or not isinstance(result.get("data"), list):
                raise BackendError("Image generation provider returned an invalid response.")
            return result
        except httpx.HTTPError as exc:
            raise BackendError(f"Image generation request failed: {exc}") from exc

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.embedding_model:
            raise BackendError("No embedding model configured for this backend.")
        r = await self.client.post("/embeddings", json={"model": self.embedding_model, "input": texts})
        if r.status_code >= 400:
            raise BackendError(f"Embedding HTTP {r.status_code}")
        return [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]

    async def close(self) -> None:
        await self.client.aclose()


async def _iter_lines_with_cancellation(lines, cancellation):
    """Read an async response stream without leaving a blocked read after cancel."""
    iterator = lines.__aiter__()
    while cancellation is None or not cancellation.is_set():
        task = asyncio.create_task(iterator.__anext__())
        while not task.done():
            if cancellation is not None and cancellation.is_set():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                return
            await asyncio.wait({task}, timeout=0.025)
        if cancellation is not None and cancellation.is_set():
            await asyncio.gather(task, return_exceptions=True)
            return
        try:
            yield task.result()
        except StopAsyncIteration:
            return


async def _post_with_cancellation(client: httpx.AsyncClient, url: str, *,
                                  cancellation: Any = None, **kwargs: Any):
    """Await an HTTP request while honoring the request's thread-safe cancel event.

    httpx request tasks are cancelled promptly instead of waiting for the
    provider's full network timeout. None means cancellation won the race.
    """
    if cancellation is None:
        return await client.post(url, **kwargs)
    task = asyncio.create_task(client.post(url, **kwargs))
    try:
        while not task.done():
            if cancellation.is_set():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                return None
            await asyncio.wait({task}, timeout=0.025)
        if cancellation.is_set():
            await asyncio.gather(task, return_exceptions=True)
            return None
        return await task
    except BaseException:
        if not task.done():
            task.cancel()
        raise


class NativeProviderBackend(ModelBackend):
    """Native Anthropic Messages and Gemini generateContent transports."""
    supports_embeddings = False

    def __init__(self, provider: str, base_url: str, model: str, api_key: str,
                 timeout: float = 600):
        self.name = provider
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        if not api_key:
            raise BackendError(f"{provider.title()} backend needs an API key.")
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10))

    def info(self) -> dict[str, Any]:
        return {"backend": self.name, "model": self.model, "loaded": True,
                "base_url": self.base_url}

    async def health(self) -> dict[str, Any]:
        try:
            if self.name == "anthropic":
                response = await self.client.get(
                    f"{self.base_url}/v1/models", params={"limit": 1},
                    headers={"x-api-key": self.api_key,
                             "anthropic-version": "2023-06-01"})
            else:
                gemini_base = (self.base_url if self.base_url.endswith("/v1beta")
                               else f"{self.base_url}/v1beta")
                response = await self.client.get(
                    f"{gemini_base}/models", params={"pageSize": 1},
                    headers={"x-goog-api-key": self.api_key})
            if response.is_error:
                return {"ok": False, "provider": self.name, "model": self.model,
                        "error": f"{self.name.title()} HTTP {response.status_code}: {response.text[:300]}"}
            return {"ok": True, "provider": self.name, "model": self.model}
        except httpx.HTTPError as exc:
            return {"ok": False, "provider": self.name, "model": self.model,
                    "error": f"{self.name.title()} request failed: {exc}"}

    async def stream(self, messages, params, cancel) -> AsyncIterator[str]:
        """Stream text deltas from Anthropic Messages or Gemini SSE endpoints."""
        system = "\n\n".join(
            message_text(message) for message in messages if message.role == "system")
        try:
            if self.name == "anthropic":
                conversation = [
                    {"role": message.role, "content": anthropic_content(message)}
                    for message in messages if message.role in {"user", "assistant"}
                ]
                payload: dict[str, Any] = {
                    "model": self.model,
                    "max_tokens": min(params.max_new_tokens, 8192),
                    "messages": conversation,
                    "stream": True,
                    "temperature": params.temperature,
                    "top_p": params.top_p,
                }
                if system:
                    payload["system"] = system
                url = f"{self.base_url}/v1/messages"
                headers = {
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                }
            else:
                gemini_base = (self.base_url if self.base_url.endswith("/v1beta")
                               else f"{self.base_url}/v1beta")
                contents = [
                    {"role": "model" if message.role == "assistant" else "user",
                     "parts": gemini_content(message)}
                    for message in messages if message.role in {"user", "assistant"}
                ]
                payload = {
                    "contents": contents,
                    "generationConfig": {
                        "maxOutputTokens": min(params.max_new_tokens, 8192),
                        "temperature": params.temperature,
                        "topP": params.top_p,
                    },
                }
                if system:
                    payload["systemInstruction"] = {"parts": [{"text": system}]}
                url = f"{gemini_base}/models/{self.model}:streamGenerateContent?alt=sse"
                headers = {"x-goog-api-key": self.api_key}

            async with self.client.stream(
                "POST", url, headers=headers, json=payload
            ) as response:
                if response.status_code >= 400:
                    detail = (await response.aread())[:500].decode("utf-8", "ignore")
                    raise BackendError(
                        f"{self.name.title()} HTTP {response.status_code}: {detail}")
                async for line in _iter_lines_with_cancellation(
                    response.aiter_lines(), cancel
                ):
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError as exc:
                        raise BackendError(
                            f"{self.name.title()} returned malformed streaming JSON.") from exc
                    if event.get("error"):
                        error = event["error"]
                        message = error.get("message") if isinstance(error, dict) else error
                        raise BackendError(f"{self.name.title()} streaming error: {message}")
                    if self.name == "anthropic":
                        if event.get("type") == "error":
                            raise BackendError(
                                f"Anthropic streaming error: {event.get('error') or event}")
                        delta = event.get("delta") or {}
                        text = delta.get("text") if event.get("type") == "content_block_delta" else None
                        if text and (cancel is None or not cancel.is_set()):
                            yield str(text)
                    else:
                        for candidate in event.get("candidates") or []:
                            parts = (candidate.get("content") or {}).get("parts") or []
                            for part in parts:
                                text = part.get("text")
                                if text and (cancel is None or not cancel.is_set()):
                                    yield str(text)
        except httpx.HTTPError as exc:
            raise BackendError(
                f"{self.name.title()} request failed: {exc}") from exc

    async def stream_events(self, request) -> AsyncIterator[Any]:
        """Execute native Anthropic/Gemini tool and JSON-schema requests.

        This intentionally uses the providers' non-streaming response shape:
        tool calls and structured outputs are emitted as one validated event
        sequence, while ordinary text chat retains the legacy streaming path.
        """
        from .contracts import (
            Completed, TextDelta, ToolCall, Usage, parse_structured_output,
        )

        cancel = request.cancellation
        if cancel is not None and cancel.is_set():
            return
        if not request.tools and request.response_format is None:
            async for chunk in self.stream(request.messages, request.params, cancel):
                if cancel is not None and cancel.is_set():
                    return
                if chunk:
                    yield TextDelta(str(chunk))
            if cancel is None or not cancel.is_set():
                yield Completed()
            return
        system = "\n\n".join(
            message_text(message) for message in request.messages
            if message.role == "system")
        try:
            if self.name == "anthropic":
                conversation = [
                    {"role": message.role, "content": anthropic_content(message)}
                    for message in request.messages
                    if message.role in {"user", "assistant"}
                ]
                payload: dict[str, Any] = {
                    "model": self.model,
                    "max_tokens": min(request.params.max_new_tokens, 8192),
                    "messages": conversation,
                    "temperature": request.params.temperature,
                    "top_p": request.params.top_p,
                }
                if system:
                    payload["system"] = system
                if request.tools:
                    payload["tools"] = [{
                        "name": tool.name,
                        "description": tool.description,
                        "input_schema": dict(tool.parameters),
                    } for tool in request.tools]
                    payload["tool_choice"] = {
                        "auto": {"type": "auto"},
                        "none": {"type": "none"},
                        "required": {"type": "any"},
                    }[request.tool_choice]
                if request.response_format is not None:
                    spec = request.response_format
                    payload["output_config"] = {
                        "format": {
                            "type": "json_schema",
                            "schema": dict(spec.schema),
                        }
                    }
                response = await _post_with_cancellation(
                    self.client, f"{self.base_url}/v1/messages",
                    cancellation=cancel, json=payload,
                    headers={"x-api-key": self.api_key,
                             "anthropic-version": "2023-06-01"})
                if response is None:
                    return
                if response.is_error:
                    raise BackendError(
                        f"Anthropic HTTP {response.status_code}: {response.text[:500]}")
                body = response.json()
                content_blocks = body.get("content") or []
                for block in content_blocks:
                    if cancel is not None and cancel.is_set():
                        return
                    kind = block.get("type")
                    if kind == "text" and block.get("text"):
                        value = str(block["text"])
                        if request.response_format is not None:
                            yield parse_structured_output(
                                value, request.response_format)
                        else:
                            yield TextDelta(value)
                    elif kind == "tool_use":
                        arguments = block.get("input") or {}
                        if not isinstance(arguments, dict):
                            raise BackendError(
                                "Anthropic tool input must be a JSON object.")
                        yield ToolCall(
                            call_id=str(block.get("id") or ""),
                            name=str(block.get("name") or ""),
                            arguments=arguments,
                        )
                usage = body.get("usage") or {}
                if usage:
                    input_tokens = int(usage.get("input_tokens") or 0)
                    output_tokens = int(usage.get("output_tokens") or 0)
                    cached_input = int(usage.get("cache_read_input_tokens") or 0)
                    cache_write = int(usage.get("cache_creation_input_tokens") or 0)
                    yield Usage(
                        input_tokens=input_tokens,
                        cached_input_tokens=cached_input,
                        cache_write_tokens=cache_write,
                        output_tokens=output_tokens,
                        total_tokens=input_tokens + cached_input + cache_write + output_tokens,
                        provider_metadata=dict(usage),
                    )
                if cancel is None or not cancel.is_set():
                    yield Completed(finish_reason=str(body.get("stop_reason") or "stop"))
                return

            gemini_base = (self.base_url if self.base_url.endswith("/v1beta")
                           else f"{self.base_url}/v1beta")
            contents = [
                {"role": "model" if message.role == "assistant" else "user",
                 "parts": gemini_content(message)}
                for message in request.messages
                if message.role in {"user", "assistant"}
            ]
            payload = {
                "contents": contents,
                "generationConfig": {
                    "maxOutputTokens": min(request.params.max_new_tokens, 8192),
                    "temperature": request.params.temperature,
                    "topP": request.params.top_p,
                },
            }
            if system:
                payload["systemInstruction"] = {"parts": [{"text": system}]}
            if request.tools:
                payload["tools"] = [{
                    "functionDeclarations": [{
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": dict(tool.parameters),
                    } for tool in request.tools]
                }]
                mode = {"auto": "AUTO", "none": "NONE", "required": "ANY"}[
                    request.tool_choice]
                payload["toolConfig"] = {
                    "functionCallingConfig": {"mode": mode}
                }
            if request.response_format is not None:
                spec = request.response_format
                payload["generationConfig"]["responseMimeType"] = "application/json"
                payload["generationConfig"]["responseSchema"] = dict(spec.schema)
            response = await _post_with_cancellation(
                self.client,
                f"{gemini_base}/models/{self.model}:generateContent",
                cancellation=cancel,
                headers={"x-goog-api-key": self.api_key}, json=payload)
            if response is None:
                return
            if response.is_error:
                raise BackendError(
                    f"Gemini HTTP {response.status_code}: {response.text[:500]}")
            body = response.json()
            candidates = body.get("candidates") or []
            if not candidates:
                raise BackendError("Gemini returned no candidates.")
            candidate = candidates[0]
            parts = (candidate.get("content") or {}).get("parts") or []
            for part in parts:
                if cancel is not None and cancel.is_set():
                    return
                if part.get("text"):
                    value = str(part["text"])
                    if request.response_format is not None:
                        yield parse_structured_output(value, request.response_format)
                    else:
                        yield TextDelta(value)
                function_call = part.get("functionCall")
                if function_call:
                    arguments = function_call.get("args") or {}
                    if not isinstance(arguments, dict):
                        raise BackendError(
                            "Gemini function-call arguments must be a JSON object.")
                    yield ToolCall(
                        call_id=str(function_call.get("id") or
                                    function_call.get("name") or ""),
                        name=str(function_call.get("name") or ""),
                        arguments=arguments,
                    )
            usage = body.get("usageMetadata") or {}
            if usage:
                prompt_total = int(usage.get("promptTokenCount") or 0)
                cached_input = int(usage.get("cachedContentTokenCount") or 0)
                input_tokens = max(0, prompt_total - cached_input)
                output_tokens = int(usage.get("candidatesTokenCount") or 0)
                reasoning_tokens = int(usage.get("thoughtsTokenCount") or 0)
                yield Usage(
                    input_tokens=input_tokens,
                    cached_input_tokens=cached_input,
                    output_tokens=output_tokens,
                    reasoning_tokens=reasoning_tokens,
                    total_tokens=int(usage.get("totalTokenCount")
                                     or prompt_total + output_tokens + reasoning_tokens),
                    provider_metadata=dict(usage),
                )
            if cancel is None or not cancel.is_set():
                yield Completed(
                    finish_reason=str(candidate.get("finishReason") or "STOP"))
        except httpx.HTTPError as exc:
            raise BackendError(
                f"{self.name.title()} request failed: {exc}") from exc

    async def close(self) -> None:
        await self.client.aclose()


    async def _gemini_upload_audio(
        self, audio: bytes, filename: str, media_type: str,
    ) -> tuple[str, str]:
        """Upload audio using Google's resumable Files API; return URI and file name."""
        root = self.base_url.removesuffix("/").removesuffix("/v1beta")
        start = await self.client.post(
            f"{root}/upload/v1beta/files",
            headers={
                "x-goog-api-key": self.api_key,
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": str(len(audio)),
                "X-Goog-Upload-Header-Content-Type": media_type,
                "Content-Type": "application/json",
            },
            json={"file": {"display_name": filename}},
        )
        if start.status_code >= 400:
            raise BackendError(
                f"Gemini audio upload initialization HTTP {start.status_code}: {start.text[:500]}")
        upload_url = start.headers.get("x-goog-upload-url")
        if not upload_url:
            raise BackendError("Gemini Files API did not return a resumable upload URL.")
        upload_target = urlparse(upload_url)
        root_host = (urlparse(root).hostname or "").lower()
        upload_host = (upload_target.hostname or "").lower()
        if (upload_target.scheme != "https" or not upload_host
                or not (upload_host == root_host
                        or upload_host.endswith(".googleapis.com"))):
            raise BackendError("Gemini Files API returned an untrusted upload URL.")
        # The resumable URL is an upload capability. Do not forward the API
        # key to it; Google's upload step is authorized by the URL itself.
        uploaded = await self.client.post(
            upload_url,
            headers={
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
                "Content-Length": str(len(audio)),
            },
            content=audio,
        )
        if uploaded.status_code >= 400:
            raise BackendError(
                f"Gemini audio upload HTTP {uploaded.status_code}: {uploaded.text[:500]}")
        try:
            payload = uploaded.json()
            file_data = payload.get("file") or payload
            uri = file_data.get("uri")
            name = file_data.get("name")
        except (AttributeError, ValueError, TypeError) as exc:
            raise BackendError("Gemini Files API returned invalid upload metadata.") from exc
        if not uri or not name:
            raise BackendError("Gemini Files API response is missing file URI or name.")
        return str(uri), str(name)

    async def _gemini_delete_file(self, name: str) -> None:
        """Best-effort cleanup; Gemini also expires uploaded files automatically."""
        root = self.base_url.removesuffix("/").removesuffix("/v1beta")
        try:
            response = await self.client.delete(
                f"{root}/v1beta/{name}",
                headers={"x-goog-api-key": self.api_key},
            )
            if response.status_code >= 400:
                log.warning("Gemini uploaded file cleanup failed (HTTP %s)",
                            response.status_code)
        except httpx.HTTPError:
            log.warning("Gemini uploaded file cleanup request failed")

    async def _gemini_interaction(
        self, model_id: str, payload: dict[str, Any], operation: str,
    ) -> dict[str, Any]:
        """Call the Gemini v1beta Interactions API for native media features."""
        gemini_base = (self.base_url if self.base_url.endswith("/v1beta")
                       else f"{self.base_url}/v1beta")
        try:
            response = await self.client.post(
                f"{gemini_base}/interactions",
                headers={
                    "x-goog-api-key": self.api_key,
                    "Content-Type": "application/json",
                    "Api-Revision": "2026-05-20",
                },
                json=payload,
            )
            if response.status_code >= 400:
                raise BackendError(
                    f"Gemini {operation} HTTP {response.status_code}: {response.text[:500]}")
            body = response.json()
            if not isinstance(body, dict):
                raise BackendError(f"Gemini {operation} returned an invalid response.")
            return body
        except httpx.HTTPError as exc:
            raise BackendError(f"Gemini {operation} request failed: {exc}") from exc

    async def transcribe_audio(
        self, audio: bytes, *, filename: str = "audio.wav",
        media_type: str = "audio/wav", model: str = "whisper-1",
        language: str | None = None,
    ) -> dict[str, Any]:
        """Transcribe audio using Gemini's native Interactions audio input."""
        if self.name != "gemini":
            raise BackendError("Native audio transcription is currently supported only by Gemini.")
        if not audio:
            raise BackendError("Audio transcription requires a non-empty file.")
        if not media_type.startswith("audio/"):
            raise BackendError("Audio transcription requires an audio media type.")
        model_id = self.model if model == "whisper-1" else model
        model_id = model_id.removeprefix("models/")
        prompt = "Generate an accurate transcript of the speech. Return only the transcript."
        if language:
            prompt += f" The spoken language is {language}."
        file_uri, file_name = await self._gemini_upload_audio(
            audio, filename, media_type)
        try:
            body = await self._gemini_interaction(model_id, {
                "model": model_id,
                "input": [
                    {"type": "text", "text": prompt},
                    {"type": "audio", "uri": file_uri, "mime_type": media_type},
                ],
            }, "audio transcription")
        finally:
            await self._gemini_delete_file(file_name)
        transcript = str(body.get("output_text") or "").strip()
        if not transcript:
            for step in body.get("steps") or []:
                if step.get("type") != "model_output":
                    continue
                for part in step.get("content") or []:
                    if part.get("type") == "text" and part.get("text"):
                        transcript += str(part["text"])
            transcript = transcript.strip()
        if not transcript:
            raise BackendError("Gemini returned no audio transcript.")
        return {"text": transcript, "model": model_id,
                "usage": body.get("usage") or body.get("usage_metadata") or {}}

    async def synthesize_speech(
        self, text: str, *, model: str = "tts-1",
        voice: str = "alloy", response_format: str = "auto",
        speed: float = 1.0,
    ) -> tuple[bytes, str]:
        """Synthesize speech using Gemini's native Interactions TTS models."""
        import base64

        if self.name != "gemini":
            raise BackendError("Native speech synthesis is currently supported only by Gemini.")
        if not text.strip():
            raise BackendError("Speech synthesis requires non-empty text.")
        if speed != 1.0:
            raise BackendError("Gemini native speech synthesis does not expose a speed control (numeric speed is unsupported).")
        if response_format not in {"auto", "wav", "pcm"}:
            raise BackendError("Gemini speech synthesis supports WAV or PCM output.")
        model_id = "gemini-3.8-flash-tts" if model == "tts-1" else model
        model_id = model_id.removeprefix("models/")
        voices = {"Puck", "Charon", "Kore", "Fenrir", "Aoede", "Leda", "Orus", "Zephyr"}
        selected_voice = "Kore" if voice == "alloy" else voice
        if selected_voice not in voices:
            raise BackendError("Unsupported Gemini prebuilt speech voice.")
        response_format_config: dict[str, Any] = {"type": "audio"}
        if response_format == "pcm":
            response_format_config.update(mime_type="audio/l16", sample_rate=24000)
        body = await self._gemini_interaction(model_id, {
            "model": model_id,
            "input": [{
                "type": "user_input",
                "content": [{"type": "text", "text": text}],
            }],
            "response_format": response_format_config,
            "generation_config": {
                "speech_config": [{"voice": selected_voice}],
            },
        }, "speech synthesis")
        audio_output = body.get("output_audio")
        audio_data = audio_output.get("data") if isinstance(audio_output, dict) else None
        if not audio_data:
            for step in body.get("steps") or []:
                if step.get("type") != "model_output":
                    continue
                for part in step.get("content") or []:
                    if part.get("type") == "audio" and part.get("data"):
                        audio_data = part["data"]
            if not audio_data:
                raise BackendError("Gemini returned no generated audio.")
        try:
            audio = base64.b64decode(audio_data, validate=True)
        except (ValueError, TypeError) as exc:
            raise BackendError("Gemini returned malformed audio data.") from exc
        if not audio:
            raise BackendError("Gemini returned an empty audio payload.")
        return (audio, "audio/L16;rate=24000" if response_format == "pcm"
                else "audio/wav")

    async def generate_image(
        self, prompt: str, *, model: str = "gpt-image-1",
        size: str = "1024x1024", n: int = 1,
    ) -> dict[str, Any]:
        """Generate images using Gemini's native Interactions image models."""
        import base64

        if self.name != "gemini":
            raise BackendError("Native image generation is currently supported only by Gemini.")
        if not prompt.strip():
            raise BackendError("Image generation requires a non-empty prompt.")
        if size not in {"256x256", "512x512", "1024x1024", "1536x1024", "1024x1536"}:
            raise BackendError("Unsupported image size.")
        if not 1 <= n <= 4:
            raise BackendError("Image generation count must be between 1 and 4.")
        model_id = "gemini-nano-banana-3" if model == "gpt-image-1" else model
        model_id = model_id.removeprefix("models/")
        aspect_ratio = {
            "256x256": "1:1", "512x512": "1:1", "1024x1024": "1:1",
            "1536x1024": "3:2", "1024x1536": "2:3",
        }[size]
        images: list[dict[str, str]] = []
        for _ in range(n):
            body = await self._gemini_interaction(model_id, {
                "model": model_id,
                "input": prompt,
                "response_format": {
                    "type": "image",
                    "aspect_ratio": aspect_ratio,
                    "image_size": "1K",
                },
            }, "image generation")
            image_output = body.get("output_image")
            image_data = image_output.get("data") if isinstance(image_output, dict) else None
            mime_type = (image_output.get("mime_type") or image_output.get("mimeType")
                         if isinstance(image_output, dict) else None)
            if not image_data:
                for step in body.get("steps") or []:
                    if step.get("type") != "model_output":
                        continue
                    for part in step.get("content") or []:
                        if part.get("type") == "image" and part.get("data"):
                            image_data = part["data"]
                            mime_type = part.get("mime_type") or part.get("mimeType")
            if not image_data:
                raise BackendError("Gemini returned no generated image.")
            try:
                raw = base64.b64decode(image_data, validate=True)
            except (ValueError, TypeError) as exc:
                raise BackendError("Gemini returned malformed image data.") from exc
            images.append({
                "b64_json": base64.b64encode(raw).decode("ascii"),
                "mime_type": mime_type or "image/png",
            })
        return {"created": int(__import__("time").time()),
                "data": images, "model": model_id}


# ---------------------------------------------------------------------------
# llama.cpp (in-process GGUF)
# ---------------------------------------------------------------------------

def _disable_embedded_thinking(llm: Any) -> None:
    metadata = getattr(llm, "metadata", {}) or {}
    template = metadata.get("tokenizer.chat_template")
    if not isinstance(template, str) or "enable_thinking" not in template:
        return
    if getattr(llm, "chat_handler", None) is not None:
        return
    handler = (getattr(llm, "_chat_handlers", {}) or {}).get(
        getattr(llm, "chat_format", None),
    )
    if not callable(handler):
        return

    def answer_only_handler(**kwargs):
        kwargs["enable_thinking"] = False
        kwargs["preserve_thinking"] = False
        return handler(**kwargs)

    llm.chat_handler = answer_only_handler


class LlamaCppBackend(ModelBackend):
    name = "llamacpp"
    is_local = True

    def __init__(self, model_path: str, context_length: int = 8192, n_gpu_layers: int = -1,
                 embedding_model_path: str | None = None):
        try:
            import llama_cpp  # noqa: F401
        except ImportError as exc:
            raise BackendError("Install the 'gguf' extra: pip install 'rama-platform[gguf]'") from exc
        from llama_cpp import Llama
        path = Path(model_path).expanduser()
        if not path.is_file() or path.suffix.lower() != ".gguf":
            raise BackendError(f"GGUF model not found: {path}")
        self.model_path = str(path)
        self._lock = threading.Lock()  # llama.cpp contexts are not re-entrant
        self.llm = Llama(model_path=self.model_path, n_ctx=context_length, n_gpu_layers=n_gpu_layers,
                         verbose=False)
        _disable_embedded_thinking(self.llm)
        self.embedder = None
        if embedding_model_path:
            self.embedder = Llama(model_path=str(Path(embedding_model_path).expanduser()), embedding=True,
                                  n_ctx=2048, verbose=False)
            self.supports_embeddings = True

    def info(self) -> dict[str, Any]:
        return {"backend": self.name, "model": Path(self.model_path).name, "loaded": True}

    def stream(self, messages, params, cancel) -> AsyncIterator[str]:
        def factory():
            with self._lock:
                for part in self.llm.create_chat_completion(
                    messages=[{"role": m.role, "content": openai_content(m)} for m in messages], stream=True,
                    temperature=params.temperature, top_p=params.top_p, top_k=params.top_k,
                    repeat_penalty=params.repetition_penalty, max_tokens=params.max_new_tokens,
                    stop=params.stop or None, seed=params.seed if params.seed is not None else -1,
                ):
                    if cancel.is_set():
                        break
                    delta = part["choices"][0].get("delta", {}).get("content")
                    if delta:
                        yield delta
        return iterate_in_thread(factory, cancel)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.embedder:
            raise BackendError("No GGUF embedding model configured.")
        import asyncio
        return await asyncio.to_thread(lambda: [self.embedder.embed(t) for t in texts])


# ---------------------------------------------------------------------------
# Transformers (in-process)
# ---------------------------------------------------------------------------

class TransformersBackend(ModelBackend):
    name = "transformers"
    is_local = True

    def __init__(self, model: str, device: str = "auto", revision: str | None = None,
                 trust_remote_code: bool = False, adapter_path: str | None = None):
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:
            raise BackendError("Install the 'transformers' extra: pip install 'rama-platform[transformers]'") from exc
        self.model_ref = model
        self.tokenizer = AutoTokenizer.from_pretrained(model, revision=revision, trust_remote_code=trust_remote_code)
        dev = device
        if device == "auto":
            dev = "cuda" if torch.cuda.is_available() else ("mps" if torch.backends.mps.is_available() else "cpu")
        self.device = dev
        self.model = AutoModelForCausalLM.from_pretrained(
            model, revision=revision, trust_remote_code=trust_remote_code,
            torch_dtype=torch.float16 if dev in {"cuda", "mps"} else torch.float32).to(dev)
        if adapter_path:
            from peft import PeftModel
            self.model = PeftModel.from_pretrained(self.model, adapter_path)
        self.model.eval()
        self._lock = threading.Lock()

    def info(self) -> dict[str, Any]:
        return {"backend": self.name, "model": self.model_ref, "loaded": True, "device": self.device}

    def stream(self, messages, params, cancel) -> AsyncIterator[str]:
        from transformers import StoppingCriteria, StoppingCriteriaList, TextIteratorStreamer

        class _Stop(StoppingCriteria):
            def __call__(self, *_a, **_k):
                return cancel.is_set()

        def factory():
            with self._lock:
                chat = [{"role": m.role, "content": m.content} for m in messages]
                if getattr(self.tokenizer, "chat_template", None):
                    prompt = self.tokenizer.apply_chat_template(chat, tokenize=False, add_generation_prompt=True)
                else:
                    prompt = render_chat_template(messages)
                inputs = self.tokenizer(prompt, return_tensors="pt").to(self.device)
                streamer = TextIteratorStreamer(self.tokenizer, skip_prompt=True, skip_special_tokens=True)
                kwargs = dict(**inputs, streamer=streamer, max_new_tokens=params.max_new_tokens,
                              do_sample=params.temperature > 0, temperature=max(params.temperature, 1e-5),
                              top_p=params.top_p, top_k=params.top_k,
                              repetition_penalty=params.repetition_penalty,
                              stopping_criteria=StoppingCriteriaList([_Stop()]))
                t = threading.Thread(target=self.model.generate, kwargs=kwargs, daemon=True)
                t.start()
                yield from streamer
                t.join()
        return iterate_in_thread(factory, cancel)


# ---------------------------------------------------------------------------
# rama_slm engine adapter
# ---------------------------------------------------------------------------

class RamaEngineBackend(ModelBackend):
    """Wraps any object implementing ``rama_slm.model.contracts.ModelEngine``."""
    name = "rama"
    is_local = True

    def __init__(self, engine_name: str, source: str, config: dict | None = None):
        try:
            from rama_slm.model.contracts import GenerationConfig, ModelInfo
            from rama_slm.model.engines import build_default_registry
        except ImportError as exc:
            raise BackendError("rama_slm engines are not installed in this environment.") from exc
        self._GenerationConfig = GenerationConfig
        registry = build_default_registry()
        engine = registry.get(engine_name) if hasattr(registry, "get") else registry[engine_name]
        if engine is None:
            raise BackendError(f"Unknown rama_slm engine '{engine_name}'.")
        self.engine = engine
        self.engine.load_model(ModelInfo(model_id=f"load:{source}", source=source), config or {})
        self._lock = threading.Lock()

    def info(self) -> dict[str, Any]:
        mi = self.engine.model_info()
        return {"backend": self.name, "engine": self.engine.name,
                "model": getattr(mi, "name", None) or getattr(mi, "source", None), "loaded": self.engine.is_loaded()}

    def stream(self, messages, params, cancel) -> AsyncIterator[str]:
        cfg = self._GenerationConfig(max_new_tokens=params.max_new_tokens, temperature=params.temperature,
                                     top_p=params.top_p, top_k=params.top_k,
                                     repetition_penalty=params.repetition_penalty,
                                     context_length=params.context_length, stop_sequences=params.stop,
                                     seed=params.seed, stream=True)
        prompt = render_chat_template(messages)

        def factory():
            with self._lock:
                try:
                    for ev in self.engine.generate_stream(prompt, cfg):
                        if cancel.is_set():
                            self.engine.cancel_generation()
                            break
                        if ev.kind == "token":
                            yield ev.text
                        elif ev.kind == "error":
                            raise BackendError(ev.text or "engine error")
                finally:
                    if cancel.is_set():
                        self.engine.cancel_generation()
        return iterate_in_thread(factory, cancel)


class SentenceTransformerEmbedder:
    """Embedding-only backend via sentence-transformers (PyTorch, no llama.cpp).

    Used for the durable embedder slot: avoids the in-process GGUF/llama.cpp
    path whose GGML_ASSERT crashes were killing the whole server.
    """
    name = "sentence_transformers"
    is_local = True
    supports_embeddings = True

    def __init__(self, model: str, device: str = "cpu"):
        from sentence_transformers import SentenceTransformer
        self.model_ref = model
        self._st = SentenceTransformer(model, device=device)

    def info(self) -> dict[str, Any]:
        dimensions = getattr(self._st, "get_embedding_dimension", None)
        if dimensions is None:  # compatibility with older sentence-transformers
            dimensions = self._st.get_sentence_embedding_dimension
        return {"backend": self.name, "model": self.model_ref, "loaded": True,
                "dimensions": int(dimensions() or 0),
                "max_seq_length": int(self._st.max_seq_length)}

    async def embed(self, texts: list[str]) -> list[list[float]]:
        import asyncio
        vecs = await asyncio.to_thread(self._st.encode, list(texts),
                                       normalize_embeddings=True, convert_to_numpy=True)
        return vecs.tolist()

    async def close(self) -> None:
        return None


class LlamaCppEmbedder:
    """Dedicated GGUF embedding backend with llama.cpp GPU offload."""
    name = "llamacpp_embedding"
    is_local = True
    supports_embeddings = True

    def __init__(self, model_path: str, n_gpu_layers: int = -1, n_ctx: int = 2048):
        try:
            from llama_cpp import Llama, llama_supports_gpu_offload
        except ImportError as exc:
            raise BackendError("Install rama-platform's llama.cpp GGUF support to load this embedding model.") from exc
        if not llama_supports_gpu_offload():
            raise BackendError("The installed llama.cpp build has no GPU offload support.")
        path = Path(model_path).expanduser()
        if not path.is_absolute() or not path.is_file() or path.suffix.lower() != ".gguf":
            raise BackendError(f"GGUF embedding model not found: {path}")
        self.model_path = str(path)
        self.n_gpu_layers = int(n_gpu_layers)
        self._lock = threading.Lock()
        try:
            self._llm = Llama(model_path=self.model_path, embedding=True,
                              n_gpu_layers=self.n_gpu_layers, n_ctx=int(n_ctx), verbose=False)
        except Exception as exc:
            raise BackendError(f"Could not load GGUF embedding model on GPU: {exc}") from exc
        metadata = self._llm.metadata
        arch = str(metadata.get("general.architecture") or "")
        self.dimensions = int(metadata.get(f"{arch}.embedding_length") or 0)
        self.max_seq_length = int(metadata.get(f"{arch}.context_length") or n_ctx)
        if not self.dimensions:
            raise BackendError("GGUF metadata does not declare an embedding dimension.")

    def info(self) -> dict[str, Any]:
        return {"backend": self.name, "model": self.model_path, "loaded": True,
                "dimensions": self.dimensions, "max_seq_length": self.max_seq_length,
                "device": "GPU", "gpu_layers": self.n_gpu_layers}

    def _embed(self, texts: list[str]) -> list[list[float]]:
        import math
        out: list[list[float]] = []
        with self._lock:
            for text in texts:
                vector = [float(value) for value in self._llm.embed(str(text))]
                norm = math.sqrt(sum(value * value for value in vector))
                if not norm or not math.isfinite(norm):
                    raise BackendError("GGUF model returned an invalid embedding vector.")
                out.append([value / norm for value in vector])
        return out

    async def embed(self, texts: list[str]) -> list[list[float]]:
        import asyncio
        return await asyncio.to_thread(self._embed, list(texts))

    async def close(self) -> None:
        self._llm.close()


# ---------------------------------------------------------------------------
# factory
# ---------------------------------------------------------------------------

BACKEND_TYPES = ("echo", "ollama", "openai", "anthropic", "gemini", "llamacpp", "llamacpp_embedding",
                 "transformers", "sentence_transformers", "rama", "daemon")



class DaemonBackend(ModelBackend):
    """Thin client for the shared rama-runtime daemon (JSON-lines unix socket)."""
    name = "daemon"
    is_local = True

    def __init__(self, socket_path, project_root):
        self.sock_path = socket_path or str(project_root / "runtime" / "rama-runtime.sock")

    def _call(self, cmd, timeout=10.0, stream=False):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(timeout)
        try:
            s.connect(self.sock_path)
            s.sendall((json.dumps(cmd, ensure_ascii=False) + "\n").encode())
            if stream:
                return s
            buf = b""
            while b"\n" not in buf and len(buf) < 8 * 1024 * 1024:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
            return json.loads(buf.split(b"\n", 1)[0].decode() or "{}")
        except Exception:
            s.close()
            raise

    def _status(self):
        try:
            return self._call({"cmd": "status"}, 5)
        except Exception:
            return {}

    def info(self):
        st = self._status()
        cfg = st.get("config_path") or ""
        return {"backend": self.name, "model": Path(cfg).stem or "daemon",
                "loaded": st.get("status") == "ready"}

    async def health(self):
        st = self._status()
        return {"ok": st.get("status") == "ready", "daemon": st.get("status")}

    def stream(self, messages, params, cancel):
        import uuid
        rid = uuid.uuid4().hex

        def factory():
            cfg = {"max_new_tokens": params.max_new_tokens,
                   "temperature": params.temperature, "top_p": params.top_p,
                   "messages": [{"role": m.role, "content": message_text(m)} for m in messages]}
            s = None
            try:
                s = self._call({"cmd": "generate_stream", "id": rid,
                                "prompt": "", "config": cfg}, timeout=600, stream=True)
                buf = b""
                while not cancel.is_set():
                    try:
                        chunk = s.recv(65536)
                    except TimeoutError:
                        break
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        if not line.strip():
                            continue
                        try:
                            ev = json.loads(line.decode())
                        except Exception:
                            ev = None
                        if ev is None:
                            continue
                        t = ev.get("type")
                        if t == "token":
                            yield str(ev.get("text") or "")
                        elif t == "error":
                            raise BackendError(str(ev.get("error") or "daemon error"))
                        elif t == "done":
                            return
            finally:
                if s is not None:
                    try:
                        s.sendall((json.dumps({"cmd": "cancel", "id": rid}) + "\n").encode())
                    except Exception:
                        pass
                    s.close()
        return iterate_in_thread(factory, cancel)

    async def embed(self, texts):
        raise BackendError("daemon backend does not provide embeddings.")

    async def close(self):
        return None


def build_backend(kind: str, config: dict[str, Any], allowed_hosts: list[str],
                  project_root: Path) -> ModelBackend:
    kind = (kind or "echo").strip().casefold()
    if kind == "gguf":
        kind = "llamacpp"
    if kind == "echo":
        return EchoBackend()
    if kind == "ollama":
        url = validate_backend_url(config.get("base_url") or "http://127.0.0.1:11434", allowed_hosts)
        model = str(config.get("model") or config.get("path") or "").strip()
        if not model:
            raise BackendError("Ollama backend needs a model name (e.g. llama3.2:3b).")
        return OllamaBackend(url, model, config.get("embedding_model"),
                             keep_alive=config.get("keep_alive", -1))
    if kind == "openai":
        url = validate_backend_url(str(config.get("base_url") or ""), allowed_hosts)
        model = str(config.get("model") or "").strip()
        if not model:
            raise BackendError("OpenAI-compatible backend needs a model id.")
        return OpenAICompatBackend(url, model, config.get("api_key"), config.get("embedding_model"))
    if kind in {"anthropic", "gemini"}:
        default_url = ("https://api.anthropic.com" if kind == "anthropic"
                       else "https://generativelanguage.googleapis.com")
        url = validate_backend_url(str(config.get("base_url") or default_url), allowed_hosts)
        model = str(config.get("model") or "").strip()
        if not model:
            raise BackendError(f"{kind.title()} backend needs a model id.")
        return NativeProviderBackend(kind, url, model, str(config.get("api_key") or ""))

    def local(p: str | None) -> str | None:
        return resolve_project_path(p, project_root)

    if kind == "llamacpp":
        return LlamaCppBackend(local(config.get("path") or config.get("model")) or "",
                               int(config.get("context_length") or 8192),
                               int(config.get("n_gpu_layers", -1)), local(config.get("embedding_model")))
    if kind == "llamacpp_embedding":
        model_path = local(config.get("model") or config.get("path"))
        if not model_path:
            raise BackendError("llamacpp_embedding needs a local GGUF model path.")
        return LlamaCppEmbedder(model_path, int(config.get("n_gpu_layers", -1)),
                                int(config.get("n_ctx") or 2048))
    if kind == "transformers":
        return TransformersBackend(str(config.get("path") or config.get("model")), str(config.get("device") or "auto"),
                                   config.get("revision"), bool(config.get("trust_remote_code", False)),
                                   local(config.get("adapter_path")))
    if kind == "daemon":
        return DaemonBackend(config.get("socket"), project_root)
    if kind == "sentence_transformers":
        model = str(config.get("model") or (project_root / "default_embedding_model"))
        model_path = Path(model).expanduser()
        if not model_path.is_absolute():
            project_model_path = project_root / model_path
            if project_model_path.exists():
                model = str(project_model_path)
        return SentenceTransformerEmbedder(model, str(config.get("device") or "cpu"))
    if kind == "rama":
        return RamaEngineBackend(str(config.get("engine") or "llama_cpp"),
                                 local(config.get("path")) or str(config.get("model")), config)
    raise BackendError(f"Unknown backend '{kind}'. Choose one of: {', '.join(BACKEND_TYPES)}.")


def resolve_project_path(path: str | None, project_root: Path) -> str | None:
    """Resolve a local model path relative to the project when not absolute."""
    if not path:
        return None
    expanded = Path(path).expanduser()
    return str(expanded if expanded.is_absolute() else project_root / expanded)
