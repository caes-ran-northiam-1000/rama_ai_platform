"""Transformers and PEFT inference engine (shared by webapp, RCS, api_rama)."""
from __future__ import annotations

import gc
import json
import re
import threading
import time
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from rama_slm.model_interface import (
    GenerationResult,
    GenerationSettings,
    InferenceError,
    ModelLoadError,
)

@dataclass(frozen=True)
class LoadedBase:
    model: Any
    tokenizer: Any
    device: str
    precision: str


BaseLoader = Callable[[str, str, str], LoadedBase]
AdapterLoader = Callable[[Any, Path], Any]

_HF_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?$")
_MODEL_WEIGHT_FILES = (
    "model.safetensors",
    "model.safetensors.index.json",
    "pytorch_model.bin",
    "pytorch_model.bin.index.json",
)
_ADAPTER_WEIGHT_FILES = ("adapter_model.safetensors", "adapter_model.bin")


def validate_model_reference(value: str) -> str:
    reference = value.strip()
    if not reference:
        raise ValueError("Enter a local model directory or Hugging Face model ID.")
    path = Path(reference).expanduser()
    if path.exists():
        if not path.is_dir():
            raise ValueError(f"Base model path is not a directory: {path}")
        if not (path / "config.json").is_file():
            raise ValueError(f"Base model directory is missing config.json: {path}")
        if not any((path / name).is_file() for name in _MODEL_WEIGHT_FILES):
            raise ValueError(
                f"No supported model weights were found in {path}. "
                "Expected safetensors or a Transformers PyTorch checkpoint."
            )
        return str(path.resolve())
    if path.is_absolute() or reference.startswith((".", "~")):
        raise ValueError(f"Base model directory does not exist: {path}")
    if not _HF_ID.fullmatch(reference):
        raise ValueError("Enter a valid Hugging Face model ID such as organization/model.")
    return reference


def validate_adapter_directory(value: str) -> tuple[Path, dict[str, Any]]:
    raw_path = value.strip()
    if not raw_path:
        raise ValueError("Select an adapter directory first.")
    path = Path(raw_path).expanduser()
    if not path.is_dir():
        raise ValueError(f"Adapter directory does not exist: {path}")
    config_path = path / "adapter_config.json"
    if not config_path.is_file():
        raise ValueError(
            "This is not a PEFT adapter directory: adapter_config.json is missing. "
            "Full model checkpoints cannot be attached as adapters."
        )
    weight_path = next(
        (path / name for name in _ADAPTER_WEIGHT_FILES if (path / name).is_file()),
        None,
    )
    if weight_path is None:
        raise ValueError(
            "Adapter weights are missing. Expected adapter_model.safetensors "
            "or adapter_model.bin."
        )
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read adapter_config.json: {exc}") from exc
    peft_type = config.get("peft_type")
    if not isinstance(peft_type, str) or not peft_type.strip():
        raise ValueError("adapter_config.json has no valid peft_type; this adapter is unsupported.")
    return path.resolve(), config


def resolve_device(torch: Any, requested: str) -> str:
    choice = requested.casefold()
    if choice == "auto":
        if torch.cuda.is_available():
            return "cuda"
        mps = getattr(getattr(torch, "backends", None), "mps", None)
        if mps is not None and mps.is_available():
            return "mps"
        return "cpu"
    if choice == "cuda" and not torch.cuda.is_available():
        raise ModelLoadError("CUDA was selected, but no CUDA device is available.")
    if choice == "mps":
        mps = getattr(getattr(torch, "backends", None), "mps", None)
        if mps is None or not mps.is_available():
            raise ModelLoadError("MPS was selected, but it is not available on this system.")
    if choice not in {"cpu", "cuda", "mps"}:
        raise ModelLoadError(f"Unsupported inference device: {requested}")
    return choice


