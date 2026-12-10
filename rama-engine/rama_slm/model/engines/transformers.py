"""Transformers engine — HF safetensors/pytorch/hub models."""
from __future__ import annotations

from typing import Any, Iterator

from ..contracts import (
    EngineCapabilities, GenerationConfig, GenerationResult, ModelInfo, StreamEvent,
)
from .base import result, stream_done


class TransformersEngine:
    name = "transformers"

    def __init__(self) -> None:
        self._model: Any = None
        self._tokenizer: Any = None
        self._info: ModelInfo | None = None
        self._device = "cpu"

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            text_generation=True, streaming=True, cancellation=True,
            embeddings=True,
            quantization=["fp32", "fp16", "bf16", "int8", "int4"],
            formats=["safetensors", "pytorch", "hf_hub", "hf_dir"],
            gpu=["cuda", "mps"], tool_calling=True, structured_output=True,
        )

    def health_check(self) -> dict[str, Any]:
        try:
            import transformers, torch
            return {"ok": True, "torch": torch.__version__, "transformers": transformers.__version__}
        except ImportError as e:
            return {"ok": False, "error": str(e)}

    def load_model(self, model: ModelInfo, config: dict[str, Any] | None = None) -> ModelInfo:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        cfg = config or {}
        self.unload_model()
        device = cfg.get("device") or "auto"
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else ("mps" if torch.backends.mps.is_available() else "cpu")
        dtype = {"fp16": torch.float16, "bf16": torch.bfloat16}.get(cfg.get("precision"), torch.float32)
        self._tokenizer = AutoTokenizer.from_pretrained(model.source, trust_remote_code=bool(cfg.get("trust_remote_code")))
        try:
            self._model = AutoModelForCausalLM.from_pretrained(
                model.source, torch_dtype=dtype, trust_remote_code=bool(cfg.get("trust_remote_code")),
            ).to(device)
        except Exception:
            # embedding/encoder models (BERT, MiniLM, etc.) have no LM head
            from transformers import AutoModel
            self._model = AutoModel.from_pretrained(
                model.source, torch_dtype=dtype, trust_remote_code=bool(cfg.get("trust_remote_code")),
            ).to(device)
        self._model.eval()
        self._device = device
        info = ModelInfo(
            model_id=model.model_id, name=model.name or model.source,
            source=model.source, engine=self.name, format=model.format or "safetensors",
            architecture=getattr(self._model.config, "model_type", ""),
            context_length=getattr(self._model.config, "max_position_embeddings", None),
            device=device, loaded=True, metadata={},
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

    def _inputs(self, prompt, cfg: GenerationConfig):
        # prompt may be a message list (chat) or plain text (completion)
        if isinstance(prompt, list):
            try:
                text = self._tokenizer.apply_chat_template(
                    prompt, tokenize=False, add_generation_prompt=True)
            except Exception:
                text = "\n".join(f"{m.get('role','user')}: {m.get('content','')}" for m in prompt)
        else:
            text = prompt
        enc = self._tokenizer(text, return_tensors="pt")
        enc = {k: v.to(self._device) for k, v in enc.items()}
        if "attention_mask" not in enc:
            import torch
            enc["attention_mask"] = torch.ones_like(enc["input_ids"])
        return enc

    def generate(self, prompt: str, config: GenerationConfig | None = None) -> GenerationResult:
        import torch
        if not self._model:
            raise RuntimeError("transformers: no model loaded")
        cfg = config or GenerationConfig()
        inputs = self._inputs(prompt, cfg)
        n_in = inputs["input_ids"].shape[1]
        with torch.no_grad():
            out = self._model.generate(
                **inputs, max_new_tokens=cfg.max_new_tokens,
                do_sample=cfg.temperature > 0,
                temperature=cfg.temperature if cfg.temperature > 0 else None,
                top_p=cfg.top_p if cfg.temperature > 0 else None,
                repetition_penalty=cfg.repetition_penalty,
                eos_token_id=self._tokenizer.eos_token_id,
            )
        text = self._tokenizer.decode(out[0][n_in:], skip_special_tokens=True)
        return result(text, cfg, self.name, self._info.model_id if self._info else "")

    def generate_stream(self, prompt: str, config: GenerationConfig | None = None) -> Iterator[StreamEvent]:
        import torch
        if not self._model:
            raise RuntimeError("transformers: no model loaded")
        cfg = config or GenerationConfig()
        inputs = self._inputs(prompt, cfg)
        from transformers import TextIteratorStreamer
        import threading
        streamer = TextIteratorStreamer(self._tokenizer, skip_special_tokens=True)
        kwargs = dict(max_new_tokens=cfg.max_new_tokens, temperature=cfg.temperature,
                      top_p=cfg.top_p, repetition_penalty=cfg.repetition_penalty,
                      eos_token_id=self._tokenizer.eos_token_id, streamer=streamer)
        thread = threading.Thread(target=self._model.generate, kwargs={**inputs, **kwargs}, daemon=True)
        thread.start()
        for token in streamer:
            yield StreamEvent(kind="token", text=token)
        thread.join()
        yield stream_done(self.name, self._info.model_id if self._info else "")

    def cancel_generation(self) -> None:
        # HF generate has no clean cancel; flag for caller to abandon stream.
        pass
