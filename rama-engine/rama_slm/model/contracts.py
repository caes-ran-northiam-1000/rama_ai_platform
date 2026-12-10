"""Unified inference-engine contract for Rama's four engines.

Every engine (llama.cpp, transformers, ollama, mlx) implements ModelEngine.
The application layer only ever sees these types — never backend internals.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator, Protocol, runtime_checkable


@dataclass
class EngineCapabilities:
    """What an engine can actually do — reported, never assumed."""
    text_generation: bool = False
    streaming: bool = False
    embeddings: bool = False
    cancellation: bool = False
    quantization: list[str] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)  # gguf, safetensors, pytorch, mlx, ollama
    remote: bool = False
    gpu: list[str] = field(default_factory=list)      # cuda, metal, mps
    max_context: int | None = None
    tool_calling: bool = False
    structured_output: bool = False


@dataclass
class ModelInfo:
    """Normalized metadata for a loaded or loadable model."""
    model_id: str
    name: str = ""
    source: str = ""               # local path, HF id, ollama name, remote ref
    engine: str = ""               # llama_cpp | transformers | ollama | mlx
    format: str = ""               # gguf | safetensors | pytorch | mlx | ollama
    architecture: str = ""
    quantization: str = ""
    parameter_count: int | None = None
    context_length: int | None = None
    device: str = ""
    loaded: bool = False
    remote: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class GenerationConfig:
    """Unified generation settings — one authoritative shape."""
    max_new_tokens: int = 512
    temperature: float = 0.7
    top_p: float = 0.9
    top_k: int = 40
    repetition_penalty: float = 1.0
    context_length: int = 4096
    stop_sequences: list[str] = field(default_factory=list)
    seed: int | None = None
    stream: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class GenerationResult:
    text: str
    finish_reason: str = "stop"
    tokens_generated: int = 0
    applied_config: dict[str, Any] = field(default_factory=dict)
    engine: str = ""
    model_id: str = ""


@dataclass
class StreamEvent:
    """One streaming token/event from an engine."""
    kind: str = "token"            # token | done | error | metadata
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class ModelEngine(Protocol):
    """Contract every inference engine must satisfy."""

    name: str  # engine identifier

    def capabilities(self) -> EngineCapabilities: ...
    def health_check(self) -> dict[str, Any]: ...
    def load_model(self, model: ModelInfo, config: dict[str, Any] | None = None) -> ModelInfo: ...
    def unload_model(self) -> None: ...
    def is_loaded(self) -> bool: ...
    def model_info(self) -> ModelInfo | None: ...
    def generate(self, prompt: str, config: GenerationConfig | None = None) -> GenerationResult: ...
    def generate_stream(self, prompt: str, config: GenerationConfig | None = None) -> Iterator[StreamEvent]: ...
    def cancel_generation(self) -> None: ...
