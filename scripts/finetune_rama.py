#!/usr/bin/env python3
"""LoRA fine-tune any causal LM into a Rama adapter checkpoint."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import random
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from rama_slm.data.sft_schema import (
    REMOVED_METADATA_FIELDS,
    normalize_sft_record,
    validate_sft_jsonl,
)
from rama_slm.data.schema0_training import validate_training_jsonl
from rama_finetuner.core import (
    build_training_metadata,
    validate_resume_checkpoint,
)

TRAINING_CONTROL_FIELDS = {
    "input", "output", "schema_version", "record_id", "split",
}
RECORD_CONTEXT_MARKER = "\n\nRecord context:\n"


def _training_input(record: dict) -> str:
    standard_context = []
    extra_data = []
    for field, value in record.items():
        if (field.casefold() in TRAINING_CONTROL_FIELDS
                or field.casefold() in REMOVED_METADATA_FIELDS or field.casefold().startswith("_rama_")):
            continue
        if not isinstance(value, str) or not value.strip() or value.strip().casefold() in {"nil", "null", "none"}:
            continue
        if field in {"language", "topic", "task_operation", "quality_metric_status", "tags", "source_location"}:
            label = "tags" if field.casefold() in {"thinker", "thinkers"} else field.replace("_", " ")
            item = f"{label}: {value}"
            standard_context.append(item)
        elif field.casefold() == "extra_data":
            extra_data.append(value)
        else:
            extra_data.append(f"{field}: {value}")
    user_input = record["input"]
    related = []
    if standard_context:
        related.append("Primary record metadata:\n" + "\n".join(standard_context))
    if extra_data:
        related.append(
            "Extra data (secondary supporting context):\n" + "\n".join(extra_data)
        )
    return user_input + (RECORD_CONTEXT_MARKER + "\n\n".join(related) if related else "")

SYSTEM_MESSAGE = (
    "You are Rama i01. Each training example has a primary input and a supervised output target. "
    "Optional fields from Rama's 11-field record may appear as Primary record metadata to clarify "
    "the task. Fields outside that schema appear under Extra data and are secondary supporting "
    "context: use them only when relevant to clarify or corroborate the primary example. Do not "
    "let Extra data override the primary input/output relationship or introduce a factual claim "
    "that the primary record does not support. Learn to produce the supplied output for the input, "
    "preserving the requested task and format without inventing facts or source details."
)


def load_records(
    path: Path,
    split: str,
    limit: int | None,
    seed: int,
    data_schema: str = "v2",
) -> list[dict]:
    if data_schema == "schema0":
        report = validate_training_jsonl(path)
        if not report["valid"]:
            details = "; ".join(
                f"line {item['line']}: {', '.join(item['errors'])}"
                for item in report["errors"][:5]
            )
            raise ValueError(f"Invalid Schema 0 SFT data in {path}: {details}")
        records = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if limit is not None and len(records) > limit:
            records = random.Random(seed).sample(records, limit)
        return records
    if data_schema != "v2":
        raise ValueError(f"Unsupported training data schema: {data_schema!r}")

    report = validate_sft_jsonl(path, training_ready=True)
    if not report["valid"]:
        raise ValueError(f"Invalid Rama SFT v2 data in {path}: " + "; ".join(report["errors"][:5]))
    records = [normalize_sft_record(json.loads(line))
               for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    records = [record for record in records if record.get("split") == split]
    records = [record for record in records if record.get("quality_metric_status") != "nope"]
    if limit is not None and len(records) > limit:
        records = random.Random(seed).sample(records, limit)
    return records


def _schema0_training_messages(record: dict) -> tuple[list[dict[str, str]], list[int]]:
    messages = [
        {"role": message["role"], "content": message["content"]}
        for message in record["messages"]
    ]
    targets = [
        index for index, message in enumerate(messages)
        if message["role"] == "assistant"
    ]
    return messages, targets


def _schema0_evaluation_cases(record: dict) -> list[dict]:
    messages, target_indices = _schema0_training_messages(record)
    cases = []
    for target_index in target_indices:
        target = messages[target_index]
        prompt = messages[:target_index]
        if not any(message["role"] == "user" for message in prompt):
            continue
        question = next(
            message["content"] for message in reversed(prompt)
            if message["role"] == "user"
        )
        cases.append({
            "record_id": record.get("record_id"),
            "target_turn_index": target_index,
            "question": question,
            "reference_answer": target["content"],
            "messages": prompt,
        })
    return cases


class RamaChatDataset:
    """Small torch Dataset that masks system/user tokens from the causal loss."""
    def __new__(cls, records: list[dict], tokenizer, max_length: int):
        from torch.utils.data import Dataset

        class _Dataset(Dataset):
            def __len__(self):
                return len(records)

            def _encode(self, messages):
                full = tokenizer.apply_chat_template(
                    messages, tokenize=True, add_generation_prompt=False,
                )["input_ids"]
                prompt = tokenizer.apply_chat_template(
                    messages[:-1], tokenize=True, add_generation_prompt=True,
                )["input_ids"]
                if full[:len(prompt)] != prompt:
                    raise ValueError("Chat template did not preserve the assistant prompt prefix.")
                return full, prompt

            def _encode_schema0(self, record):
                messages, target_indices = _schema0_training_messages(record)
                full = tokenizer.apply_chat_template(
                    messages, tokenize=True, add_generation_prompt=False,
                )["input_ids"]
                labels = [-100] * len(full)
                for target_index in target_indices:
                    prefix = tokenizer.apply_chat_template(
                        messages[:target_index],
                        tokenize=True,
                        add_generation_prompt=True,
                    )["input_ids"]
                    target_sequence = tokenizer.apply_chat_template(
                        messages[:target_index + 1],
                        tokenize=True,
                        add_generation_prompt=False,
                    )["input_ids"]
                    if target_sequence[:len(prefix)] != prefix:
                        raise ValueError(
                            f"Chat template did not preserve the assistant prefix "
                            f"for record {record.get('record_id')!r}."
                        )
                    if full[:len(target_sequence)] != target_sequence:
                        raise ValueError(
                            f"Chat template changed tokenization across conversation turns "
                            f"for record {record.get('record_id')!r}."
                        )
                    for token_index in range(len(prefix), len(target_sequence)):
                        labels[token_index] = full[token_index]
                if len(full) > max_length:
                    raise ValueError(
                        f"Schema 0 record {record.get('record_id')!r} tokenizes to {len(full)} "
                        f"tokens, exceeding max_seq_length={max_length}."
                    )
                if all(label == -100 for label in labels):
                    raise ValueError(
                        f"Schema 0 record {record.get('record_id')!r} has no supervised target tokens."
                    )
                return full, labels

            def __getitem__(self, index):
                record = records[index]
                if "messages" in record:
                    full, labels = self._encode_schema0(record)
                    return {
                        "input_ids": full,
                        "attention_mask": [1] * len(full),
                        "labels": labels,
                    }
                messages = [
                    {"role": "system", "content": SYSTEM_MESSAGE},
                    {"role": "user", "content": _training_input(record)},
                    {"role": "assistant", "content": record["output"]},
                ]
                full, prompt = self._encode(messages)

                if len(full) > max_length:
                    target_length = len(full) - len(prompt)
                    # First remove related metadata, keeping the original
                    # input and answer intact whenever they fit.
                    messages[1]["content"] = record["input"]
                    full, prompt = self._encode(messages)
                    # If an unusually long question still exceeds the prompt
                    # budget, trim its tail while preserving the system message.
                    while len(prompt) > max_length - min(target_length, 64):
                        user_tokens = tokenizer.encode(messages[1]["content"], add_special_tokens=False)
                        excess = len(prompt) - (max_length - min(target_length, 64))
                        keep = max(1, len(user_tokens) - excess - 4)
                        if keep >= len(user_tokens):
                            break
                        messages[1]["content"] = tokenizer.decode(
                            user_tokens[:keep], skip_special_tokens=True,
                        )
                        full, prompt = self._encode(messages)
                    if len(prompt) >= max_length:
                        raise ValueError(
                            f"Record {records[index].get('record_id') or index} has a prompt longer than max_length={max_length}."
                        )
                    full = full[:max_length]

                labels = [-100] * len(prompt) + full[len(prompt):]
                return {"input_ids": full, "attention_mask": [1] * len(full), "labels": labels}

        return _Dataset()


class RamaBatchCollator:
    def __init__(self, pad_token_id: int, max_length: int):
        self.pad_token_id = pad_token_id
        self.max_length = max_length

    def __call__(self, examples: list[dict]):
        import torch

        if any(len(row["input_ids"]) > self.max_length for row in examples):
            raise ValueError(f"A tokenized example exceeds max_length={self.max_length}.")
        inputs, masks, labels = [], [], []
        for row in examples:
            padding = self.max_length - len(row["input_ids"])
            inputs.append(row["input_ids"] + [self.pad_token_id] * padding)
            masks.append(row["attention_mask"] + [0] * padding)
            labels.append(row["labels"] + [-100] * padding)
        return {
            "input_ids": torch.tensor(inputs, dtype=torch.long),
            "attention_mask": torch.tensor(masks, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }


def train_with_resume(trainer, checkpoint: Path | None):
    return trainer.train(
        resume_from_checkpoint=str(checkpoint) if checkpoint is not None else None,
    )


def _detect_lora_targets(model) -> list[str]:
    """Find adapter-worthy Linear modules by inspecting the loaded model.

    Prefers attention + MLP projection names common across HF causal LMs
    (q/k/v/o_proj, gate/up/down_proj, c_attn/c_proj, fc1/fc2, query/key/
    value/dense). Returns leaf module names PEFT can target."""
    import re
    import torch.nn as nn

    candidates = []
    pattern = re.compile(
        r"(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj|"
        r"c_attn|c_proj|query|key|value|dense|fc1|fc2|"
        r"qkv|proj|linear)",
        re.IGNORECASE,
    )
    # collect leaf names of nn.Linear modules matching the pattern
    seen = set()
    for name, module in model.named_modules():
        if not isinstance(module, nn.Linear):
            continue
        leaf = name.rsplit(".", 1)[-1]
        if pattern.search(leaf) and "lora" not in name.lower():
            seen.add(leaf)
    # prefer the common projection set, fall back to whatever matched
    preferred = [n for n in (
        "q_proj", "k_proj", "v_proj", "o_proj",
        "gate_proj", "up_proj", "down_proj",
        "c_attn", "c_proj", "query", "key", "value", "dense",
        "fc1", "fc2",
    ) if n in seen]
    if preferred:
        return preferred
    return sorted(seen)[:8]


def build_parser() -> argparse.ArgumentParser:
    _cfg = PROJECT_ROOT / "config" / "config.json"
    if not _cfg.is_file():
        _cfg = PROJECT_ROOT / "config.json"
    config = json.loads(_cfg.read_text(encoding="utf-8"))
    model_path = Path(config["model"]["path"])
    if not model_path.is_absolute():
        model_path = PROJECT_ROOT / model_path

    parser = argparse.ArgumentParser(description="Fine-tune any compatible causal LM as Rama with a LoRA adapter.")
    parser.add_argument("--base-model", type=Path, default=model_path)
    parser.add_argument(
        "--base-model-id", default=config["model"].get("model_id", ""),
    )
    parser.add_argument("--train-data", type=Path)
    parser.add_argument("--validation-data", type=Path)
    parser.add_argument("--test-data", type=Path)
    parser.add_argument("--data-schema", choices=("schema0", "v2"), default="schema0")
    output_path = Path(config["model"].get(
        "training_output", "checkpoints/rama_sft_run",
    ))
    if not output_path.is_absolute():
        output_path = PROJECT_ROOT / output_path
    parser.add_argument("--output-dir", type=Path, default=output_path)
    parser.add_argument("--resume-from-checkpoint", type=Path)
    parser.add_argument("--device", choices=("mps", "cpu"), default="mps")
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--max-steps", type=int, default=-1)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--gradient-accumulation-steps", type=int, default=16)
    parser.add_argument("--learning-rate", type=float, default=1e-4)
    parser.add_argument("--max-seq-length", type=int)
    parser.add_argument("--max-train-samples", type=int)
    parser.add_argument("--max-eval-samples", type=int, default=512)
    parser.add_argument("--lora-rank", type=int, default=8)
    parser.add_argument("--lora-alpha", type=int, default=16)
    parser.add_argument("--lora-dropout", type=float, default=0.05)
    parser.add_argument("--logging-steps", type=int, default=25)
    parser.add_argument("--seed", type=int, default=17)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.max_seq_length is None:
        args.max_seq_length = 640 if args.data_schema == "schema0" else 256
    _cfg = PROJECT_ROOT / "config" / "config.json"
    if not _cfg.is_file():
        _cfg = PROJECT_ROOT / "config.json"
    config = json.loads(_cfg.read_text(encoding="utf-8"))
    paths = config["paths"]
    base_model = args.base_model.resolve()
    if args.data_schema == "schema0":
        if args.train_data is None or args.validation_data is None:
            raise ValueError(
                "Schema 0 is the default training format; select exported SFT files with "
                "--train-data and --validation-data."
            )
        train_path = args.train_data.resolve()
        validation_path = args.validation_data.resolve()
    else:
        train_path = (
            args.train_data.resolve() if args.train_data
            else (PROJECT_ROOT / paths["train_data"]).resolve()
        )
        validation_path = (
            args.validation_data.resolve() if args.validation_data
            else (PROJECT_ROOT / paths["validation_data"]).resolve()
        )
    output_dir = args.output_dir.resolve()
    if not base_model.is_dir():
        raise FileNotFoundError(f"Local base model directory is missing: {base_model}")
    if not train_path.is_file():
        raise FileNotFoundError("The Rama i01 training JSONL file must exist.")
    if not validation_path.is_file():
        raise FileNotFoundError("The Rama i01 validation JSONL file must exist.")
    if args.test_data and not args.test_data.is_file():
        raise FileNotFoundError(f"The selected held-out test JSONL does not exist: {args.test_data}")
    if output_dir.exists() and not args.resume_from_checkpoint:
        raise FileExistsError(f"Choose a fresh adapter output directory; this path already exists: {output_dir}")
    if args.resume_from_checkpoint and not output_dir.is_dir():
        raise FileNotFoundError(f"Resume output directory does not exist: {output_dir}")
    if args.max_seq_length < 64 or args.batch_size < 1 or args.gradient_accumulation_steps < 1:
        raise ValueError("max_seq_length must be at least 64 and batch/accumulation values must be positive.")
    random.seed(args.seed)
    train_records = load_records(
        train_path, "train", args.max_train_samples, args.seed, args.data_schema,
    )
    eval_records = (load_records(
        validation_path, "validation", args.max_eval_samples, args.seed + 1, args.data_schema,
    )
                    if validation_path.is_file() and validation_path.stat().st_size else [])
    if not train_records:
        raise ValueError("The Rama corpus needs at least one training record.")
    settings = {
        "device": args.device,
        "epochs": args.epochs,
        "max_steps": args.max_steps,
        "batch_size": args.batch_size,
        "gradient_accumulation_steps": args.gradient_accumulation_steps,
        "learning_rate": args.learning_rate,
        "max_seq_length": args.max_seq_length,
        "max_train_samples": args.max_train_samples,
        "max_eval_samples": args.max_eval_samples,
        "lora_rank": args.lora_rank,
        "lora_alpha": args.lora_alpha,
        "lora_dropout": args.lora_dropout,
        "logging_steps": args.logging_steps,
        "seed": args.seed,
    }
    test_path = args.test_data.resolve() if args.test_data else None
    run_metadata = build_training_metadata(
        base_model=base_model,
        base_model_id=args.base_model_id,
        train_data=train_path,
        validation_data=validation_path,
        test_data=test_path,
        data_schema=args.data_schema,
        settings=settings,
    )
    resume_checkpoint = None
    if args.resume_from_checkpoint:
        resume_checkpoint, errors = validate_resume_checkpoint(
            args.resume_from_checkpoint, output_dir, run_metadata,
        )
        if errors:
            raise ValueError("Cannot safely resume this run: " + " ".join(errors))
    else:
        output_dir.mkdir(parents=True, exist_ok=False)
    print(
        f"Rama i01 SFT {args.data_schema.upper()}: {len(train_records):,} training, "
        f"{len(eval_records):,} validation records"
    )
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import (
        AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments,
    )

    if args.device == "mps" and not torch.backends.mps.is_available():
        raise RuntimeError("MPS is unavailable. Use --device cpu or check the PyTorch installation.")
    device = args.device
    # The 270M model is small enough for ordinary local LoRA training. Keeping
    # the base in FP32 avoids a bitsandbytes/CUDA dependency and is more stable
    # for MPS training; inference uses FP16 in Gemma3Generator.
    compute_dtype = torch.float32
    tokenizer = AutoTokenizer.from_pretrained(str(base_model), local_files_only=True)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    print(f"Loading the local base model in FP32 on {device}…")
    model = AutoModelForCausalLM.from_pretrained(
        str(base_model), local_files_only=True, use_safetensors=True,
        dtype=compute_dtype, attn_implementation="sdpa",
    )
    model.to(device)
    model.config.use_cache = False
    # Auto-detect LoRA target modules from the loaded architecture — hardcoded
    # Gemma/Llama names silently train nothing on other families.
    target_modules = _detect_lora_targets(model)
    if not target_modules:
        raise RuntimeError(
            "No LoRA target modules found in this architecture. "
            "The model may not expose standard attention/MLP projections."
        )
    print(f"LoRA target modules: {target_modules}")
    lora_config = LoraConfig(
        r=args.lora_rank,
        lora_alpha=args.lora_alpha,
        lora_dropout=args.lora_dropout,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=target_modules,
    )
    model = get_peft_model(model, lora_config)
    model.print_trainable_parameters()

    train_dataset = RamaChatDataset(train_records, tokenizer, args.max_seq_length)
    eval_dataset = RamaChatDataset(eval_records, tokenizer, args.max_seq_length) if eval_records else None
    collator = RamaBatchCollator(tokenizer.pad_token_id, args.max_seq_length)
    train_type_counts = Counter(
        "chat.messages" if args.data_schema == "schema0"
        else record.get("record_type", "rama.sft.v2")
        for record in train_records
    )
    run_config = {
        **run_metadata,
        "assistant_name": "Rama i01",
        "training_data_schema": args.data_schema,
        "training_scope": "schema0" if args.data_schema == "schema0" else "v2_existing_workflow",
        "base_model": str(base_model),
        "base_model_id": args.base_model_id,
        "base_model_family": str(base_model),
        "training_data": str(train_path),
        "validation_data": str(validation_path),
        "test_data": str(test_path) if test_path else None,
        "test_data_sha256": run_metadata["test_data_sha256"],
        "device": device,
        "quantization": "none; FP32 local training",
        "method": "LoRA adapter; base weights remain unchanged",
        "epochs": args.epochs,
        "max_steps": args.max_steps,
        "batch_size": args.batch_size,
        "gradient_accumulation_steps": args.gradient_accumulation_steps,
        "learning_rate": args.learning_rate,
        "max_seq_length": args.max_seq_length,
        "train_records": len(train_records),
        "validation_records": len(eval_records),
        "train_record_types": dict(sorted(train_type_counts.items())),
    }
    if not resume_checkpoint:
        with (output_dir / "run_config.json").open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(run_config, indent=2) + "\n")
    training_args = TrainingArguments(
        output_dir=str(output_dir),
        num_train_epochs=args.epochs,
        max_steps=args.max_steps,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.gradient_accumulation_steps,
        learning_rate=args.learning_rate,
        optim="adamw_torch",
        weight_decay=0.01,
        max_grad_norm=1.0,
        gradient_checkpointing=False,
        eval_strategy="epoch" if eval_records else "no",
        save_strategy="epoch",
        save_total_limit=2,
        load_best_model_at_end=bool(eval_records),
        metric_for_best_model="eval_loss" if eval_records else None,
        greater_is_better=False,
        logging_steps=args.logging_steps,
        logging_first_step=True,
        report_to="none",
        prediction_loss_only=True,
        eval_accumulation_steps=1,
        dataloader_num_workers=0,
        dataloader_pin_memory=False,
        remove_unused_columns=False,
        seed=args.seed,
        use_cache=False,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=train_dataset,
        eval_dataset=eval_dataset,
        data_collator=collator,
        processing_class=tokenizer,
    )
    started = time.time()
    result = train_with_resume(trainer, resume_checkpoint)
    trainer.save_model(str(output_dir))
    tokenizer.save_pretrained(output_dir)
    report = {
        **run_config,
        "status": "completed",
        "elapsed_seconds": round(time.time() - started, 2),
        "train_result": result.metrics,
        "eval_metrics": trainer.evaluate() if eval_records else {},
        "adapter_files": sorted(path.name for path in output_dir.glob("adapter*")),
    }
    (output_dir / "finetune_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
