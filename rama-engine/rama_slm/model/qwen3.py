"""Qwen3 generator backed by Rama's shared Transformers inference engine."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from rama_slm.model.inference_engine import (
    GenerationSettings,
    InferenceEngine,
    ModelLoadError,
)


class Qwen3ModelBackend(InferenceEngine):
    """Transformers backend constrained to Qwen3 checkpoints."""

    def load_base(self, model_reference: str, device: str, precision: str) -> None:
        super().load_base(model_reference, device, precision)
        model_type = getattr(getattr(self.model, "config", None), "model_type", "")
        if model_type != "qwen3":
            self.unload()
            raise ModelLoadError(
                f"Expected a Qwen3 model, found model_type={model_type!r}."
            )


class Qwen3Generator:
    def __init__(
        self,
        model_path: str | Path,
        device: str = "auto",
        adapter_path: str | Path | None = None,
        generation_config: dict | None = None,
        engine: InferenceEngine | None = None,
    ):
        self.model_path = Path(model_path).expanduser().resolve()
        self.adapter_path = Path(adapter_path).expanduser().resolve() if adapter_path else None
        self.generation_config = generation_config or {}
        self.engine = engine or Qwen3ModelBackend()
        self.engine.load_base(str(self.model_path), device, "auto")
        model_type = getattr(getattr(self.engine.model, "config", None), "model_type", "")
        if model_type != "qwen3":
            self.engine.unload()
            raise ValueError(f"Expected a Qwen3 model, found model_type={model_type!r}.")
        if self.adapter_path is not None:
            self.engine.load_adapter(str(self.adapter_path))
            self.engine.set_adapter_enabled(True)
        self.device_fallback_note = None
        self.last_generation_info: dict[str, Any] = {}

    @staticmethod
    def is_ready(model_path: str | Path) -> bool:
        path = Path(model_path).expanduser()
        config_path = path / "config.json"
        if not path.is_dir() or not config_path.is_file():
            return False
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if config.get("model_type") != "qwen3":
            return False
        index_path = path / "model.safetensors.index.json"
        if index_path.is_file():
            try:
                shards = set(json.loads(index_path.read_text(encoding="utf-8")).get("weight_map", {}).values())
            except (OSError, json.JSONDecodeError, AttributeError):
                return False
            return bool(shards) and all((path / shard).is_file() for shard in shards)
        return any((path / name).is_file() for name in ("model.safetensors", "pytorch_model.bin"))

    @property
    def model(self):
        return self.engine.model

    @property
    def tokenizer(self):
        return self.engine.tokenizer

    @property
    def device(self) -> str:
        return self.engine.device

    def generate(
        self,
        messages: list[dict[str, str]],
        max_new_tokens: int = 1024,
        do_sample: bool = True,
        temperature: float | None = None,
        top_k: int | None = None,
        top_p: float | None = None,
        repetition_penalty: float | None = None,
        min_p: float | None = None,
        enable_thinking: bool | None = None,
    ) -> str:
        thinking_mode = str(self.generation_config.get("thinking_mode", "adaptive"))
        if enable_thinking is None:
            if thinking_mode == "on":
                enable_thinking = True
            elif thinking_mode == "off":
                enable_thinking = False
            else:
                latest_user = next(
                    (message.get("content", "") for message in reversed(messages) if message.get("role") == "user"),
                    "",
                )
                enable_thinking = len(latest_user.split()) >= 24 or any(
                    term in latest_user.casefold()
                    for term in ("compare", "critically", "analyze", "analyse", "comprehensive", "in depth")
                )
        settings = GenerationSettings(
            temperature=float(temperature if temperature is not None else self.generation_config.get("temperature", 0.7)),
            top_p=float(top_p if top_p is not None else self.generation_config.get("top_p", 0.8)),
            top_k=int(top_k if top_k is not None else self.generation_config.get("top_k", 20)),
            min_p=float(min_p if min_p is not None else self.generation_config.get("min_p", 0.0)),
            max_new_tokens=int(max_new_tokens),
            repetition_penalty=float(
                repetition_penalty if repetition_penalty is not None
                else self.generation_config.get("repetition_penalty", 1.05)
            ),
            do_sample=bool(do_sample),
            context_length=int(self.generation_config.get("context_length", 32768)),
            thinking_mode="on" if enable_thinking else "off",
        )
        result = self.engine.generate(messages, settings)
        self.last_generation_info = {
            "model": str(self.model_path),
            "adapter": str(self.adapter_path) if self.adapter_path else None,
            "device": self.device,
            "generated_tokens": result.generated_tokens,
            "elapsed_seconds": result.elapsed_seconds,
            "tokens_per_second": result.tokens_per_second,
            "settings": {
                **settings.__dict__,
                "thinking_mode": settings.thinking_mode,
            },
        }
        text = re.sub(r"<think\b[^>]*>.*?</think\s*>", "", result.text, flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"<think\b[^>]*>.*$", "", text, flags=re.IGNORECASE | re.DOTALL)
        return re.sub(r"</?think\s*>", "", text, flags=re.IGNORECASE).strip()

    def unload(self) -> None:
        self.engine.unload()
