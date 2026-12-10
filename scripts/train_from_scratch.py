#!/usr/bin/env python3
"""Prepare a natural-language dataset and train a fresh Rama Transformer."""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from rama_slm.data.prepare import prepare_dataset
from rama_slm.data.field_schema import load_field_schema
from rama_slm.training.common import read_jsonl
from rama_slm.model.tokenizer import ByteBPETokenizer
from rama_slm.training.train import train


def rooted(paths: dict, name: str, fallback: str) -> Path:
    path = Path(paths.get(name) or fallback)
    return path if path.is_absolute() else PROJECT_ROOT / path


def train_from_scratch(dataset: Path | Iterable[Path] | None, config_path: Path, device: str = "auto",
                       steps_override: int | None = None,
                       domain_steps_override: int | None = None,
                       mapping: dict[str, str] | None = None,
                       epochs_override: int | None = None,
                       field_schema: dict | None = None,
                       bridge_datasets: Iterable[Path] = (),
                       balance_sources: bool | None = None,
                       training_overrides: dict | None = None,
                       derive_pretraining: bool | None = None) -> dict:
    config_path = Path(config_path).resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    paths = config.get("paths", {})
    training = dict(config.get("training", {}))
    if training_overrides:
        training.update(training_overrides)
    data_options = config.get("data", {})
    if dataset is None:
        configured_sources = data_options.get("datasets") or [PROJECT_ROOT / "data/raw/rama0.tsv"]
        if isinstance(configured_sources, (str, Path)):
            configured_sources = [configured_sources]
        dataset_paths = [
            (Path(path) if Path(path).is_absolute() else config_path.parent / Path(path)).resolve()
            for path in configured_sources
        ]
    else:
        dataset_values = [dataset] if isinstance(dataset, (str, Path)) else list(dataset)
        dataset_paths = [Path(path).resolve() for path in dataset_values]
    bridge_paths = [Path(path).resolve() for path in bridge_datasets]
    all_dataset_paths = dataset_paths + bridge_paths
    dataset_source = all_dataset_paths[0] if len(all_dataset_paths) == 1 else all_dataset_paths
    if field_schema is None:
        configured_schema = data_options.get("field_schema")
        if isinstance(configured_schema, str):
            configured_schema = Path(configured_schema)
            if not configured_schema.is_absolute():
                configured_schema = config_path.parent / configured_schema
        field_schema = load_field_schema(configured_schema)
    else:
        field_schema = load_field_schema(field_schema)

    processed_dir = rooted(paths, "processed_dir", "data/processed/rama0")
    tokenizer_path = rooted(paths, "tokenizer", "data/tokenizer/rama0/tokenizer.json")
    validation_path = rooted(paths, "validation_data", str(processed_dir / "validation.jsonl"))
    data_seed = int(data_options.get("seed", training.get("seed", 17)))
    if training_overrides and "seed" in training_overrides:
        data_seed = int(training_overrides["seed"])
    counts = prepare_dataset(
        dataset_source, processed_dir, mapping=mapping or data_options.get("mapping"),
        seed=data_seed,
        validation_fraction=float(data_options.get("validation_fraction", 0.05)),
        test_fraction=float(data_options.get("test_fraction", 0.05)),
        field_schema=field_schema,
        train_only_sources=bridge_paths,
        derive_pretraining=(bool(data_options.get("derive_pretraining_from_training_records", False))
                            if derive_pretraining is None else derive_pretraining),
    )
    manifest = json.loads((processed_dir / "manifest.json").read_text(encoding="utf-8"))
    if data_options.get("source_notes"):
        manifest["source_notes"] = data_options["source_notes"]
        (processed_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    tokenizer_text = []
    tokenizer_text_seen = set()
    for name in ("pretraining_train", "domain_train", "instruction_train"):
        data_path = processed_dir / f"{name}.jsonl"
        for row in read_jsonl(data_path, allowed_splits={"train"}):
            if row.get("metadata", {}).get("derived_pretraining"):
                continue
            for field in ("text", "prompt", "target"):
                value = row[field]
                if value and value not in tokenizer_text_seen:
                    tokenizer_text_seen.add(value)
                    tokenizer_text.append(value)
    tokenizer_options = config.get("tokenizer", {})
    random.Random(int(training.get("seed", 17))).shuffle(tokenizer_text)
    tokenizer_char_budget = int(tokenizer_options.get("max_chars", 1_000_000))
    tokenizer_training_bytes = min(tokenizer_char_budget,
                                   sum(len(text.encode("utf-8")) for text in tokenizer_text))
    tokenizer = ByteBPETokenizer.train(
        tokenizer_text,
        vocab_size=int(tokenizer_options.get("vocab_size", 1024)),
        min_frequency=int(tokenizer_options.get("min_frequency", 2)),
        max_chars=tokenizer_char_budget,
    )
    tokenizer.save(tokenizer_path)

    stage_specs = (
        ("pretraining", "pretraining_data", "pretraining_checkpoint", "pretraining"),
        ("domain", "domain_data", "domain_checkpoint", "domain"),
        ("instruction", "instruction_data", "instruction_checkpoint", "instruction"),
    )
    previous_checkpoint = None
    stages = []
    for stage_name, data_key, checkpoint_key, objective in stage_specs:
        if not counts.get(f"{objective}_train", 0):
            continue
        stage_config = dict(training)
        if steps_override is not None:
            stage_config["steps"] = steps_override
            stage_config.pop("epochs", None)
        elif objective == "domain":
            stage_config["steps"] = int(domain_steps_override or training.get("domain_steps", 100))
        elif objective == "instruction":
            stage_config["steps"] = int(training.get("instruction_steps", training.get("steps", 500)))
        elif objective == "pretraining":
            stage_config["steps"] = int(training.get("pretraining_steps", training.get("steps", 500)))
        if epochs_override is not None:
            stage_config["epochs"] = epochs_override
        if balance_sources is not None:
            stage_config["balance_sources"] = balance_sources
        else:
            stage_config.setdefault("balance_sources", True)

        prepared_name = {"pretraining": "pretraining_train", "domain": "domain_train",
                         "instruction": "instruction_train"}[objective]
        data_path = rooted(paths, data_key, str(processed_dir / f"{prepared_name}.jsonl"))
        output_path = rooted(paths, checkpoint_key, f"checkpoints/rama0_from_scratch/{objective}")
        result = train(
            data_path, tokenizer_path, output_path, objective, stage_config,
            init_checkpoint=previous_checkpoint, device=device,
            validation_dataset=validation_path, epochs=stage_config.get("epochs"),
            use_full_pass=steps_override is None and not (objective == "domain" and domain_steps_override is not None),
        )
        stages.append({"stage": objective, **result})
        previous_checkpoint = output_path

    if previous_checkpoint is None:
        raise ValueError("The dataset has no train rows for a Transformer training stage.")

    knowledge_path = rooted(paths, "knowledge_store", "data/philosophy/rama0_knowledge.jsonl")
    from scripts.build_training_knowledge import build as build_knowledge
    try:
        if len(all_dataset_paths) != 1:
            raise ValueError("knowledge retrieval import accepts one Rama TSV at a time")
        knowledge = build_knowledge(all_dataset_paths[0], None, knowledge_path)
    except (ValueError, OSError, UnicodeDecodeError):
        knowledge = {"skipped": "Training-source retrieval ingestion is currently limited to the Rama TSV schema."}
    return {
        "source": str(all_dataset_paths[0]) if len(all_dataset_paths) == 1 else [str(path) for path in all_dataset_paths],
        "bridge_sources": [str(path) for path in bridge_paths],
        "source_sha256": manifest["source_sha256"],
        "source_groups": manifest["source_groups"],
        "field_schema": manifest["field_schema"],
        "processed_counts": counts,
        "split_counts": manifest["split_counts"],
        "normalized_records": manifest["normalized_records"],
        "tokenizer": str(tokenizer_path),
        "tokenizer_training_bytes": tokenizer_training_bytes,
        "tokenizer_training_char_budget": tokenizer_char_budget,
        "stages": stages,
        "active_checkpoint": str(previous_checkpoint),
        "knowledge_library": knowledge,
        "data_manifest": str(processed_dir / "manifest.json"),
        "source_notes": data_options.get("source_notes", []),
        "data_skipped_rows": manifest["skipped_rows"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("datasets", nargs="*", type=Path, help="One or more dataset files or directories.")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config" / "config.json")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda", "mps"), default="auto")
    schedule = parser.add_mutually_exclusive_group()
    schedule.add_argument("--steps", type=int, help="Override the step count for every available stage.")
    schedule.add_argument("--epochs", type=int, help="Train each available stage over the complete training set this many times.")
    parser.add_argument("--domain-steps", type=int, help="Override the small domain-stage run; default comes from config.")
    parser.add_argument("--learning-rate", type=float, help="Override the learning rate for every stage.")
    parser.add_argument("--batch-size", type=int, help="Micro-batch size for each forward/backward pass.")
    parser.add_argument("--gradient-accumulation-steps", type=int,
                        help="Micro-batches accumulated per optimizer update; multiplies effective batch size.")
    parser.add_argument("--seed", type=int, help="Override the data split, tokenizer shuffle, and model seed.")
    parser.add_argument("--optimizer", choices=("adamw", "adam"), help="Optimizer implementation.")
    parser.add_argument("--warmup-ratio", type=float, help="Fraction of planned steps used for linear LR warmup.")
    parser.add_argument("--max-grad-norm", type=float, help="Maximum gradient norm; use 0 to disable clipping.")
    parser.add_argument("--weight-decay", type=float, help="Override optimizer weight decay.")
    parser.add_argument("--dropout", type=float, help="Override model dropout for a fresh run.")
    parser.add_argument("--early-stopping-patience", type=int,
                        help="Validation checks without improvement before stopping; 0 disables early stopping.")
    precision = parser.add_mutually_exclusive_group()
    precision.add_argument("--fp16", dest="fp16", action="store_true", help="Enable FP16 automatic mixed precision.")
    precision.add_argument("--no-fp16", dest="fp16", action="store_false", help="Disable FP16 automatic mixed precision.")
    parser.set_defaults(fp16=None)
    parser.add_argument("--derive-pretraining", dest="derive_pretraining", action="store_true",
                        help="Build pretraining views from train/validation records; test rows are excluded.")
    parser.add_argument("--no-derived-pretraining", dest="derive_pretraining", action="store_false",
                        help="Do not derive pretraining examples from the supplied records.")
    parser.set_defaults(derive_pretraining=None)
    parser.add_argument("--mapping", type=Path, help="JSON field mapping for datasets with nonstandard column names.")
    parser.add_argument("--field-schema", type=Path, help="JSON config for selected/all extra fields, aliases, units, definitions, and categories.")
    parser.add_argument("--bridge-data", type=Path, action="append", default=[],
                        help="Explicit bridge examples connecting sources; repeat for multiple files. Use instruction/input/target rows.")
    parser.add_argument("--no-source-balance", action="store_true", help="Disable equal-source loss weighting.")
    args = parser.parse_args()
    if args.steps is not None and args.steps < 1:
        parser.error("--steps must be positive.")
    if args.domain_steps is not None and args.domain_steps < 1:
        parser.error("--domain-steps must be positive.")
    if args.epochs is not None and args.epochs < 1:
        parser.error("--epochs must be positive.")
    if args.batch_size is not None and args.batch_size < 1:
        parser.error("--batch-size must be positive.")
    if args.gradient_accumulation_steps is not None and args.gradient_accumulation_steps < 1:
        parser.error("--gradient-accumulation-steps must be positive.")
    if args.learning_rate is not None and args.learning_rate <= 0:
        parser.error("--learning-rate must be positive.")
    if args.warmup_ratio is not None and not 0 <= args.warmup_ratio < 1:
        parser.error("--warmup-ratio must be in [0, 1).")
    if args.max_grad_norm is not None and args.max_grad_norm < 0:
        parser.error("--max-grad-norm cannot be negative.")
    if args.weight_decay is not None and args.weight_decay < 0:
        parser.error("--weight-decay cannot be negative.")
    if args.dropout is not None and not 0 <= args.dropout < 1:
        parser.error("--dropout must be in [0, 1).")
    if args.early_stopping_patience is not None and args.early_stopping_patience < 0:
        parser.error("--early-stopping-patience cannot be negative.")
    if args.seed is not None and args.seed < 0:
        parser.error("--seed must be non-negative.")
    try:
        mapping = json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else None
        field_schema = load_field_schema(args.field_schema) if args.field_schema else None
        datasets = [path.resolve() for path in args.datasets] if args.datasets else None
        training_overrides = {
            key: value for key, value in {
                "learning_rate": args.learning_rate,
                "batch_size": args.batch_size,
                "gradient_accumulation_steps": args.gradient_accumulation_steps,
                "seed": args.seed,
                "optimizer": args.optimizer,
                "warmup_ratio": args.warmup_ratio,
                "max_grad_norm": args.max_grad_norm,
                "weight_decay": args.weight_decay,
                "dropout": args.dropout,
                "early_stopping_patience": args.early_stopping_patience,
                "fp16": args.fp16,
            }.items() if value is not None
        }
        result = train_from_scratch(
            datasets, args.config.resolve(), args.device, args.steps, args.domain_steps,
            mapping, args.epochs, field_schema, args.bridge_data,
            False if args.no_source_balance else None,
            training_overrides, args.derive_pretraining,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
