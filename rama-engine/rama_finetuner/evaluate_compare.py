#!/usr/bin/env python3
"""Compare a Gemma base model and Rama adapter on held-out Schema 0 or V2 data."""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from rama_slm.data.sft_schema import validate_sft_jsonl
from rama_slm.data.schema0_training import validate_training_jsonl
from rama_slm.model.gemma3 import Gemma3Generator
from scripts.finetune_rama import (
    SYSTEM_MESSAGE,
    _training_input,
    _schema0_evaluation_cases,
    load_records,
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _generate(
    model_path: Path,
    adapter_path: Path | None,
    cases: list[dict],
    device: str,
    generation_settings: dict,
    label: str,
) -> list[dict]:
    import torch

    generator = Gemma3Generator(model_path, device=device, adapter_path=adapter_path)
    outputs = []
    try:
        for index, case in enumerate(cases, start=1):
            torch.manual_seed(generation_settings["seed"] + index - 1)
            answer = generator.generate(
                case["messages"],
                max_new_tokens=generation_settings["max_new_tokens"],
                do_sample=generation_settings["do_sample"],
                temperature=generation_settings["temperature"],
                top_k=generation_settings["top_k"],
                top_p=generation_settings["top_p"],
                repetition_penalty=generation_settings["repetition_penalty"],
            )
            outputs.append({
                "record_id": case.get("record_id"),
                "target_turn_index": case.get("target_turn_index"),
                "answer": answer,
                "generation_info": dict(generator.last_generation_info),
            })
            print(f"RFT_PROGRESS {label} {index}/{len(cases)}", flush=True)
    finally:
        del generator
        gc.collect()
        try:
            import torch
            if torch.backends.mps.is_available():
                torch.mps.empty_cache()
        except (ImportError, AttributeError, RuntimeError):
            pass
    return outputs


def _word_f1(reference: str, prediction: str) -> float | None:
    """Word-level F1 vs reference — defensible for reference-answer tasks."""
    ref = set(str(reference or "").lower().split())
    pred = set(str(prediction or "").lower().split())
    if not ref or not pred:
        return None
    common = ref & pred
    if not common:
        return 0.0
    precision = len(common) / len(pred)
    recall = len(common) / len(ref)
    return 2 * precision * recall / (precision + recall)


def _exact_match(reference: str, prediction: str) -> bool:
    return str(reference or "").strip().lower() == str(prediction or "").strip().lower()


def _evaluation_cases(records: list[dict], data_schema: str) -> list[dict]:
    if data_schema == "schema0":
        return [
            case
            for record in records
            for case in _schema0_evaluation_cases(record)
        ]
    return [
        {
            "record_id": record.get("record_id"),
            "target_turn_index": None,
            "question": _training_input(record),
            "reference_answer": record["output"],
            "messages": [
                {"role": "system", "content": SYSTEM_MESSAGE},
                {"role": "user", "content": _training_input(record)},
            ],
        }
        for record in records
    ]


def write_report_no_overwrite(report: dict, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        raise FileExistsError(f"Evaluation output already exists; choose a new report path: {output_path}")
    temporary = output_path.with_suffix(output_path.suffix + f".{os.getpid()}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        os.link(temporary, output_path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-model", type=Path, required=True)
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--test-data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", choices=("mps", "cpu"), default="mps")
    parser.add_argument("--limit", type=int, default=3, help="Maximum held-out assistant-target examples to evaluate.")
    parser.add_argument("--max-new-tokens", type=int, default=160)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--sampling", action="store_true", help="Enable sampling; disabled by default for deterministic evaluation.")
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--top-k", type=int, default=64)
    parser.add_argument("--top-p", type=float, default=0.95)
    parser.add_argument("--repetition-penalty", type=float, default=1.08)
    parser.add_argument("--data-schema", choices=("schema0", "v2"), default="schema0")
    parser.add_argument("--suite", choices=("quick", "standard", "comprehensive"),
                        default=None, help="Benchmark suite preset (overrides limit/seed defaults).")
    parser.add_argument("--blind", action="store_true",
                        help="Blind pairwise mode: A/B labels randomized per record; "
                             "unblinding key stored separately for later scoring.")
    args = parser.parse_args(argv)

    model_path = args.base_model.expanduser().resolve()
    adapter_path = args.adapter.expanduser().resolve()
    test_path = args.test_data.expanduser().resolve()
    output_path = args.output.expanduser().resolve()
    if args.limit < 1 or not 1 <= args.max_new_tokens <= 8192:
        parser.error("--limit must be positive and --max-new-tokens must be from 1 to 8,192.")
    if not math.isfinite(args.temperature) or args.temperature <= 0:
        parser.error("--temperature must be a finite number greater than zero.")
    if args.top_k < 0:
        parser.error("--top-k must be zero or greater.")
    if not math.isfinite(args.top_p) or not 0 < args.top_p <= 1:
        parser.error("--top-p must be greater than zero and at most one.")
    if not math.isfinite(args.repetition_penalty) or args.repetition_penalty <= 0:
        parser.error("--repetition-penalty must be a finite number greater than zero.")
    if args.seed < 0:
        parser.error("--seed must be zero or greater.")
    if output_path.exists():
        raise FileExistsError(f"Evaluation output already exists; choose a new report path: {output_path}")
    if not Gemma3Generator.is_ready(model_path):
        raise FileNotFoundError(f"Gemma base model is not ready: {model_path}")
    if not Gemma3Generator.is_adapter_ready(adapter_path):
        raise FileNotFoundError(f"LoRA adapter is not ready: {adapter_path}")
    adapter_weights = next(
        (adapter_path / name for name in ("adapter_model.safetensors", "adapter_model.bin")
         if (adapter_path / name).is_file()),
        None,
    )
    if adapter_weights is None:
        raise FileNotFoundError(f"LoRA adapter weights are missing: {adapter_path}")

    if args.data_schema == "schema0":
        validation = validate_training_jsonl(test_path)
        if not validation["valid"]:
            raise ValueError("Held-out Schema 0 SFT data is invalid: " + "; ".join(
                f"line {item['line']}: {', '.join(item['errors'])}"
                for item in validation["errors"][:5]
            ))
    else:
        validation = validate_sft_jsonl(
            test_path, expected_split="test", training_ready=True,
        )
        if not validation["valid"]:
            raise ValueError("Held-out test data is invalid: " + "; ".join(validation["errors"][:5]))

    if args.suite == "quick":
        args.limit = min(args.limit, 5); args.seed = args.seed
    elif args.suite == "standard":
        args.limit = max(args.limit, 25)
    elif args.suite == "comprehensive":
        args.limit = max(args.limit, 100)
    records = load_records(
        test_path,
        "test",
        args.limit,
        args.seed,
        args.data_schema,
    )
    cases = _evaluation_cases(records, args.data_schema)[:args.limit]
    if not cases:
        raise ValueError("The held-out test split has no usable assistant-target examples.")

    print(f"Comparing {len(cases)} held-out examples on {args.device}.", flush=True)
    generation_settings = {
        "do_sample": args.sampling,
        "temperature": args.temperature,
        "top_k": args.top_k,
        "top_p": args.top_p,
        "repetition_penalty": args.repetition_penalty,
        "max_new_tokens": args.max_new_tokens,
        "seed": args.seed,
    }
    base_outputs = _generate(
        model_path, None, cases, args.device, generation_settings, "base",
    )
    adapter_outputs = _generate(
        model_path, adapter_path, cases, args.device, generation_settings, "adapter",
    )
    comparisons = []
    for case, base_output, adapter_output in zip(cases, base_outputs, adapter_outputs):
        comparisons.append({
            "record_id": case.get("record_id"),
            "target_turn_index": case.get("target_turn_index"),
            "question": case["question"],
            "reference_answer": case["reference_answer"],
            "base_answer": base_output["answer"],
            "adapter_answer": adapter_output["answer"],
            "base_generation": base_output.get("generation_info", {}),
            "adapter_generation": adapter_output.get("generation_info", {}),
            "human_review": None,
            "blind": {"a_is": None, "b_is": None, "reviewer_choice": None},
            "metrics": {
                "base_exact_match": _exact_match(case["reference_answer"], base_output["answer"]),
                "adapter_exact_match": _exact_match(case["reference_answer"], adapter_output["answer"]),
                "base_word_f1": _word_f1(case["reference_answer"], base_output["answer"]),
                "adapter_word_f1": _word_f1(case["reference_answer"], adapter_output["answer"]),
            },
        })
    if args.blind:
        import random as _random
        rng = _random.Random(args.seed)
        key_rows = []
        for comp in comparisons:
            # randomly decide which slot shows base vs adapter
            base_first = rng.random() < 0.5
            comp["blind"]["a_is"] = "base" if base_first else "adapter"
            comp["blind"]["b_is"] = "adapter" if base_first else "base"
            key_rows.append({
                "record_id": comp.get("record_id"),
                "a_is": comp["blind"]["a_is"], "b_is": comp["blind"]["b_is"],
            })
        # reviewer-facing view: swap answer fields into a_answer/b_answer
        for comp in comparisons:
            base_ans, adap_ans = comp["base_answer"], comp["adapter_answer"]
            if comp["blind"]["a_is"] == "adapter":
                comp["a_answer"], comp["b_answer"] = adap_ans, base_ans
            else:
                comp["a_answer"], comp["b_answer"] = base_ans, adap_ans
        key_path = output_path.with_suffix(".unblinding.json")
        key_path.write_text(json.dumps({
            "schema_version": "rama.finetuner.blind-key.v1",
            "seed": args.seed,
            "records": key_rows,
        }, indent=2) + "\n", encoding="utf-8")
        report_extra = {"blind_mode": True, "unblinding_key": str(key_path)}
    else:
        report_extra = {"blind_mode": False}

    def _avg(key):
        vals = [c["metrics"][key] for c in comparisons if c["metrics"][key] is not None]
        return round(sum(vals) / len(vals), 4) if vals else None
    report = {
        "schema_version": "rama.finetuner.evaluation.v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "base_model": str(model_path),
        "base_model_config_sha256": _sha256_file(model_path / "config.json"),
        "adapter": str(adapter_path),
        "adapter_config_sha256": _sha256_file(adapter_path / "adapter_config.json"),
        "adapter_weights_sha256": _sha256_file(adapter_weights),
        "test_data": str(test_path),
        "test_data_sha256": _sha256_file(test_path),
        "data_schema": args.data_schema,
        "report_path": str(output_path),
        "seed": args.seed,
        "device_requested": args.device,
        "generation": {
            **generation_settings,
            "limit": args.limit,
        },
        "max_new_tokens": args.max_new_tokens,
        "records_selected": len(records),
        "records_evaluated": len(comparisons),
        "metrics_summary": {
            "base_exact_match_rate": _avg("base_exact_match"),
            "adapter_exact_match_rate": _avg("adapter_exact_match"),
            "base_word_f1_mean": _avg("base_word_f1"),
            "adapter_word_f1_mean": _avg("adapter_word_f1"),
        },
        "selected_record_ids": [c.get("record_id") for c in comparisons],
        "sampling": {"strategy": "seeded_head", "seed": args.seed, "limit": args.limit, "suite": args.suite},
        **report_extra,
        "experiment_scope": "local_experiment",
        "evaluation_note": (
            "Outputs are deterministic drafts for side-by-side human review. "
            "This report does not claim an automatic quality score."
        ),
        "comparisons": comparisons,
    }
    write_report_no_overwrite(report, output_path)
    print(f"RFT_REPORT {output_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