def torch_dtype(torch: Any, device: str, requested: str) -> tuple[Any, str]:
    choice = requested.casefold()
    if choice == "auto":
        if device == "cuda" and torch.cuda.is_bf16_supported():
            choice = "bf16"
        elif device in {"cuda", "mps"}:
            choice = "fp16"
        else:
            choice = "fp32"
    if choice == "fp16" and device == "cpu":
        raise ModelLoadError("FP16 is not enabled for CPU inference; select FP32 or Auto.")
    if choice == "fp16" and device == "cuda":
        return torch.float16, "FP16"
    if choice == "fp16" and device == "mps":
        return torch.float16, "FP16"
    if choice == "bf16":
        if device == "mps":
            raise ModelLoadError("BF16 is not supported by this MPS inference path.")
        if device == "cuda" and not torch.cuda.is_bf16_supported():
            raise ModelLoadError("This CUDA device does not support BF16.")
        return torch.bfloat16, "BF16"
    if choice == "fp32":
        return torch.float32, "FP32"
    raise ModelLoadError(f"Unsupported precision: {requested}")


def load_transformers_base(
    model_reference: str,
    requested_device: str,
    requested_precision: str,
    *,
    trust_remote_code: bool = False,
    revision: str | None = None,
) -> LoadedBase:
    try:
        import torch
        from transformers import AutoConfig, AutoModelForCausalLM, AutoModelForSeq2SeqLM, AutoTokenizer
    except ImportError as exc:
        raise ModelLoadError(
            "Model loading requires PyTorch and Transformers. Install the model-tester dependencies."
        ) from exc

    device = resolve_device(torch, requested_device)
    dtype, precision = torch_dtype(torch, device, requested_precision)
    load_options = {"trust_remote_code": trust_remote_code}
    if revision:
        load_options["revision"] = revision
    try:
        model_config = AutoConfig.from_pretrained(
            model_reference,
            **load_options,
        )
        tokenizer = AutoTokenizer.from_pretrained(
            model_reference,
            **load_options,
        )
        model_class = (
            AutoModelForSeq2SeqLM
            if getattr(model_config, "is_encoder_decoder", False)
            else AutoModelForCausalLM
        )
        model = model_class.from_pretrained(
            model_reference,
            config=model_config,
            dtype=dtype,
            low_cpu_mem_usage=True,
            **load_options,
        )
        model.to(device)
        model.eval()
    except Exception as exc:
        raise ModelLoadError(
            f"Could not load base model '{model_reference}' on {device} ({precision}): {exc}"
        ) from exc
    return LoadedBase(model=model, tokenizer=tokenizer, device=device, precision=precision)


def load_peft_adapter(model: Any, adapter_path: Path) -> Any:
    try:
        from peft import PeftConfig, PeftModel, PeftType
    except ImportError as exc:
        raise ModelLoadError(
            "Loading PEFT adapters requires PEFT. Install the model-tester dependencies."
        ) from exc
    try:
        peft_config = PeftConfig.from_pretrained(str(adapter_path))
        if peft_config.peft_type not in set(PeftType):
            raise ValueError(f"Unsupported PEFT adapter type: {peft_config.peft_type}")
        return PeftModel.from_pretrained(
            model,
            str(adapter_path),
            is_trainable=False,
        )
    except Exception as exc:
        raise ModelLoadError(f"Could not load PEFT adapter '{adapter_path}': {exc}") from exc


def _context_limit(model: Any, tokenizer: Any) -> int | None:
    config = getattr(model, "config", None)
    nested = getattr(config, "text_config", None)
    for candidate in (nested, config):
        if candidate is None:
            continue
        for key in ("max_position_embeddings", "n_positions", "max_sequence_length"):
            value = getattr(candidate, key, None)
            if isinstance(value, int) and 0 < value < 10_000_000:
                return value
    value = getattr(tokenizer, "model_max_length", None)
    if isinstance(value, int) and 0 < value < 10_000_000:
        return value
    return None


class _EventStoppingCriteria:
    def __init__(self, stop_event: threading.Event):
        self.stop_event = stop_event

    def __call__(self, input_ids: Any, scores: Any, **kwargs: Any) -> bool:
        del input_ids, scores, kwargs
        return self.stop_event.is_set()


