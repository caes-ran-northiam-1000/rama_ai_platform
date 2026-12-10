"""Model format + architecture detection from paths/metadata."""
from __future__ import annotations

import json
from pathlib import Path

GGUF_MAGIC = b"GGUF"


def detect_format(path: str | Path) -> str:
    p = Path(path)
    if p.is_dir():
        if (p / "config.json").exists():
            return "hf_dir"
        return "unknown"
    suffix = p.suffix.lower()
    if suffix == ".gguf":
        try:
            with p.open("rb") as f:
                if f.read(4) == GGUF_MAGIC:
                    return "gguf"
        except OSError:
            pass
        return "gguf"  # trust extension even if magic unreadable
    if suffix in {".safetensors"}:
        return "safetensors"
    if suffix in {".bin", ".pt", ".pth"}:
        return "pytorch"
    if suffix in {".npz", ".onnx"}:
        return suffix.lstrip(".")
    # HF repo id like "org/model"
    if "/" in str(path) and not Path(path).exists():
        return "hf_hub"
    return "unknown"


def read_metadata(path: str | Path) -> dict:
    """Best-effort metadata: GGUF header keys, HF config.json."""
    p = Path(path)
    meta: dict = {}
    if p.is_file() and p.suffix.lower() == ".gguf":
        try:
            import struct
            meta.update(_read_gguf_kv(p))
        except Exception:
            pass
    elif p.is_dir() and (p / "config.json").exists():
        try:
            meta = json.loads((p / "config.json").read_text())
        except Exception:
            pass
    elif p.is_file() and p.suffix.lower() in {".safetensors"}:
        meta["format"] = "safetensors"
    return meta


def _read_gguf_kv(path: Path) -> dict:
    """Parse GGUF v3 KV metadata pairs (the real metadata, not just header counts)."""
    import struct
    out: dict = {}
    with path.open("rb") as f:
        magic, version, n_tensors, n_kv = struct.unpack("<4sIQQ", f.read(24))
        out["gguf_version"] = version
        out["tensor_count"] = n_tensors
        out["kv_count"] = n_kv

        def _string() -> str:
            (n,) = struct.unpack("<Q", f.read(8))
            return f.read(n).decode("utf-8", errors="replace")

        def _value(vtype: int):
            fmt = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i",
                   6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}.get(vtype)
            if fmt:
                return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]
            if vtype == 8:
                return _string()
            if vtype == 9:  # array: elem_type u32 + count u64 + elems
                (etype,) = struct.unpack("<I", f.read(4))
                (count,) = struct.unpack("<Q", f.read(8))
                vals = []
                for _ in range(min(count, 64)):  # cap arrays — we only need short lists
                    try:
                        vals.append(_value(etype))
                    except Exception:
                        break
                # skip remaining elements if any
                remaining = count - len(vals)
                if remaining > 0 and etype in (0, 1, 2, 3, 4, 5, 6, 7, 10, 11, 12):
                    f.seek(remaining * struct.calcsize({0:"<B",1:"<b",2:"<H",3:"<h",4:"<I",5:"<i",6:"<f",7:"<?",10:"<Q",11:"<q",12:"<d"}[etype]), 1)
                elif remaining > 0 and etype == 8:
                    for _ in range(remaining):
                        _string()
                return vals
            return None

        for _ in range(n_kv):
            try:
                key = _string()
                (vtype,) = struct.unpack("<I", f.read(4))
                out[key] = _value(vtype)
            except Exception:
                break
    return out


def detect_architecture(path: str | Path, metadata: dict | None = None) -> str:
    meta = metadata if metadata is not None else read_metadata(path)
    if isinstance(meta, dict):
        arch = meta.get("general.architecture") or meta.get("architectures", [""])[0] if isinstance(meta.get("architectures"), list) else meta.get("architectures", "")
        if arch:
            return str(arch)
        model_type = meta.get("model_type")
        if model_type:
            return str(model_type)
    return ""
