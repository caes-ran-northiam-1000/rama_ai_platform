"""Dataset intelligence — dedup, leakage, and quality profiling for audits."""
from __future__ import annotations

import hashlib
import json
import statistics
from pathlib import Path
from typing import Any, Iterable


def _record_key(record: dict) -> str:
    """Canonical fingerprint of a training record's content (ignores metadata)."""
    payload = {k: v for k, v in record.items()
               if not k.startswith("_") and k not in {"record_id", "split"}}
    try:
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        blob = str(payload)
    return hashlib.sha256(blob.encode()).hexdigest()


def _text_of(record: dict) -> str:
    parts = []
    for key in ("input", "output", "question", "answer", "instruction", "response"):
        v = record.get(key)
        if isinstance(v, str):
            parts.append(v)
    if not parts:
        msgs = record.get("messages")
        if isinstance(msgs, list):
            parts = [str(m.get("content", "")) for m in msgs if isinstance(m, dict)]
    return "\n".join(parts)


def analyze_records(records: Iterable[dict], *, label: str = "dataset") -> dict:
    """Profile a set of normalized records: counts, duplicates, length stats."""
    recs = [r for r in records if isinstance(r, dict)]
    keys = [_record_key(r) for r in recs]
    seen: dict[str, int] = {}
    dup_keys = 0
    for k in keys:
        if k in seen:
            dup_keys += 1
        else:
            seen[k] = 1
    lengths = [len(_text_of(r).split()) for r in recs]
    stats = {}
    if lengths:
        stats = {
            "words_mean": round(statistics.fmean(lengths), 1),
            "words_median": statistics.median(lengths),
            "words_p95": sorted(lengths)[max(0, int(len(lengths) * 0.95) - 1)],
            "words_max": max(lengths),
            "empty_records": sum(1 for r in recs if not _text_of(r).strip()),
        }
    return {
        "label": label,
        "records": len(recs),
        "exact_duplicates": dup_keys,
        "unique_records": len(seen),
        **stats,
    }


def leakage_report(splits: dict[str, list[dict]]) -> dict:
    """Detect cross-split contamination: identical records in train/val/test."""
    key_to_splits: dict[str, set[str]] = {}
    for split, records in splits.items():
        for r in records:
            key_to_splits.setdefault(_record_key(r), set()).add(split)
    overlaps = {k: sorted(v) for k, v in key_to_splits.items() if len(v) > 1}
    by_pair: dict[str, int] = {}
    for splits_set in overlaps.values():
        for i, a in enumerate(splits_set):
            for b in splits_set[i + 1:]:
                pair = f"{a}∩{b}"
                by_pair[pair] = by_pair.get(pair, 0) + 1
    return {
        "leaked_records": len(overlaps),
        "overlap_by_pair": by_pair,
        "clean": not overlaps,
    }


def fingerprint_inputs(paths: dict[str, Path]) -> str:
    """Stable fingerprint of input files for audit-invalidation binding."""
    h = hashlib.sha256()
    for name in sorted(paths):
        p = paths[name]
        h.update(name.encode())
        try:
            st = p.stat()
            h.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
        except OSError:
            h.update(b"missing")
    return h.hexdigest()[:16]
