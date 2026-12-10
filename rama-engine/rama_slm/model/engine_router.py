"""Intelligent engine selection with explainable decisions."""
from __future__ import annotations

from .contracts import ModelInfo
from .detector import detect_format
from .hardware import detect as hw_detect, engine_eligible


# Preferred engine per format (routing preference, not absolute).
FORMAT_PREFERENCE = {
    "gguf": "llama_cpp",
    "hf_dir": "transformers",
    "safetensors": "transformers",
    "pytorch": "transformers",
    "hf_hub": "transformers",
    "ollama": "ollama",
    "mlx": "mlx",
}


def select_engine(model: ModelInfo, registry, hw: dict | None = None,
                  preferred: str | None = None) -> tuple[str, list[str]]:
    """Return (engine_name, reasons). Manual override wins; else scored pick."""
    hw = hw or hw_detect()
    fmt = model.format or detect_format(model.source)
    reasons: list[str] = []

    if preferred:
        reasons.append(f"Manual override: {preferred}")
        return preferred, reasons

    # Format routing preference first.
    pref = FORMAT_PREFERENCE.get(fmt)
    if pref:
        eng = registry.get(pref)
        if eng:
            ok, why = engine_eligible(pref, hw)
            if ok:
                reasons.append(f"{fmt} format -> preferred engine {pref}")
                return pref, reasons
            reasons.append(f"{pref} unavailable: {why}")

    # Fallback: first engine whose capabilities cover the format + hardware.
    for name, eng in registry.all().items():
        caps = eng.capabilities()
        if fmt in caps.formats or (fmt == "gguf" and "gguf" in caps.formats):
            ok, _ = engine_eligible(name, hw)
            if ok:
                reasons.append(f"Fallback: {name} supports {fmt}")
                return name, reasons
    raise RuntimeError(f"No compatible engine for format '{fmt}'.")
