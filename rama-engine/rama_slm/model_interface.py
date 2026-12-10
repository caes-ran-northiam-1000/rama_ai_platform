"""Model backend contract consumed by Rama application services."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


class ModelLoadError(RuntimeError):
    """A model backend could not activate the requested model."""


class InferenceError(RuntimeError):
    """The active model backend could not generate a response."""


@dataclass(frozen=True)
class GenerationSettings:
    temperature: float = 0.7
    top_p: float = 0.9
    top_k: int = 50
    max_new_tokens: int = 256
    repetition_penalty: float = 1.05
    do_sample: bool = True
    num_beams: int = 1
    context_length: int = 4096
    min_p: float = 0.0
    thinking_mode: str = "auto"

    def validate(self) -> None:
        if self.temperature <= 0:
            raise ValueError("Temperature must be greater than zero.")
        if not 0 < self.top_p <= 1:
            raise ValueError("Top P must be greater than zero and at most one.")
        if self.top_k < 0:
            raise ValueError("Top K must be zero or greater.")
        if self.max_new_tokens < 1:
            raise ValueError("Max new tokens must be at least one.")
        if self.repetition_penalty <= 0:
            raise ValueError("Repetition penalty must be greater than zero.")
        if self.num_beams < 1:
            raise ValueError("Number of beams must be at least one.")
        if self.context_length < 2:
            raise ValueError("Context length must be at least two tokens.")
        if not 0 <= self.min_p < 1:
            raise ValueError("Min P must be at least zero and less than one.")
        if self.thinking_mode not in {"auto", "on", "off"}:
            raise ValueError("Thinking mode must be auto, on, or off.")


@dataclass(frozen=True)
class GenerationResult:
    text: str
    elapsed_seconds: float
    generated_tokens: int
    stopped: bool
    configuration: str
    settings: GenerationSettings

    @property
    def tokens_per_second(self) -> float:
        if self.elapsed_seconds <= 0:
            return 0.0
        return self.generated_tokens / self.elapsed_seconds


@runtime_checkable
class ModelBackend(Protocol):
    """Capabilities required by Rama orchestration, independent of backend type."""

    @property
    def is_loaded(self) -> bool: ...

    @property
    def active_configuration(self) -> str: ...

    @property
    def device(self) -> str: ...

    @property
    def precision(self) -> str: ...

    @property
    def base_reference(self) -> str: ...

    def load_base(self, model_reference: str, device: str, precision: str) -> None: ...

    def prepare_generation_settings(
        self,
        settings: GenerationSettings,
        execution_mode: str,
        model_config: dict,
        generation_config: dict,
    ) -> GenerationSettings: ...

    def get_model_info(self) -> dict[str, str | None]: ...

    def generate(
        self,
        messages: list[dict[str, str]],
        settings: GenerationSettings,
        stop_event: threading.Event | None = None,
    ) -> GenerationResult: ...

    def unload(self) -> None: ...


@runtime_checkable
class AdapterCapableModelBackend(ModelBackend, Protocol):
    """Optional PEFT-style adapter operations supported by some backends."""

    @property
    def adapter_path(self) -> Path | None: ...

    def load_adapter(self, adapter_directory: str) -> None: ...

    def set_adapter_enabled(self, enabled: bool) -> None: ...