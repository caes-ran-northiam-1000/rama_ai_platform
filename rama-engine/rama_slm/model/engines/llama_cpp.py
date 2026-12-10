"""llama.cpp engine — direct GGUF inference via llama-cpp-python."""
from __future__ import annotations

from typing import Any, Iterator

from ..contracts import (
    EngineCapabilities, GenerationConfig, GenerationResult, ModelInfo, StreamEvent,
)
from .base import result, stream_done


def disable_template_thinking(llm: Any) -> bool:
    """Prevent embedded chat templates from pre-opening a private think block."""
    template = (getattr(llm, "metadata", {}) or {}).get("tokenizer.chat_template")
    if not isinstance(template, str) or "enable_thinking" not in template:
        return False
    if getattr(llm, "chat_handler", None) is not None:
        return False
    handler = (getattr(llm, "_chat_handlers", {}) or {}).get(
        getattr(llm, "chat_format", None),
    )
    if not callable(handler):
        return False

    def answer_only_handler(**kwargs):
        kwargs["enable_thinking"] = False
        kwargs["preserve_thinking"] = False
        return handler(**kwargs)

    llm.chat_handler = answer_only_handler
    return True


class LlamaCppEngine:
    name = "llama_cpp"

    def __init__(self) -> None:
        self._llm: Any = None
        self._info: ModelInfo | None = None
        self._cancel = False

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            text_generation=True, streaming=True, cancellation=True,
            quantization=["q2", "q3", "q4", "q5", "q6", "q8", "f16", "f32"],
            formats=["gguf"], remote=True, gpu=["cuda", "metal"],
        )

    def health_check(self) -> dict[str, Any]:
        try:
            import llama_cpp  # noqa: F401
            return {"ok": True, "version": getattr(llama_cpp, "__version__", "?")}
        except ImportError:
            return {"ok": False, "error": "llama-cpp-python not installed"}

    def load_model(self, model: ModelInfo, config: dict[str, Any] | None = None) -> ModelInfo:
        import llama_cpp
        cfg = config or {}
        self.unload_model()
        self._llm = llama_cpp.Llama(
            model_path=model.source,
            n_ctx=int(cfg.get("context_length") or model.context_length or 4096),
            n_gpu_layers=int(cfg.get("n_gpu_layers", -1)),
            n_batch=int(cfg.get("n_batch", 512)),
            n_threads=int(cfg.get("n_threads", 4)),
            use_mmap=bool(cfg.get("use_mmap", True)),
            use_mlock=bool(cfg.get("use_mlock", False)),
            verbose=bool(cfg.get("verbose", False)),
        )
        disable_template_thinking(self._llm)
        meta = getattr(self._llm, "metadata", {}) or {}
        # true model context from GGUF metadata (e.g. lfm2.context_length=128000),
        # not the n_ctx we happened to allocate — resolvers clamp against this
        _ctx_train = None
        for _k, _v in meta.items():
            if _k.endswith(".context_length") or _k in ("n_ctx_train", "context_length"):
                try:
                    _ctx_train = int(_v)
                    break
                except Exception:
                    continue
        info = ModelInfo(
            model_id=model.model_id, name=model.name or model.source,
            source=model.source, engine=self.name, format="gguf",
            architecture=str(meta.get("general.architecture", "")),
            quantization=str(meta.get("general.file_type", "")),
            context_length=_ctx_train or int(cfg.get("context_length") or 4096),
            device="gpu" if int(cfg.get("n_gpu_layers", -1)) else "cpu",
            metadata=dict(meta),
        )
        self._info = info
        return info

    def unload_model(self) -> None:
        self._llm = None
        self._info = None

    def is_loaded(self) -> bool:
        return self._llm is not None

    def model_info(self) -> ModelInfo | None:
        return self._info

    def _clamped_max_tokens(self, prompt: str, max_tokens: int) -> int:
        """Ensure prompt + output fit n_ctx using the real tokenizer."""
        try:
            n_ctx = int(self._llm.n_ctx())
            prompt_tokens = len(self._llm.tokenize(prompt.encode("utf-8"), add_bos=True))
            budget = n_ctx - prompt_tokens - 8
            if int(max_tokens) <= 0:
                return max(1, budget)  # -1 = unlimited -> fill context
            return max(1, min(int(max_tokens), budget))
        except Exception:
            return int(max_tokens)

    def generate(self, prompt: str, config: GenerationConfig | None = None) -> GenerationResult:
        if not self._llm:
            raise RuntimeError("llama.cpp: no model loaded")
        cfg = config or GenerationConfig()
        out = self._llm.create_chat_completion(
            messages=[{"role": "user", "content": prompt}],
            max_tokens=self._clamped_max_tokens(prompt, cfg.max_new_tokens), temperature=cfg.temperature,
            top_p=cfg.top_p, repeat_penalty=cfg.repetition_penalty,
            stop=cfg.stop_sequences or None, seed=cfg.seed,
        )
        text = out["choices"][0]["message"]["content"]
        r = result(text, cfg, self.name, self._info.model_id if self._info else "")
        usage = out.get("usage") or {}
        if usage.get("completion_tokens"):
            r.tokens_generated = int(usage["completion_tokens"])
        return r

    def generate_stream(self, prompt: str, config: GenerationConfig | None = None) -> Iterator[StreamEvent]:
        if not self._llm:
            raise RuntimeError("llama.cpp: no model loaded")
        cfg = config or GenerationConfig()
        self._cancel = False
        stream = self._llm.create_chat_completion(
            messages=[{"role": "user", "content": prompt}],
            max_tokens=self._clamped_max_tokens(prompt, cfg.max_new_tokens), temperature=cfg.temperature,
            top_p=cfg.top_p, repeat_penalty=cfg.repetition_penalty,
            stop=cfg.stop_sequences or None, seed=cfg.seed, stream=True,
        )
        for chunk in stream:
            if self._cancel:
                break
            delta = chunk["choices"][0].get("delta", {})
            token = delta.get("content") or ""
            if token:
                yield StreamEvent(kind="token", text=token)
        yield stream_done(self.name, self._info.model_id if self._info else "")

    def generate_chat_stream(self, messages: list, config: GenerationConfig | None = None) -> Iterator[StreamEvent]:
        """D-23: stream with REAL chat roles — the model's own template
        renders system/user/assistant turns instead of one stuffed prompt."""
        if not self._llm:
            raise RuntimeError("llama.cpp: no model loaded")
        cfg = config or GenerationConfig()
        self._cancel = False
        est = sum(len(str(m.get("content", ""))) for m in messages) // 4
        stream = self._llm.create_chat_completion(
            messages=messages,
            max_tokens=self._clamped_max_tokens("", cfg.max_new_tokens), temperature=cfg.temperature,
            top_p=cfg.top_p, repeat_penalty=cfg.repetition_penalty,
            stop=cfg.stop_sequences or None, seed=cfg.seed, stream=True,
        )
        for chunk in stream:
            if self._cancel:
                break
            delta = chunk["choices"][0].get("delta", {})
            token = delta.get("content") or ""
            if token:
                yield StreamEvent(kind="token", text=token)
        yield stream_done(self.name, self._info.model_id if self._info else "")

    def cancel_generation(self) -> None:
        self._cancel = True
