"""Central model-management authority for Rama.

Single owner of: discovery, registry, engine routing, and the two model
slots (one generation model + one embedding model). Frontends and the web
app call this — never engine internals directly.
"""
from __future__ import annotations

import threading
from typing import Any

from .contracts import (
    EngineCapabilities, GenerationConfig, GenerationResult, ModelInfo,
    StreamEvent, ModelEngine,
)


class EngineRegistry:
    """Holds the four engines; engines self-register if deps are present."""

    def __init__(self) -> None:
        self._engines: dict[str, ModelEngine] = {}
        self._lock = threading.Lock()

    def register(self, engine: ModelEngine) -> None:
        with self._lock:
            self._engines[engine.name] = engine

    def get(self, name: str) -> ModelEngine | None:
        return self._engines.get(name)

    def all(self) -> dict[str, ModelEngine]:
        return dict(self._engines)

    def available(self) -> dict[str, EngineCapabilities]:
        out = {}
        for name, eng in self._engines.items():
            try:
                out[name] = eng.capabilities()
            except Exception:
                out[name] = EngineCapabilities()
        return out


class ModelManager:
    """Two-slot lifecycle: generation model + embedding model."""

    def __init__(self, registry: EngineRegistry | None = None) -> None:
        self.registry = registry or EngineRegistry()
        self._lock = threading.Lock()
        self._generation: tuple[ModelInfo, ModelEngine] | None = None
        self._embedding: tuple[ModelInfo, ModelEngine] | None = None
        self.router = None  # engine_router.EngineRouter, wired in Phase 5
        self._resource_policy = "warn"  # warn | strict
        self._load_log: list[dict] = []

    # -- slots ---------------------------------------------------------------
    @property
    def generation_model(self) -> ModelInfo | None:
        return self._generation[0] if self._generation else None

    @property
    def embedding_model(self) -> ModelInfo | None:
        return self._embedding[0] if self._embedding else None

    # -- lifecycle -----------------------------------------------------------
    def load(
        self,
        model: ModelInfo,
        slot: str = "generation",
        engine_name: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> ModelInfo:
        """Load a model into a slot. Engine chosen by router unless overridden."""
        if slot not in {"generation", "embedding"}:
            raise ValueError("slot must be 'generation' or 'embedding'")
        engine = self._pick_engine(model, engine_name)
        if isinstance(engine, str):
            engine = self.registry.get(engine)
            if engine is None:
                raise ValueError(f"Routed engine unavailable: {engine}")
        estimate = self.estimate_model_memory(model)
        other = self._embedding if slot == "generation" else self._generation
        if self._resource_policy == "strict" and estimate and other:
            other_est = getattr(other[0], "metadata", {}).get("est_memory_gb") or 0
            avail = self._available_ram_gb()
            if estimate + float(other_est) > avail * 0.9:
                raise RuntimeError(
                    f"Insufficient memory: estimated {estimate:.1f}GB + "
                    f"{float(other_est):.1f}GB loaded exceeds ~90% of {avail:.1f}GB RAM. "
                    "Unload the other slot or set resource_policy='warn'."
                )
        with self._lock:
            current = self._generation if slot == "generation" else self._embedding
            if current and current[1] is engine and current[0].model_id == model.model_id:
                return current[0]
            info = engine.load_model(model, config)
            info.engine = engine.name
            info.loaded = True
            if slot == "generation":
                self._generation = (info, engine)
            else:
                self._embedding = (info, engine)
            return info

    def unload(self, slot: str = "generation") -> None:
        with self._lock:
            pair = self._generation if slot == "generation" else self._embedding
            if pair:
                pair[1].unload_model()
            if slot == "generation":
                self._generation = None
            else:
                self._embedding = None

    # -- inference -----------------------------------------------------------
    def generate(self, prompt: str, config: GenerationConfig | None = None,
                 slot: str = "generation") -> GenerationResult:
        pair = self._generation if slot == "generation" else self._embedding
        if not pair:
            raise RuntimeError(f"No model loaded in '{slot}' slot.")
        return pair[1].generate(prompt, config)

    def generate_stream(self, prompt: str, config: GenerationConfig | None = None,
                        slot: str = "generation") -> Any:
        pair = self._generation if slot == "generation" else self._embedding
        if not pair:
            raise RuntimeError(f"No model loaded in '{slot}' slot.")
        return pair[1].generate_stream(prompt, config)

    def generate_chat_stream(self, messages: list, config: GenerationConfig | None = None,
                             slot: str = "generation") -> Any:
        """D-23: role-aware streaming when the engine supports it."""
        pair = self._generation if slot == "generation" else self._embedding
        if not pair:
            raise RuntimeError(f"No model loaded in '{slot}' slot.")
        fn = getattr(pair[1], "generate_chat_stream", None)
        if not callable(fn):
            raise RuntimeError("engine does not support chat messages")
        return fn(messages, config)

    def embed(self, texts: list[str]) -> Any:
        """Embed via the embedding slot's engine (transformers only today)."""
        eng = self.registry.get("transformers")
        if not eng or not eng.is_loaded():
            raise RuntimeError("No embedding model loaded.")
        tok, model = getattr(eng, "_tokenizer", None), getattr(eng, "_model", None)
        if model is None:
            raise RuntimeError("Embedding model not loaded.")
        import torch
        inputs = tok(texts, return_tensors="pt", padding=True, truncation=True).to(eng._device)
        with torch.no_grad():
            out = model(**inputs)
            hidden = out.last_hidden_state if hasattr(out, "last_hidden_state") else out[0]
            mask = inputs.get("attention_mask")
            if mask is not None:
                m = mask.unsqueeze(-1).expand(hidden.size()).float()
                emb = (hidden * m).sum(1) / m.sum(1).clamp(min=1e-9)
            else:
                emb = hidden.mean(1)
            emb = torch.nn.functional.normalize(emb, dim=-1)
        return emb.cpu().tolist()

    def cancel(self, slot: str = "generation") -> None:
        pair = self._generation if slot == "generation" else self._embedding
        if pair:
            pair[1].cancel_generation()

    # -- status --------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        return {
            "engines": {n: e.capabilities().__dict__ for n, e in self.registry.all().items()},
            "generation": self.generation_model.__dict__ if self.generation_model else None,
            "embedding": self.embedding_model.__dict__ if self.embedding_model else None,
        }

    # -- resource management ---------------------------------------------------
    @staticmethod
    def estimate_model_memory(model: ModelInfo) -> float | None:
        """Rough GB estimate from param count or file size; None if unknown."""
        if model.parameter_count:
            return round(model.parameter_count * 2 / 1e9, 1)  # ~2 bytes/param fp16-ish
        size = (model.metadata or {}).get("size_bytes")
        if size:
            return round(size / 1e9 * 1.4, 1)  # weights + ~40% runtime overhead
        return None

    @staticmethod
    def _available_ram_gb() -> float:
        try:
            import psutil
            return psutil.virtual_memory().available / 1e9
        except Exception:
            return 8.0  # conservative fallback

    def set_resource_policy(self, policy: str) -> None:
        if policy not in {"warn", "strict"}:
            raise ValueError("policy must be 'warn' or 'strict'")
        self._resource_policy = policy

    def resource_status(self) -> dict:
        def slot(pair):
            if not pair:
                return None
            info, eng = pair
            return {
                "model_id": info.model_id, "engine": eng.name,
                "est_memory_gb": (info.metadata or {}).get("est_memory_gb"),
            }
        return {
            "policy": self._resource_policy,
            "available_ram_gb": round(self._available_ram_gb(), 1),
            "generation": slot(self._generation),
            "embedding": slot(self._embedding),
        }

    def _pick_engine(self, model: ModelInfo, engine_name: str | None) -> ModelEngine:
        if engine_name:
            eng = self.registry.get(engine_name)
            if not eng:
                raise ValueError(f"Unknown or unavailable engine: {engine_name}")
            return eng
        if self.router:
            return self.router.select(model)
        # Phase-1 fallback: first engine whose formats match.
        for name, eng in self.registry.all().items():
            caps = eng.capabilities()
            if model.format and model.format in caps.formats:
                return eng
        raise RuntimeError(f"No compatible engine for format '{model.format}'.")
