#!/usr/bin/env python3
"""Prepare Schema 0 canonical splits as simple chat-SFT JSONL files."""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from rama_slm.data.schema0_training import export_sft_jsonl


def prepare_sft(
    train_source: Path,
    validation_source: Path,
    output_dir: Path,
    test_source: Path | None = None,
) -> dict:
    output_dir = output_dir.expanduser().resolve()
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite Schema 0 SFT directory: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))
    sources = {
        "train": train_source,
        "validation": validation_source,
    }
    if test_source is not None:
        sources["test"] = test_source
    try:
        counts = {}
        for split, source in sources.items():
            result = export_sft_jsonl(source, staging / f"{split}.jsonl")
            counts[split] = result["records"]
        if output_dir.exists():
            raise FileExistsError(f"Refusing to overwrite Schema 0 SFT directory: {output_dir}")
        os.rename(staging, output_dir)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise
    return {"output_dir": str(output_dir), "counts": counts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", required=True, type=Path, help="Canonical Schema 0 train JSONL.")
    parser.add_argument("--validation", required=True, type=Path, help="Canonical Schema 0 validation JSONL.")
    parser.add_argument("--test", type=Path, help="Optional canonical Schema 0 test JSONL.")
    parser.add_argument("--output-dir", required=True, type=Path, help="New SFT output folder.")
    args = parser.parse_args(argv)
    result = prepare_sft(args.train, args.validation, args.output_dir, args.test)
    print(f"Prepared Schema 0 SFT files at {result['output_dir']}: {result['counts']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
