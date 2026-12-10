"""Remote engine adapters — documented API contracts only.

Supported protocols:
- ollama: Ollama HTTP API (/api/generate, /api/tags) — local or remote URL.
- llama_server: llama.cpp server /completion + /v1/chat/completions (OpenAI-compatible).
- transformers/mlx remote: Rama-compatible JSON API {prompt, config} -> {text}.
  NOT arbitrary HF inference servers — requires a Rama remote shim.
"""
from __future__ import annotations

import json
import urllib.request
from typing import Any, Iterator

from ..contracts import GenerationConfig, ModelInfo, StreamEvent


class RemoteHTTPMixin:
    def __init__(self, base_url: str, api_key_env: str | None = None, timeout: int = 60) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout

    def _headers(self) -> dict:
        import os
        h = {"Content-Type": "application/json"}
        if self.api_key_env and os.environ.get(self.api_key_env):
            h["Authorization"] = f"Bearer {os.environ[self.api_key_env]}"
        return h

    def _post(self, path: str, payload: dict, stream: bool = False) -> Any:
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=json.dumps(payload).encode(),
            headers=self._headers(), method="POST")
        if stream:
            return urllib.request.urlopen(req, timeout=self.timeout)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read() or b"{}")


class RemoteLlamaServerEngine(RemoteHTTPMixin):
    """llama.cpp llama-server (OpenAI-compatible /v1/chat/completions)."""
    name = "llama_cpp_remote"

    def load_model(self, model: ModelInfo, config: dict | None = None) -> ModelInfo:
        self._model = model.source  # server-side model alias/path
        return ModelInfo(model_id=model.model_id, name=model.name, source=model.source,
                         engine=self.name, format="gguf", remote=True, loaded=True)

    def unload_model(self) -> None:
        self._model = None

    def is_loaded(self) -> bool:
        return getattr(self, "_model", None) is not None

    def model_info(self):
        return getattr(self, "_info", None)

    def generate(self, prompt, config: GenerationConfig | None = None):
        from ..contracts import GenerationResult
        cfg = config or GenerationConfig()
        msgs = prompt if isinstance(prompt, list) else [{"role": "user", "content": prompt}]
        out = self._post("/v1/chat/completions", {
            "model": self._model, "messages": msgs, "stream": False,
            "max_tokens": cfg.max_new_tokens, "temperature": cfg.temperature,
            "top_p": cfg.top_p, "stop": cfg.stop_sequences or None,
        })
        text = out["choices"][0]["message"]["content"]
        return GenerationResult(text=text, engine=self.name, model_id=self._model or "")

    def generate_stream(self, prompt, config: GenerationConfig | None = None) -> Iterator[StreamEvent]:
        cfg = config or GenerationConfig()
        msgs = prompt if isinstance(prompt, list) else [{"role": "user", "content": prompt}]
        r = self._post("/v1/chat/completions", {
            "model": self._model, "messages": msgs, "stream": True,
            "max_tokens": cfg.max_new_tokens, "temperature": cfg.temperature,
        }, stream=True)
        for line in r:
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                break
            try:
                chunk = json.loads(data)
                delta = chunk["choices"][0].get("delta", {})
                if delta.get("content"):
                    yield StreamEvent(kind="token", text=delta["content"])
            except Exception:
                continue
        yield StreamEvent(kind="done")

    def cancel_generation(self) -> None:
        pass

    def health_check(self) -> dict:
        try:
            with urllib.request.urlopen(f"{self.base_url}/health", timeout=5) as r:
                return {"ok": r.status == 200}
        except Exception as e:
            return {"ok": False, "error": str(e)}


class RemoteRamaEngine(RemoteHTTPMixin):
    """Rama-compatible remote serving API for transformers/mlx.

    Contract: POST {base}/generate {prompt|messages, config} -> {text}
    GET {base}/health -> {ok: true}
    This is a defined adapter — the remote side must implement the same
    contract (e.g. a Rama remote-shim service)."""
    name = "rama_remote"

    def load_model(self, model: ModelInfo, config: dict | None = None) -> ModelInfo:
        self._model = model.source
        self._info = ModelInfo(model_id=model.model_id, name=model.name, source=model.source,
                               engine=self.name, format=model.format, remote=True, loaded=True)
        return self._info

    def unload_model(self) -> None:
        self._model = None
        self._info = None

    def is_loaded(self) -> bool:
        return getattr(self, "_model", None) is not None

    def model_info(self):
        return getattr(self, "_info", None)

    def generate(self, prompt, config: GenerationConfig | None = None):
        from ..contracts import GenerationResult
        if not self._model:
            raise RuntimeError("remote: no model loaded")
        cfg = config or GenerationConfig()
        body = {"model": self._model,
                "prompt": prompt if isinstance(prompt, str) else "\n".join(
                    f"{m.get('role','user')}: {m.get('content','')}" for m in prompt),
                "config": {"max_new_tokens": cfg.max_new_tokens, "temperature": cfg.temperature,
                           "top_p": cfg.top_p}}
        out = self._post("/generate", body)
        return GenerationResult(text=out.get("text", ""), engine=self.name,
                                model_id=self._model)

    def generate_stream(self, prompt, config: GenerationConfig | None = None) -> Iterator[StreamEvent]:
        # Remote shim may support SSE; fall back to single-shot token event.
        res = self.generate(prompt, config)
        if res.text:
            yield StreamEvent(kind="token", text=res.text)
        yield StreamEvent(kind="done")

    def cancel_generation(self) -> None:
        pass

    def health_check(self) -> dict:
        try:
            with urllib.request.urlopen(f"{self.base_url}/health", timeout=5) as r:
                return {"ok": r.status == 200}
        except Exception as e:
            return {"ok": False, "error": str(e)}
