"""Ollama engine — remote/local Ollama server over HTTP."""
from __future__ import annotations

import json
import urllib.request
from typing import Any, Iterator

from ..contracts import (
    EngineCapabilities, GenerationConfig, ModelInfo, StreamEvent,
)
from .base import result, stream_done


class OllamaEngine:
    name = "ollama"

    def __init__(self, base_url: str = "http://127.0.0.1:11434") -> None:
        self.base_url = base_url.rstrip("/")
        self._model: str | None = None
        self._info: ModelInfo | None = None

    def _req(self, path: str, payload: dict | None = None, timeout: int = 30) -> Any:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=data,
            headers={"Content-Type": "application/json"}, method="POST" if data else "GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            text_generation=True, streaming=True, cancellation=True,
            formats=["ollama"], remote=True, gpu=["cuda", "metal"],
        )

    def health_check(self) -> dict[str, Any]:
        try:
            tags = self._req("/api/tags", timeout=5)
            return {"ok": True, "models": len(tags.get("models", []))}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def list_models(self) -> list[dict[str, Any]]:
        try:
            return self._req("/api/tags", timeout=10).get("models", [])
        except Exception:
            return []

    def load_model(self, model: ModelInfo, config: dict[str, Any] | None = None) -> ModelInfo:
        # Ollama loads on first generate; "load" = select + warm check.
        self._model = model.source
        self._info = ModelInfo(
            model_id=model.model_id, name=model.name or model.source,
            source=model.source, engine=self.name, format="ollama",
            remote=model.remote, loaded=True,
        )
        return self._info

    def unload_model(self) -> None:
        self._model = None
        self._info = None

    def is_loaded(self) -> bool:
        return self._model is not None

    def model_info(self) -> ModelInfo | None:
        return self._info

    def _payload(self, prompt: str, cfg: "GenerationConfig") -> dict[str, Any]:
        return {
            "model": self._model, "prompt": prompt, "stream": False,
            "options": {
                "num_predict": cfg.max_new_tokens, "temperature": cfg.temperature,
                "top_p": cfg.top_p, "repeat_penalty": cfg.repetition_penalty,
                "stop": cfg.stop_sequences or [], "seed": cfg.seed or -1,
            },
        }

    def generate(self, prompt: str, config: "GenerationConfig" | None = None):
        from ..contracts import GenerationResult
        if not self._model:
            raise RuntimeError("ollama: no model loaded")
        from ..contracts import GenerationConfig
        cfg = config or GenerationConfig()
        out = self._req("/api/generate", self._payload(prompt, cfg))
        text = out.get("response", "")
        return GenerationResult(
            text=text, engine=self.name,
            model_id=self._info.model_id if self._info else "",
        )

    def generate_stream(self, prompt: str, config: "GenerationConfig" | None = None) -> Iterator[StreamEvent]:
        if not self._model:
            raise RuntimeError("ollama: no model loaded")
        from ..contracts import GenerationConfig
        cfg = config or GenerationConfig()
        payload = self._payload(prompt, cfg)
        payload["stream"] = True
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            f"{self.base_url}/api/generate", data=data,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=300) as r:
            for line in r:
                line = line.strip()
                if not line:
                    continue
                chunk = json.loads(line)
                token = chunk.get("response", "")
                if token:
                    yield StreamEvent(kind="token", text=token)
                if chunk.get("done"):
                    break
        yield stream_done(self.name, self._info.model_id if self._info else "")

    def cancel_generation(self) -> None:
        pass  # Ollama has no cancel API; client abandons stream.
