"""Safetensors-only checkpoint helpers for locally trained Rama checkpoints."""
from __future__ import annotations

import json
from pathlib import Path

from .tokenizer import ByteBPETokenizer

FORMAT = "rama-scratch-safetensors-v1"


def _pack(value, tensors: dict, prefix: str):
    """Represent nested training state as JSON plus tensor references."""
    import torch
    if isinstance(value, torch.Tensor):
        name = prefix or "tensor"
        while name in tensors:
            name += "_"
        tensors[name] = value.detach().cpu().contiguous().clone()
        return {"__tensor__": name}
    if isinstance(value, dict):
        return {"__dict__": [[_pack(key, tensors, prefix + "_key"),
                               _pack(item, tensors, prefix + "_" + str(key))]
                              for key, item in value.items()]}
    if isinstance(value, tuple):
        return {"__tuple__": [_pack(item, tensors, f"{prefix}_{index}")
                             for index, item in enumerate(value)]}
    if isinstance(value, list):
        return [_pack(item, tensors, f"{prefix}_{index}")
                for index, item in enumerate(value)]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"Unsupported checkpoint value at {prefix}: {type(value).__name__}")


def _unpack(value, tensors: dict):
    if isinstance(value, list):
        return [_unpack(item, tensors) for item in value]
    if isinstance(value, dict):
        if set(value) == {"__tensor__"}:
            return tensors[value["__tensor__"]]
        if set(value) == {"__tuple__"}:
            return tuple(_unpack(item, tensors) for item in value["__tuple__"])
        if set(value) == {"__dict__"}:
            return {_unpack(key, tensors): _unpack(item, tensors)
                    for key, item in value["__dict__"]}
    return value


def save_checkpoint(directory, model, tokenizer, training_state=None, metadata=None):
    import torch
    from safetensors.torch import save_file
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    config = dict(model.config)
    model_path = directory / "model.safetensors"
    training_path = directory / "training_state.safetensors"
    config_path = directory / "checkpoint.json"
    model_tmp = directory / ".model.safetensors.tmp"
    training_tmp = directory / ".training_state.safetensors.tmp"
    config_tmp = directory / ".checkpoint.json.tmp"

    model_tensors = {name: tensor.detach().cpu().contiguous().clone()
                     for name, tensor in model.state_dict().items()}
    state_tensors: dict = {}
    packed_training = _pack(training_state or {}, state_tensors, "state")
    payload = {
        "format": FORMAT,
        "model_origin": "scratch",
        "model_config": config,
        "tokenizer_state": tokenizer.to_dict(),
        "training_state": packed_training,
        "metadata": metadata or {},
    }
    try:
        save_file(model_tensors, str(model_tmp))
        save_file(state_tensors or {"_empty": torch.empty(0)}, str(training_tmp))
        with config_tmp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            import os
            os.fsync(handle.fileno())
        model_tmp.replace(model_path)
        training_tmp.replace(training_path)
        config_tmp.replace(config_path)
        tokenizer.save(directory / "tokenizer.json")
    finally:
        model_tmp.unlink(missing_ok=True)
        training_tmp.unlink(missing_ok=True)
        config_tmp.unlink(missing_ok=True)
    return model_path

def load_checkpoint(directory, device="cpu"):
    from safetensors.torch import load_file
    from .transformer import RamaTransformer
    directory = Path(directory)
    path = directory / "model.safetensors" if directory.is_dir() else directory
    if path.name != "model.safetensors":
        raise ValueError("Rama runtime accepts model.safetensors checkpoints only.")
    config_path = path.parent / "checkpoint.json"
    training_path = path.parent / "training_state.safetensors"
    if not config_path.is_file() or not training_path.is_file():
        raise FileNotFoundError(f"Incomplete safetensors checkpoint in {path.parent}.")
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    if payload.get("format") != FORMAT or payload.get("model_origin") != "scratch":
        raise ValueError("This is not a Rama scratch-trained checkpoint.")
    tokenizer_state = payload.get("tokenizer_state")
    if tokenizer_state is not None:
        tokenizer = ByteBPETokenizer.from_dict(tokenizer_state)
    else:
        tokenizer_path = path.parent / "tokenizer.json"
        if not tokenizer_path.exists():
            raise FileNotFoundError(f"Checkpoint tokenizer not found: {tokenizer_path}")
        tokenizer = ByteBPETokenizer.load(tokenizer_path)
    model = RamaTransformer(**payload["model_config"])
    model_state = load_file(str(path), device=device)
    model.load_state_dict(model_state)
    training_tensors = load_file(str(training_path), device=device)
    if set(training_tensors) == {"_empty"}:
        training_tensors = {}
    payload["training_state"] = _unpack(payload.get("training_state", {}), training_tensors)
    model.to(device).eval()
    return model, tokenizer, payload
