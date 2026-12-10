"""Evaluate only validation or test rows; refuses to score training rows."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

from ..data.adapters import load_normalized_dataset
from ..model.checkpoint import load_checkpoint
from .common import encode_record_windows, select_device


def evaluate(checkpoint: str | Path, source_dataset: str | Path | Iterable[str | Path], split: str = "test", device: str = "auto",
             mapping: dict[str, str] | None = None, seed: int = 17,
             validation_fraction: float = 0.05, test_fraction: float = 0.05,
             field_schema: dict | None = None) -> dict:
    import torch
    from torch.nn import functional as F
    if split not in {"validation", "test"}:
        raise ValueError("Evaluation split must be validation or test; training data is rejected.")
    records, source_info = load_normalized_dataset(
        source_dataset, mapping=mapping, seed=seed,
        validation_fraction=validation_fraction, test_fraction=test_fraction,
        field_schema=field_schema,
    )
    rows = [record for record in records if record["split"] == split]
    if not rows:
        raise ValueError(f"No {split} rows found in {source_dataset}. Provide explicit split labels or at least three source groups.")
    device = select_device(device)
    model, tokenizer, _ = load_checkpoint(checkpoint, device=device)
    total_loss, total_tokens, evaluated = 0.0, 0, 0
    source_stats = {}
    model.eval()
    with torch.no_grad():
        for record in rows:
            metadata = record.get("metadata", {})
            source_file = metadata.get("source_file") if isinstance(metadata, dict) else None
            source_group = metadata.get("source_group") if isinstance(metadata, dict) else None
            source_group = str(source_group or source_file or "unknown source")
            stats = source_stats.setdefault(source_group, {"records": 0, "windows": 0, "target_tokens": 0,
                                                           "loss_sum": 0.0, "source_files": set()})
            stats["records"] += 1
            if source_file:
                stats["source_files"].add(str(source_file))
            for x_ids, y_ids in encode_record_windows(
                    record, tokenizer, record["objective"], model.config["block_size"], {split}):
                if not x_ids or not any(token != -100 for token in y_ids):
                    continue
                x = torch.tensor([x_ids], dtype=torch.long, device=device)
                y = torch.tensor([y_ids], dtype=torch.long, device=device)
                logits = model(x)
                count = int((y != -100).sum().item())
                loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), y.reshape(-1),
                                       ignore_index=-100, reduction="sum")
                total_loss += float(loss.item())
                total_tokens += count
                evaluated += 1
                stats["loss_sum"] += float(loss.item())
                stats["target_tokens"] += count
                stats["windows"] += 1
    if not total_tokens:
        raise ValueError("No evaluable target tokens found.")
    average = total_loss / total_tokens
    per_source = []
    for source_file, stats in sorted(source_stats.items()):
        if not stats["target_tokens"]:
            continue
        source_average = stats["loss_sum"] / stats["target_tokens"]
        per_source.append({"source_group": source_file, "source_files": sorted(stats["source_files"]),
                           "records": stats["records"],
                           "windows": stats["windows"], "target_tokens": stats["target_tokens"],
                           "mean_cross_entropy": source_average,
                           "perplexity": math.exp(min(source_average, 50.0))})
    return {"split": split, "records": len(rows), "windows": evaluated,
            "target_tokens": total_tokens, "mean_cross_entropy": average,
            "perplexity": math.exp(min(average, 50.0)), "device": device,
            "source_files": source_info["source_files"],
            "per_source": per_source,
            "note": "Perplexity measures token prediction fit; it does not establish answer quality."}
