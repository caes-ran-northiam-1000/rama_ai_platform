"""Local model discovery — scans configured dirs for loadable models."""
from __future__ import annotations

from pathlib import Path

from .contracts import ModelInfo
from .detector import detect_format, read_metadata, detect_architecture


def scan_directory(root: str | Path, recursive: bool = False) -> list[ModelInfo]:
    """Find model files/dirs under root."""
    root = Path(root)
    if not root.exists():
        return []
    models: list[ModelInfo] = []
    patterns = ["*.gguf", "config.json"]
    seen: set[str] = set()
    for p in root.rglob("*") if recursive else root.iterdir():
        if p.is_dir() and (p / "config.json").exists() and str(p) not in seen:
            seen.add(str(p))
            meta = read_metadata(p)
            models.append(ModelInfo(
                model_id=f"local:{p.name}", name=p.name, source=str(p),
                format=detect_format(p), architecture=detect_architecture(p, meta),
                metadata={"path": str(p)},
            ))
        elif p.is_file() and p.suffix.lower() in {".gguf", ".safetensors", ".bin"}:
            if str(p) in seen:
                continue
            seen.add(str(p))
            meta = read_metadata(p)
            models.append(ModelInfo(
                model_id=f"local:{p.name}", name=p.stem, source=str(p),
                format=detect_format(p), architecture=detect_architecture(p, meta),
                metadata={"path": str(p), "size_bytes": p.stat().st_size},
            ))
    return models
