"""Training backend abstraction — verified capability, not scattered conditionals.

A backend declares what it can actually do (inspect/load/train/eval/export).
Compatibility is *verified* per model+config, never assumed from a config field.
The UI and Ground consult this registry instead of hardcoding families.
"""
from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .core import inspect_model, package_version, project_path


class TrainingBackend(Protocol):
    """Contract every training backend must satisfy. Unsupported operations
    must raise CapabilityError — never silently degrade."""

    backend_id: str

    def inspect_compatibility(self, model: dict, config: dict) -> dict:
        """Return {status, reasons[], capabilities{}} — status in
        identified|potentially_compatible|verified|unknown."""
        ...

    def estimate_resources(self, model: dict, dataset: dict, config: dict) -> dict:
        ...

    def build_train_command(self, experiment: dict) -> list[str]:
        ...


class CapabilityError(RuntimeError):
    pass


@dataclass(frozen=True)
class BackendCapabilities:
    methods: tuple[str, ...] = ()
    precision: tuple[str, ...] = ()
    quantization: tuple[str, ...] = ()
    hardware: tuple[str, ...] = ()
    resume: bool = False
    merge_export: bool = False


@dataclass
class TransformersPEFTBackend:
    """Transformers + PEFT LoRA backend — wraps scripts/finetune_rama.py.

    Verified scope: causal-LM architectures (ForCausalLM suffix or known
    causal model_type), LoRA method, fp32, cpu/mps/cuda, no quantization,
    no Ground-managed resume (trainer supports --resume-from-checkpoint via
    the legacy validated path only).
    """

    backend_id = "transformers_peft"
    capabilities = BackendCapabilities(
        methods=("lora",),
        precision=("fp32",),
        quantization=("none",),
        hardware=("cpu", "mps", "cuda"),
        resume=False,
        merge_export=False,
    )

    _CAUSAL_SUFFIX = "forcausallm"
    _KNOWN_CAUSAL = {
        "llama", "mistral", "mixtral", "gemma", "gemma2", "gemma3", "qwen2",
        "qwen3", "phi", "phi3", "phi4", "stablelm", "falcon", "internlm",
        "internlm2", "yi", "baichuan", "deepseek", "gpt2", "gpt_neox",
        "gptj", "gpt_neo", "opt", "bloom", "mpt", "starcoder", "codellama",
        "aya", "command_r", "olmo", "smollm", "granite", "exaone",
    }

    def _verified_causal(self, model: dict) -> bool:
        arch = str(model.get("architecture", "")).casefold()
        if arch.endswith(self._CAUSAL_SUFFIX):
            return True
        mt = str(model.get("model_type", "")).casefold()
        base = mt.split("_", 1)[0]
        return mt in self._KNOWN_CAUSAL or base in self._KNOWN_CAUSAL or any(
            mt.startswith(t) for t in self._KNOWN_CAUSAL)

    def inspect_compatibility(self, model: dict, config: dict) -> dict:
        reasons: list[str] = []
        caps = {"lora": False, "qlora": False, "full": False,
                "resume": self.capabilities.resume, "merge_export": False}
        if not model.get("available"):
            return {"status": "unknown", "reasons": ["model weights/config missing"],
                    "capabilities": caps}
        if not self._verified_causal(model):
            return {"status": "unknown",
                    "reasons": [f"unverified architecture {model.get('architecture')!r}"],
                    "capabilities": caps}
        method = str(config.get("method", "lora")).casefold()
        if method not in self.capabilities.methods:
            reasons.append(f"method {method!r} unsupported (only lora)")
        precision = str(config.get("precision", "fp32")).casefold()
        if precision not in self.capabilities.precision:
            reasons.append(f"precision {precision!r} unsupported (only fp32)")
        quant = str(config.get("quantization", "none")).casefold()
        if quant != "none":
            reasons.append("quantized training unsupported")
        device = str(config.get("device", "cpu")).casefold()
        if device not in self.capabilities.hardware:
            reasons.append(f"device {device!r} unsupported")
        caps["lora"] = not reasons
        status = "verified" if not reasons else "potentially_compatible"
        return {"status": status, "reasons": reasons, "capabilities": caps}

    def estimate_resources(self, model: dict, dataset: dict, config: dict) -> dict:
        """Rough but honest estimate — labeled approximate, not measured."""
        params = model.get("num_parameters") or model.get("hidden_size", 0) * model.get("num_hidden_layers", 0)
        seq = int(config.get("max_seq_length") or 2048)
        batch = int(config.get("batch_size") or 1)
        accum = int(config.get("gradient_accumulation_steps") or 1)
        epochs = float(config.get("epochs") or 1)
        records = dataset.get("splits", {}).get("train", {}).get("records", 0)
        steps = max(1, int(records / max(1, batch * accum)) * int(epochs)) if records else None
        return {
            "approximate": True,
            "optimizer_steps": steps,
            "effective_batch": batch * accum,
            "notes": ["token-level memory not modeled; treat as order-of-magnitude"],
        }

    def build_train_command(self, experiment: dict) -> list[str]:
        # Delegates to Ground's verified command builder — single source.
        from .ground import GroundOrchestrator
        return GroundOrchestrator.build_trainer_command(experiment)


_BACKENDS: dict[str, TrainingBackend] = {}


def register_backend(backend: TrainingBackend) -> None:
    _BACKENDS[backend.backend_id] = backend


def backends() -> dict[str, TrainingBackend]:
    if not _BACKENDS:
        register_backend(TransformersPEFTBackend())
    return dict(_BACKENDS)


def compatible_backends(model: dict, config: dict) -> list[tuple[str, dict]]:
    """All backends that verify for this model+config, best first."""
    out = []
    for bid, backend in backends().items():
        report = backend.inspect_compatibility(model, config)
        if report["status"] in {"verified", "potentially_compatible"}:
            out.append((bid, report))
    return out
