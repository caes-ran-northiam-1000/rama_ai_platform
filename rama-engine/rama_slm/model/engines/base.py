"""Base helpers shared by engine adapters."""
from __future__ import annotations

from ..contracts import EngineCapabilities, GenerationConfig, GenerationResult, ModelInfo, StreamEvent


def capabilities_to_dict(caps: EngineCapabilities) -> dict:
    return caps.__dict__


def map_generation_config(cfg: GenerationConfig | None) -> dict:
    """Translate unified config into engine kwargs; drops unsupported keys."""
    if cfg is None:
        return {}
    return {
        "max_tokens": cfg.max_new_tokens,
        "temperature": cfg.temperature,
        "top_p": cfg.top_p,
        "repetition_penalty": cfg.repetition_penalty,
        "stop": cfg.stop_sequences or None,
        "seed": cfg.seed,
    }


def result(text: str, cfg: GenerationConfig | None, engine: str, model_id: str,
           finish: str = "stop") -> GenerationResult:
    return GenerationResult(
        text=text, finish_reason=finish,
        tokens_generated=len(text.split()),
        applied_config=map_generation_config(cfg),
        engine=engine, model_id=model_id,
    )


def stream_done(engine: str, model_id: str) -> StreamEvent:
    return StreamEvent(kind="done", data={"engine": engine, "model_id": model_id})
