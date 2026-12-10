"""MLX engine — Apple Silicon optimized inference via mlx-lm."""
from __future__ import annotations

from typing import Any, Iterator

from ..contracts import (
    EngineCapabilities, GenerationConfig, ModelInfo, StreamEvent,
)
from .base import result, stream_done


class MLXEngine:
    name = "mlx"

    def __init__(self) -> None:
        self._model: Any = None
        self._tokenizer: Any = None
        self._info: ModelInfo | None = None

    def capabilities(self) -> EngineCapabilities:
        # Only meaningful on Apple Silicon; availability checked at runtime.
        return EngineCapabilities(
            text_generation=True, streaming=True, cancellation=True,
            formats=["mlx", "safetensors"], remote=True, gpu=["metal"],
        )

    def health_check(self) -> dict[str, Any]:
        try:
            import mlx.core  # noqa: F401
            import mlx_lm  # noqa: F401
            return {"ok": True}
        except ImportError as e:
            return {"ok": False, "error": str(e)}

    def load_model(self, model: ModelInfo, config: dict[str, Any] | None = None) -> ModelInfo:
        from mlx_lm import load as mlx_load
        self.unload_model()
        self._model, self._tokenizer = mlx_load(model.source)
        info = ModelInfo(
            model_id=model.model_id, name=model.name or model.source,
            source=model.source, engine=self.name,
            format=model.format or "mlx", device="metal", loaded=True,
        )
        self._info = info
        return info

    def unload_model(self) -> None:
        self._model = None
        self._tokenizer = None
        self._info = None

    def is_loaded(self) -> bool:
        return self._model is not None

    def model_info(self) -> ModelInfo | None:
        return self._info

    def generate(self, prompt: str, config: GenerationConfig | None = None):
        from mlx_lm import generate as mlx_generate
        if not self._model:
            raise RuntimeError("mlx: no model loaded")
        cfg = config or GenerationConfig()
        from ..contracts import GenerationResult
        from mlx_lm.sample_utils import make_sampler
        sampler = make_sampler(temp=cfg.temperature, top_p=cfg.top_p)
        text = mlx_generate(self._model, self._tokenizer, prompt=prompt,
                            max_tokens=cfg.max_new_tokens, sampler=sampler)
        return GenerationResult(text=text, engine=self.name,
                                model_id=self._info.model_id if self._info else "")

    def generate_stream(self, prompt: str, config: GenerationConfig | None = None) -> Iterator[StreamEvent]:
        from mlx_lm import stream_generate
        if not self._model:
            raise RuntimeError("mlx: no model loaded")
        cfg = config or GenerationConfig()
        for chunk in stream_generate(self._model, self._tokenizer, prompt=prompt,
                                     max_tokens=cfg.max_new_tokens):
            token = getattr(chunk, "text", "")
            if token:
                yield StreamEvent(kind="token", text=token)
        yield stream_done(self.name, self._info.model_id if self._info else "")

    def cancel_generation(self) -> None:
        pass