class InferenceEngine:
    """Owns the loaded Transformers model and serializes all model operations."""

    def __init__(
        self,
        base_loader: BaseLoader = load_transformers_base,
        adapter_loader: AdapterLoader = load_peft_adapter,
    ):
        self._base_loader = base_loader
        self._adapter_loader = adapter_loader
        self._lock = threading.RLock()
        self.model: Any | None = None
        self.tokenizer: Any | None = None
        self.base_reference = ""
        self.adapter_path: Path | None = None
        self.adapter_enabled = False
        self.device = ""
        self.precision = ""

    @property
    def is_loaded(self) -> bool:
        return self.model is not None and self.tokenizer is not None

    @property
    def has_adapter(self) -> bool:
        return self.adapter_path is not None

    @property
    def active_configuration(self) -> str:
        if self.adapter_enabled and self.adapter_path is not None:
            return "BASE MODEL + ADAPTER"
        return "BASE MODEL"

    def get_model_info(self) -> dict[str, str | None]:
        model_type = getattr(getattr(self.model, "config", None), "model_type", None)
        # Real context ceiling: HF config first, then llama.cpp GGUF metadata,
        # then tokenizer fallback — resolve_context_length reads these keys.
        ctx = _context_limit(getattr(self, "model", None), getattr(self, "tokenizer", None))
        n_ctx_train = None
        meta = getattr(getattr(self, "model", None), "metadata", None)
        if isinstance(meta, dict):
            for k, v in meta.items():
                lk = str(k).lower()
                if ("context_length" in lk or "n_ctx_train" in lk) and isinstance(v, int) and v > 0:
                    n_ctx_train = v if n_ctx_train is None else max(n_ctx_train, v)
        if ctx is None:
            ctx = n_ctx_train
        return {
            "backend": "transformers",
            "model": self.base_reference or None,
            "architecture": str(model_type) if model_type else None,
            "adapter": str(self.adapter_path) if self.adapter_path else None,
            "max_position_embeddings": str(ctx) if ctx else None,
            "n_ctx_train": str(n_ctx_train) if n_ctx_train else None,
            "context_length": str(ctx) if ctx else None,
        }

    def prepare_generation_settings(
        self,
        settings: GenerationSettings,
        execution_mode: str,
        model_config: dict,
        generation_config: dict,
    ) -> GenerationSettings:
        model_type = getattr(getattr(self.model, "config", None), "model_type", "")
        if model_type != "qwen3":
            return replace(settings, thinking_mode="off")
        if settings.thinking_mode != "auto":
            return settings
        configured_thinking = model_config.get("thinking_mode", "adaptive")
        enable_thinking = (
            execution_mode == "deep"
            if configured_thinking in {"auto", "adaptive"}
            else configured_thinking == "on"
        )
        settings = replace(settings, thinking_mode="on" if enable_thinking else "off")
        if (
            settings.temperature == 0.7 and settings.top_p == 0.8
            and settings.top_k == 20 and settings.min_p == 0.0
        ):
            profile_name = "thinking" if enable_thinking else "non_thinking"
            profile = generation_config.get("qwen3_profiles", {}).get(profile_name, {})
            settings = replace(
                settings,
                temperature=float(profile.get("temperature", settings.temperature)),
                top_p=float(profile.get("top_p", settings.top_p)),
                top_k=int(profile.get("top_k", settings.top_k)),
                min_p=float(profile.get("min_p", settings.min_p)),
            )
        return settings

    def load_base(
        self,
        model_reference: str,
        device: str,
        precision: str,
        *,
        revision: str | None = None,
        trust_remote_code: bool = False,
    ) -> None:
        with self._lock:
            self._clear_state()
            reference = model_reference
            try:
                reference = validate_model_reference(model_reference)
                if revision or trust_remote_code:
                    loaded = self._base_loader(
                        reference,
                        device,
                        precision,
                        revision=revision,
                        trust_remote_code=trust_remote_code,
                    )
                else:
                    loaded = self._base_loader(reference, device, precision)
            except Exception as exc:
                self._clear_state()
                if isinstance(exc, ModelLoadError):
                    raise
                raise ModelLoadError(f"Could not load base model '{reference}': {exc}") from exc
            self.model = loaded.model
            self.tokenizer = loaded.tokenizer
            self.base_reference = reference
            self.device = loaded.device
            self.precision = loaded.precision

    def load_adapter(self, adapter_directory: str) -> None:
        with self._lock:
            if not self.is_loaded:
                raise ModelLoadError("Load a base model before loading an adapter.")
            try:
                path, config = validate_adapter_directory(adapter_directory)
                if config.get("base_model_name_or_path"):
                    expected_base = str(config["base_model_name_or_path"])
                    if Path(expected_base).exists() and Path(self.base_reference).exists():
                        if Path(expected_base).resolve() != Path(self.base_reference).resolve():
                            raise ModelLoadError(
                                "Adapter metadata names a different local base model: "
                                f"{expected_base}"
                            )
                base_model = self.model
                if self.adapter_path is not None:
                    base_model = self.model.unload()
                    self.model = base_model
                    self.adapter_path = None
                    self.adapter_enabled = False
                adapted_model = self._adapter_loader(base_model, path)
                if adapted_model is base_model:
                    raise ModelLoadError(
                        "The adapter loader returned the base model without an attached adapter."
                    )
                self.model = adapted_model
                self.adapter_path = path
            except Exception as exc:
                self._clear_state()
                if isinstance(exc, ModelLoadError):
                    raise ModelLoadError(
                        f"Adapter loading failed; the model was unloaded to prevent base-only fallback: {exc}"
                    ) from exc
                raise ModelLoadError(
                    f"Adapter loading failed; the model was unloaded to prevent base-only fallback: {exc}"
                ) from exc

    def unload_adapter(self) -> None:
        with self._lock:
            if self.adapter_path is None:
                return
            try:
                base_model = self.model.unload()
            except Exception as exc:
                self._clear_state()
                raise ModelLoadError(
                    f"Could not safely unload the adapter; the model was released: {exc}"
                ) from exc
            self.model = base_model
            self.adapter_path = None
            self.adapter_enabled = False
            self._empty_accelerator_cache()

    def set_adapter_enabled(self, enabled: bool) -> None:
        with self._lock:
            if enabled and self.adapter_path is None:
                raise InferenceError("Load a compatible adapter before enabling it.")
            self.adapter_enabled = bool(enabled)

    def unload(self) -> None:
        with self._lock:
            self._clear_state()
            gc.collect()
            self._empty_accelerator_cache()

    def _clear_state(self) -> None:
        self.model = None
        self.tokenizer = None
        self.base_reference = ""
        self.adapter_path = None
        self.adapter_enabled = False
        self.device = ""
        self.precision = ""
        gc.collect()
        self._empty_accelerator_cache()

    @staticmethod
    def _empty_accelerator_cache() -> None:
        import sys

        torch = sys.modules.get("torch")
        if torch is None:
            return
        try:
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            mps = getattr(getattr(torch, "backends", None), "mps", None)
            if mps is not None and mps.is_available():
                torch.mps.empty_cache()
        except (AttributeError, RuntimeError):
            pass

    @staticmethod
    def _prepare_inputs(
        tokenizer: Any,
        model: Any,
        messages: list[dict[str, str]],
        context_length: int,
        max_new_tokens: int,
        device: str,
        thinking_mode: str = "auto",
    ) -> tuple[dict[str, Any], int]:
        if hasattr(tokenizer, "apply_chat_template"):
            try:
                template_options = {}
                model_type = getattr(getattr(model, "config", None), "model_type", "")
                if model_type == "qwen3":
                    template_options["enable_thinking"] = thinking_mode == "on"
                encoded = tokenizer.apply_chat_template(
                    messages,
                    tokenize=True,
                    add_generation_prompt=True,
                    return_dict=True,
                    return_tensors="pt",
                    **template_options,
                )
            except (ValueError, TypeError, AttributeError):
                encoded = None
        else:
            encoded = None
        if encoded is None:
            prompt = "".join(
                f"{message['role'].capitalize()}: {message['content']}\n"
                for message in messages
            ) + "Assistant:"
            encoded = tokenizer(prompt, return_tensors="pt")
        if isinstance(encoded, Mapping):
            encoded = dict(encoded)
        else:
            encoded = {"input_ids": encoded}
        if "input_ids" not in encoded:
            raise InferenceError("Tokenizer did not return input_ids.")
        input_ids = encoded["input_ids"]
        allowed_context = min(context_length, _context_limit(model, tokenizer) or context_length)
        input_budget = allowed_context - max_new_tokens
        if input_budget < 1:
            raise InferenceError(
                f"Max new tokens ({max_new_tokens}) leaves no input space in the "
                f"configured context length ({allowed_context})."
            )
        if input_ids.shape[-1] > input_budget:
            input_ids = input_ids[..., -input_budget:]
            encoded["input_ids"] = input_ids
            if "attention_mask" in encoded:
                encoded["attention_mask"] = encoded["attention_mask"][..., -input_budget:]
        model_inputs = {
            key: value.to(device) if hasattr(value, "to") else value
            for key, value in encoded.items()
        }
        return model_inputs, int(model_inputs["input_ids"].shape[-1])

    def generate(
        self,
        messages: list[dict[str, str]],
        settings: GenerationSettings,
        stop_event: threading.Event | None = None,
    ) -> GenerationResult:
        settings.validate()
        # last turn may be "assistant" — that's the continue/prefill pattern
        # (server appends assistant_prefill after the user turn)
        if not messages or messages[-1].get("role") not in {"user", "assistant"}:
            raise InferenceError("Submit a non-empty user prompt before generating.")
        roles = [message.get("role") for message in messages]
        if roles and roles[0] == "system":
            roles = roles[1:]
        expected = "user"
        for role in roles:
            if role != expected:
                raise InferenceError(
                    "Conversation roles must alternate user/assistant/user/assistant. "
                    "A failed prompt is not added to chat history; clear the conversation "
                    "if this message came from an older app session."
                )
            expected = "assistant" if expected == "user" else "user"
        with self._lock:
            if not self.is_loaded:
                raise InferenceError("Load a base model before generating.")
            if self.adapter_enabled and self.adapter_path is None:
                raise InferenceError(
                    "Adapter use is enabled, but no adapter is loaded. "
                    "Load the adapter or disable the adapter toggle."
                )
            model = self.model
            tokenizer = self.tokenizer
            device = self.device
            configuration = self.active_configuration
            try:
                import torch
                from transformers import StoppingCriteriaList
            except ImportError as exc:
                raise InferenceError("Generation requires PyTorch and Transformers.") from exc
            inputs, prompt_tokens = self._prepare_inputs(
                tokenizer, model, messages, settings.context_length,
                settings.max_new_tokens, device, settings.thinking_mode,
            )
            criteria = StoppingCriteriaList(
                [_EventStoppingCriteria(stop_event)] if stop_event is not None else []
            )
            generation_options = {
                "max_new_tokens": settings.max_new_tokens,
                "do_sample": settings.do_sample,
                "repetition_penalty": settings.repetition_penalty,
                "num_beams": settings.num_beams,
                "stopping_criteria": criteria,
            }
            model_type = getattr(getattr(model, "config", None), "model_type", "")
            if settings.do_sample:
                generation_options.update({
                    "temperature": settings.temperature,
                    "top_p": settings.top_p,
                    "top_k": settings.top_k,
                })
                if model_type == "qwen3" and settings.min_p > 0:
                    generation_options["min_p"] = settings.min_p
            if getattr(tokenizer, "pad_token_id", None) is not None:
                generation_options["pad_token_id"] = tokenizer.pad_token_id
            if getattr(tokenizer, "eos_token_id", None) is not None:
                generation_options["eos_token_id"] = tokenizer.eos_token_id
            adapter_scope = (
                model.disable_adapter()
                if self.adapter_path is not None and not self.adapter_enabled
                else nullcontext()
            )
            started = time.perf_counter()
            try:
                with adapter_scope, torch.inference_mode():
                    output = model.generate(**inputs, **generation_options)
            except Exception as exc:
                raise InferenceError(
                    f"Generation failed using {configuration} on {device}: {exc}"
                ) from exc
            elapsed = time.perf_counter() - started
            output_ids = output[0]
            if getattr(getattr(model, "config", None), "is_encoder_decoder", False):
                generated_ids = output_ids
            else:
                generated_ids = output_ids[prompt_tokens:]
            generated_tokens = int(generated_ids.shape[-1])
            text = tokenizer.decode(generated_ids, skip_special_tokens=True).strip()
            stopped = stop_event.is_set() if stop_event is not None else False
            return GenerationResult(
                text=text,
                elapsed_seconds=elapsed,
                generated_tokens=generated_tokens,
                stopped=stopped,
                configuration=configuration,
                settings=settings,
            )


def messages_for_prompt(history: list[dict[str, str]], prompt: str) -> list[dict[str, str]]:
    messages = [dict(message) for message in history]
    messages.append({"role": "user", "content": prompt})
    return messages
