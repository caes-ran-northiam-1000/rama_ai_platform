from __future__ import annotations

import json
import random
from pathlib import Path

from ..model.tokenizer import PAD_ID

def read_jsonl(path: str | Path, allowed_splits: set[str] | None = None) -> list[dict]:
    records = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            item = json.loads(line)
            split = item.get("split")
            if allowed_splits is not None and split not in allowed_splits:
                raise ValueError(f"{path}:{line_number}: split={split!r} is not allowed here.")
            records.append(item)
    return records

def encode_record_windows(item: dict, tokenizer, objective: str, block_size: int,
                          allowed_splits: set[str] | None = None) -> list[tuple[list[int], list[int]]]:
    """Encode a record into context-sized windows without discarding its tail."""
    allowed_splits = allowed_splits or {"train"}
    if item.get("split") not in allowed_splits:
        raise ValueError(f"Record split {item.get('split')!r} is not allowed here.")
    if objective in {"pretraining", "domain"}:
        ids = tokenizer.encode(item.get("text", ""), add_bos=True, add_eos=True)
        if len(ids) < 2:
            return []
        inputs, labels = ids[:-1], ids[1:]
    elif objective == "instruction":
        prompt = tokenizer.encode(item.get("prompt", ""), add_bos=True)
        target = tokenizer.encode(item.get("target", ""), add_eos=True)
        if not target:
            return []
        # Keep the complete prompt and answer. The model sees the most recent
        # block of prompt tokens when an answer is longer than one context.
        ids = prompt + target
        labels = ([-100] * len(prompt) + target)[1:]
        inputs = ids[:-1]
    else:
        raise ValueError(f"Unknown objective {objective!r}.")

    windows = []
    for start in range(0, len(inputs), block_size):
        window_inputs = inputs[start:start + block_size]
        window_labels = labels[start:start + block_size]
        if window_inputs and any(label != -100 for label in window_labels):
            windows.append((window_inputs, window_labels))
    return windows


def encode_record(item: dict, tokenizer, objective: str, block_size: int,
                  allowed_splits: set[str] | None = None) -> tuple[list[int], list[int]] | None:
    """Backward-compatible single-window view of :func:`encode_record_windows`."""
    windows = encode_record_windows(item, tokenizer, objective, block_size, allowed_splits)
    return windows[0] if windows else None

def make_batch(examples, indices, device):
    import torch
    width = max(len(examples[i][0]) for i in indices)
    x = torch.full((len(indices), width), PAD_ID, dtype=torch.long)
    y = torch.full((len(indices), width), -100, dtype=torch.long)
    for row, index in enumerate(indices):
        tokens, labels = examples[index]
        x[row, :len(tokens)] = torch.tensor(tokens, dtype=torch.long)
        y[row, :len(labels)] = torch.tensor(labels, dtype=torch.long)
    return x.to(device), y.to(device)

def seed_everything(seed: int, deterministic: bool = True):
    import torch
    random.seed(seed)
    try:
        import numpy as np
        np.random.seed(seed)
    except ImportError:
        pass
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    if deterministic:
        try:
            torch.use_deterministic_algorithms(True)
            if hasattr(torch.backends, "cudnn"):
                torch.backends.cudnn.deterministic = True
                torch.backends.cudnn.benchmark = False
            if hasattr(torch.backends, "cuda") and hasattr(torch.backends.cuda, "matmul"):
                torch.backends.cuda.matmul.allow_tf32 = False
        except (AttributeError, TypeError):
            pass

def select_device(requested: str = "auto") -> str:
    import torch
    if requested != "auto":
        if requested.startswith("cuda") and not torch.cuda.is_available():
            raise ValueError("CUDA was requested but is unavailable.")
        if requested == "mps" and not (hasattr(torch.backends, "mps") and torch.backends.mps.is_available()):
            raise ValueError("MPS was requested but is unavailable.")
        return requested
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"
