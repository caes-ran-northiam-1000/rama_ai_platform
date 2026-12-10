"""Generic Transformers text-generation adapter for the Rama orchestrator."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from rama_slm.model.inference_engine import (
    GenerationSettings,
    InferenceEngine,
    load_transformers_base,
)


class TransformersGenerator:
    """Run compatible causal or encoder-decoder text models through shared inference."""

    def __init__(
        self,
        model_reference: str | Path,
        device: str = "auto",
        adapter_path: str | Path | None = None,
        generation_config: dict | None = None,
        precision: str = "auto",
        trust_remote_code: bool = False,
        revision: str | None = None,
        engine: InferenceEngine | None = None,
    ):
        self.model_reference = str(model_reference)
        self.model_path = Path(self.model_reference)
        self.generation_config = generation_config or {}
        def base_loader(reference, requested_device, requested_precision):
            return load_transformers_base(
                reference,
                requested_device,
                requested_precision,
                trust_remote_code=trust_remote_code,
                revision=revision,
            )

        self.engine = engine or InferenceEngine(base_loader=base_loader)
        self.engine.load_base(self.model_reference, device, precision)
        if adapter_path is not None:
            self.engine.load_adapter(str(adapter_path))
            self.engine.set_adapter_enabled(True)
        self.device_fallback_note = None
        self.last_generation_info: dict[str, Any] = {}

    @property
    def model(self):
        return self.engine.model

    @property
    def tokenizer(self):
        return self.engine.tokenizer

    @property
    def device(self) -> str:
        return self.engine.device

    @property
    def precision(self) -> str:
        return self.engine.precision

    @property
    def adapter_path(self) -> Path | None:
        return self.engine.adapter_path

    def generate(
        self,
        messages: list[dict[str, str]],
        max_new_tokens: int = 1024,
        do_sample: bool = True,
        temperature: float = 0.7,
        top_k: int = 50,
        top_p: float = 0.9,
        repetition_penalty: float = 1.05,
        min_p: float = 0.0,
        enable_thinking: bool = False,
    ) -> str:
        settings = GenerationSettings(
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            max_new_tokens=max_new_tokens,
            repetition_penalty=repetition_penalty,
            do_sample=do_sample,
            context_length=int(self.generation_config.get("context_length", 8192)),
            min_p=min_p,
            thinking_mode="on" if enable_thinking else "off",
        )
        result = self.engine.generate(messages, settings)
        self.last_generation_info = {
            "model": self.model_reference,
            "adapter": str(self.adapter_path) if self.adapter_path else None,
            "device": self.device,
            "precision": self.precision,
            "generated_tokens": result.generated_tokens,
            "elapsed_seconds": result.elapsed_seconds,
            "tokens_per_second": result.tokens_per_second,
            "settings": result.settings.__dict__,
        }
        return result.text

    def unload(self) -> None:
        self.engine.unload()
