"""Loopback-only Ollama backend for Rama's shared model contract."""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import threading
import time
from urllib.parse import urlsplit

from rama_slm.model_interface import (
    GenerationResult,
    GenerationSettings,
    InferenceError,
    ModelLoadError,
)

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
_REQUEST_TIMEOUT = 10
_STREAM_TIMEOUT = 1
_MAX_IDLE_SECONDS = 300


def _parse_base_url(base_url: str) -> tuple[str, int]:
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("Ollama base URL must be non-empty text.")
    try:
        parsed = urlsplit(base_url)
        hostname = parsed.hostname
        port = parsed.port if parsed.port is not None else 80
    except ValueError as exc:
        raise ValueError(f"Invalid Ollama base URL: {exc}") from exc
    if (
        parsed.scheme != "http"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Ollama must use a plain HTTP loopback base URL without a path or credentials.")
    try:
        is_loopback = hostname.casefold() == "localhost" or ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        raise ValueError("Ollama connections are restricted to localhost or a loopback IP address.")
    if not 1 <= port <= 65535:
        raise ValueError("Ollama port must be between 1 and 65535.")
    return hostname, port


class OllamaModelBackend:
    """Use a local Ollama daemon without importing model-framework packages."""

    def __init__(self, base_url: str = DEFAULT_OLLAMA_URL):
        if not isinstance(base_url, str):
            raise ValueError("Ollama base URL must be non-empty text.")
        self.base_url = base_url.rstrip("/")
        self._host, self._port = _parse_base_url(base_url)
        self._lock = threading.RLock()
        self._base_reference = ""
        self._architecture: str | None = None

    @property
    def is_loaded(self) -> bool:
        return bool(self._base_reference)

    @property
    def active_configuration(self) -> str:
        return "OLLAMA MODEL SELECTED" if self.is_loaded else "NO MODEL"

    @property
    def device(self) -> str:
        return "server-managed" if self.is_loaded else ""

    @property
    def precision(self) -> str:
        return "server-managed" if self.is_loaded else ""

    @property
    def base_reference(self) -> str:
        return self._base_reference

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        return http.client.HTTPConnection(self._host, self._port, timeout=timeout)

    def _post_json(self, path: str, payload: dict) -> dict:
        connection = self._connection(_REQUEST_TIMEOUT)
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            connection.request(
                "POST",
                path,
                body=body,
                headers={"Content-Type": "application/json", "Connection": "close"},
            )
            response = connection.getresponse()
            raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise ModelLoadError("Ollama response exceeded the 4 MiB safety limit.")
            if response.status < 200 or response.status >= 300:
                detail = raw.decode("utf-8", errors="replace").strip()
                raise ModelLoadError(
                    f"Ollama returned HTTP {response.status}: {detail or response.reason}"
                )
            try:
                result = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ModelLoadError(f"Ollama returned an invalid JSON response: {exc}") from exc
            if not isinstance(result, dict):
                raise ModelLoadError("Ollama returned a non-object JSON response.")
            if result.get("error"):
                raise ModelLoadError(f"Ollama: {result['error']}")
            return result
        except (OSError, http.client.HTTPException) as exc:
            raise ModelLoadError(
                f"Could not reach local Ollama at {self.base_url}: {exc}"
            ) from exc
        finally:
            connection.close()

    def load_base(self, model_reference: str, device: str, precision: str) -> None:
        if not isinstance(model_reference, str):
            raise ModelLoadError("Enter an installed Ollama model name or tag.")
        reference = model_reference.strip()
        if not reference:
            raise ModelLoadError("Enter an installed Ollama model name or tag.")
        if not isinstance(device, str) or not isinstance(precision, str):
            raise ModelLoadError("Device and precision selections must be text.")
        if device not in {"auto", "cpu", "mps", "cuda"}:
            raise ModelLoadError(f"Unsupported device selection: {device}")
        if precision.casefold() not in {"auto", "fp32", "fp16", "bf16"}:
            raise ModelLoadError(f"Unsupported precision selection: {precision}")
        with self._lock:
            self._base_reference = ""
            self._architecture = None
            try:
                result = self._post_json("/api/show", {"model": reference})
            except ModelLoadError as exc:
                raise ModelLoadError(
                    f"Could not select Ollama model '{reference}'. Check that the local Ollama "
                    f"daemon is running and the model is installed. {exc}"
                ) from exc
            model_info = result.get("model_info")
            architecture = model_info.get("general.architecture") if isinstance(model_info, dict) else None
            self._architecture = architecture if isinstance(architecture, str) else None
            self._base_reference = reference

    def load_adapter(self, adapter_directory: str) -> None:
        del adapter_directory
        raise ModelLoadError("The Ollama backend does not support PEFT adapter directories.")

    def set_adapter_enabled(self, enabled: bool) -> None:
        if enabled:
            raise InferenceError("The Ollama backend does not support PEFT adapters.")

    def prepare_generation_settings(
        self,
        settings: GenerationSettings,
        execution_mode: str,
        model_config: dict,
        generation_config: dict,
    ) -> GenerationSettings:
        del execution_mode, model_config, generation_config
        return settings

    def get_model_info(self) -> dict[str, str | None]:
        return {
            "backend": "ollama",
            "model": self._base_reference or None,
            "architecture": self._architecture,
            "adapter": None,
        }

    @staticmethod
    def _validate_messages(messages: list[dict[str, str]]) -> None:
        if (
            not isinstance(messages, list)
            or not messages
            or any(not isinstance(message, dict) for message in messages)
            or messages[-1].get("role") != "user"
        ):
            raise InferenceError("Submit a non-empty user prompt before generating.")
        roles = [message.get("role") for message in messages]
        if roles and roles[0] == "system":
            roles = roles[1:]
        expected = "user"
        for role in roles:
            if role != expected:
                raise InferenceError(
                    "Conversation roles must alternate user/assistant/user/assistant."
                )
            expected = "assistant" if expected == "user" else "user"
        if any(not isinstance(message.get("content"), str) for message in messages):
            raise InferenceError("Every conversation message must contain text.")

    def generate(
        self,
        messages: list[dict[str, str]],
        settings: GenerationSettings,
        stop_event: threading.Event | None = None,
    ) -> GenerationResult:
        settings.validate()
        self._validate_messages(messages)
        if settings.num_beams != 1:
            raise InferenceError("Ollama does not support beam search; set num_beams to 1.")
        if stop_event is not None and stop_event.is_set():
            return GenerationResult("", 0.0, 0, True, self.active_configuration, settings)
        with self._lock:
            if not self.is_loaded:
                raise InferenceError("Load an Ollama model before generating.")
            model = self._base_reference
            configuration = self.active_configuration
        options = {
            "temperature": settings.temperature if settings.do_sample else 0,
            "top_p": settings.top_p,
            "top_k": settings.top_k,
            "min_p": settings.min_p,
            "repeat_penalty": settings.repetition_penalty,
            "num_predict": settings.max_new_tokens,
            "num_ctx": settings.context_length,
        }
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "options": options,
        }
        if settings.thinking_mode in {"on", "off"}:
            payload["think"] = settings.thinking_mode == "on"
        connection = self._connection(_STREAM_TIMEOUT)
        response = None
        started = time.monotonic()
        last_chunk = started
        parts: list[str] = []
        token_count = 0
        total_duration: float | None = None
        completed = False
        stopped = False
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            connection.request(
                "POST",
                "/api/chat",
                body=body,
                headers={"Content-Type": "application/json", "Connection": "close"},
            )
            response = connection.getresponse()
            if response.status < 200 or response.status >= 300:
                detail = response.read(1024 * 1024).decode("utf-8", errors="replace").strip()
                raise InferenceError(
                    f"Ollama returned HTTP {response.status}: {detail or response.reason}"
                )
            while True:
                if stop_event is not None and stop_event.is_set():
                    stopped = True
                    break
                try:
                    line = response.readline()
                except socket.timeout:
                    if time.monotonic() - last_chunk > _MAX_IDLE_SECONDS:
                        raise InferenceError("Ollama generation timed out without a response.")
                    continue
                if not line:
                    break
                last_chunk = time.monotonic()
                try:
                    chunk = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise InferenceError(f"Ollama returned invalid streaming JSON: {exc}") from exc
                if not isinstance(chunk, dict):
                    raise InferenceError("Ollama returned a non-object streaming response.")
                if chunk.get("error"):
                    raise InferenceError(f"Ollama: {chunk['error']}")
                message = chunk.get("message", {})
                content = message.get("content", "") if isinstance(message, dict) else ""
                if content:
                    if not isinstance(content, str):
                        raise InferenceError("Ollama returned non-text message content.")
                    parts.append(content)
                count = chunk.get("eval_count")
                if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                    token_count = count
                duration = chunk.get("total_duration")
                if isinstance(duration, int) and not isinstance(duration, bool) and duration > 0:
                    total_duration = duration / 1_000_000_000
                if chunk.get("done") is True:
                    completed = True
                    break
            if not stopped and not completed:
                raise InferenceError("Ollama ended the response before generation completed.")
        except (OSError, http.client.HTTPException) as exc:
            raise InferenceError(f"Could not complete local Ollama generation: {exc}") from exc
        finally:
            if response is not None:
                response.close()
            connection.close()
        elapsed = total_duration or max(time.monotonic() - started, 0.0)
        return GenerationResult(
            text="".join(parts).strip(),
            elapsed_seconds=elapsed,
            generated_tokens=token_count,
            stopped=stopped,
            configuration=configuration,
            settings=settings,
        )

    def unload(self) -> None:
        with self._lock:
            self._base_reference = ""
            self._architecture = None
