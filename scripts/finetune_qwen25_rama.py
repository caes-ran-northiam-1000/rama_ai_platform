#!/usr/bin/env python3
"""LoRA fine-tune local Qwen2.5-0.5B on a prepared Rama Schema 0 split."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from rama_slm.data.schema0_training import validate_training_jsonl
from scripts.finetune_qwen3_rama import (
    _assert_disjoint_splits,
    _sha256,
    _token_ids,
    _validate_resume_checkpoint,
    build_chunked_examples,
    make_data_collator,
    validate_training_record,
)

QWEN2_MODEL_TYPE = "qwen2"
LORA_TARGET_MODULES = (
    "q_proj", "k_proj", "v_proj", "o_proj",
    "gate_proj", "up_proj", "down_proj",
)


def _load_records(path: Path) -> list[dict]:
    report = validate_training_jsonl(path)
    if not report["valid"]:
        details = "; ".join(
            f"line {item['line']}: {', '.join(item['errors'])}"
            for item in report["errors"][:5]
        )
        raise ValueError(f"Invalid Schema 0 chat-SFT data in {path}: {details}")
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def build_full_examples(
    records: list[dict],
    tokenizer,
    max_seq_length: int,
) -> list[dict[str, list[int]]]:
    """Keep every assistant response whole; reject overlong samples instead of chunking."""
    examples = []
    for record_index, record in enumerate(records):
        errors = validate_training_record(record)
        if errors:
            record_id = record.get("record_id") if isinstance(record, dict) else None
            raise ValueError(
                f"Invalid chat-SFT record {record_id or record_index}: " + "; ".join(errors)
            )
        messages = record["messages"]
        record_id = record.get("record_id") or record_index
        target_count = 0

        for target_index, message in enumerate(messages):
            if message["role"] != "assistant":
                continue
            target_count += 1
            prompt_ids = _token_ids(
                tokenizer, messages[:target_index], add_generation_prompt=True,
            )
            target_ids = _token_ids(
                tokenizer, messages[:target_index + 1], add_generation_prompt=False,
            )
            if target_ids[:len(prompt_ids)] != prompt_ids:
                end_token_id = tokenizer.convert_tokens_to_ids("<|im_end|>")
                if end_token_id is None:
                    raise ValueError(
                        f"Tokenizer cannot resolve the assistant turn marker for "
                        f"record {record_id!r}, message {target_index}."
                    )
                target_ids = (
                    prompt_ids
                    + tokenizer.encode(message["content"], add_special_tokens=False)
                    + [end_token_id]
                )
            if len(target_ids) > max_seq_length:
                raise ValueError(
                    f"Full example for record {record_id!r}, message {target_index} "
                    f"contains {len(target_ids)} tokens, exceeding max_seq_length="
                    f"{max_seq_length}. Increase the limit; this trainer does not "
                    "truncate or chunk examples."
                )
            answer_start = len(prompt_ids)
            if answer_start >= len(target_ids):
                raise ValueError(
                    f"Record {record_id!r}, message {target_index} has no target tokens."
                )
            examples.append({
                "input_ids": target_ids,
                "attention_mask": [1] * len(target_ids),
                "labels": [-100] * answer_start + target_ids[answer_start:],
            })

        if target_count == 0:
            raise ValueError(f"Record {record_id!r} has no assistant target.")
    return examples


def build_parser() -> argparse.ArgumentParser:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-model", type=Path, default=project_root / "Qwen_Qwen2.5-0.5B",
        help="Local Qwen2.5 model directory; no Hub download is performed.",
    )
    parser.add_argument(
        "--train-data", type=Path,
        default=project_root / "data/qwen2.5_0.5b_combined_90_10/sft/train.jsonl",
    )
    parser.add_argument(
        "--validation-data", type=Path,
        default=project_root / "data/qwen2.5_0.5b_combined_90_10/sft/validation.jsonl",
    )
    parser.add_argument(
        "--output-dir", type=Path,
        default=project_root / "checkpoints/qwen2.5_0.5b_combined_full_lora",
    )
    parser.add_argument("--resume-from-checkpoint", type=Path)
    parser.add_argument("--device", choices=("mps", "cpu"), default="mps")
    parser.add_argument("--precision", choices=("bf16", "fp32"), default="bf16")
    parser.add_argument("--epochs", type=float, default=3.0)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--gradient-accumulation-steps", type=int, default=8)
    parser.add_argument("--learning-rate", type=float, default=5e-5)
    parser.add_argument("--max-seq-length", type=int, default=4096)
    parser.add_argument(
        "--chunk-long-examples",
        action="store_true",
        help="Split long assistant responses into windows to reduce activation memory.",
    )
    parser.add_argument(
        "--chunk-overlap", type=int, default=128,
        help="Prior answer tokens retained as context in chunked mode.",
    )
    parser.add_argument("--save-steps", type=int, default=20)
    parser.add_argument("--eval-steps", type=int, default=20)
    parser.add_argument("--lora-rank", type=int, default=8)
    parser.add_argument("--lora-alpha", type=int, default=16)
    parser.add_argument("--lora-dropout", type=float, default=0.05)
    parser.add_argument("--logging-steps", type=int, default=5)
    parser.add_argument("--seed", type=int, default=17)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    base_model = args.base_model.expanduser().resolve()
    train_path = args.train_data.expanduser().resolve()
    validation_path = args.validation_data.expanduser().resolve()
    output_dir = args.output_dir.expanduser().resolve()

    for path, label in ((train_path, "Training"), (validation_path, "Validation")):
        if not path.is_file():
            raise FileNotFoundError(f"{label} JSONL does not exist: {path}")
    if not base_model.is_dir():
        raise FileNotFoundError(f"Local Qwen2.5 model directory does not exist: {base_model}")
    if output_dir.exists() and not args.resume_from_checkpoint:
        raise FileExistsError(f"Choose a fresh adapter output directory: {output_dir}")
    if args.device == "cpu" and args.max_seq_length > 2048:
        raise ValueError("CPU training on this local workflow is limited to 2,048 tokens.")
    if args.epochs <= 0 or args.batch_size < 1 or args.gradient_accumulation_steps < 1:
        raise ValueError("epochs and batch/accumulation sizes must be positive.")
    if args.learning_rate <= 0 or args.lora_rank < 1 or args.lora_alpha < 1:
        raise ValueError("learning-rate, lora-rank, and lora-alpha must be positive.")
    if not 0 <= args.lora_dropout < 1:
        raise ValueError("lora-dropout must be in the range [0, 1).")
    if args.max_seq_length < 64 or args.logging_steps < 1:
        raise ValueError("Sequence length must be at least 64 and logging steps must be positive.")
    if args.chunk_overlap < 0 or args.chunk_overlap >= args.max_seq_length:
        raise ValueError("chunk-overlap must be non-negative and smaller than max-seq-length.")
    if args.save_steps < 1 or args.eval_steps < 1:
        raise ValueError("save-steps and eval-steps must be positive.")
    if args.eval_steps % args.save_steps:
        raise ValueError("eval-steps must be a multiple of save-steps.")

    train_records = _load_records(train_path)
    validation_records = _load_records(validation_path)
    _assert_disjoint_splits({"train": train_records, "validation": validation_records})
    if not train_records or not validation_records:
        raise ValueError("Both training and validation splits must contain records.")

    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import (
        AutoConfig,
        AutoModelForCausalLM,
        AutoTokenizer,
        EarlyStoppingCallback,
        Trainer,
        TrainingArguments,
    )

    if args.device == "mps" and not torch.backends.mps.is_available():
        raise RuntimeError("MPS is unavailable. Use --device cpu or check the PyTorch installation.")
    config = AutoConfig.from_pretrained(base_model, local_files_only=True)
    if config.model_type != QWEN2_MODEL_TYPE:
        raise ValueError(
            f"This trainer requires model_type={QWEN2_MODEL_TYPE!r}; "
            f"the selected model is {config.model_type!r}."
        )
    if args.max_seq_length > config.max_position_embeddings:
        raise ValueError(
            f"max_seq_length={args.max_seq_length} exceeds the model limit "
            f"of {config.max_position_embeddings}."
        )

    tokenizer = AutoTokenizer.from_pretrained(base_model, local_files_only=True)
    if not tokenizer.chat_template:
        raise ValueError("The selected Qwen2.5 tokenizer does not define a chat template.")
    if tokenizer.pad_token_id is None:
        if tokenizer.eos_token is None:
            raise ValueError("The tokenizer has neither a pad token nor an EOS token.")
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"

    if args.chunk_long_examples:
        max_prompt_length = args.max_seq_length - args.chunk_overlap - 1
        if max_prompt_length < 1:
            raise ValueError(
                "max-seq-length must leave room for the chunk overlap and target tokens."
            )
        train_dataset = build_chunked_examples(
            train_records,
            tokenizer,
            args.max_seq_length,
            args.chunk_overlap,
            max_prompt_length=max_prompt_length,
        )
        eval_dataset = build_chunked_examples(
            validation_records,
            tokenizer,
            args.max_seq_length,
            args.chunk_overlap,
            max_prompt_length=max_prompt_length,
        )
    else:
        train_dataset = build_full_examples(train_records, tokenizer, args.max_seq_length)
        eval_dataset = build_full_examples(validation_records, tokenizer, args.max_seq_length)
    if not train_dataset or not eval_dataset:
        raise ValueError("Training and validation data must both produce assistant-target examples.")

    settings = {
        "device": args.device,
        "precision": args.precision,
        "epochs": args.epochs,
        "batch_size": args.batch_size,
        "gradient_accumulation_steps": args.gradient_accumulation_steps,
        "learning_rate": args.learning_rate,
        "max_seq_length": args.max_seq_length,
        "lora_rank": args.lora_rank,
        "lora_alpha": args.lora_alpha,
        "lora_dropout": args.lora_dropout,
        "save_steps": args.save_steps,
        "eval_steps": args.eval_steps,
        "early_stopping_patience": 4,
        "seed": args.seed,
    }
    if args.chunk_long_examples:
        settings["chunk_long_examples"] = True
        settings["chunk_overlap"] = args.chunk_overlap
    run_config = {
        "trainer": "rama.qwen2.5_lora.schema0.v2",
        "base_model": str(base_model),
        "base_model_type": config.model_type,
        "base_model_architecture": config.architectures,
        "training_data": str(train_path),
        "training_data_sha256": _sha256(train_path),
        "validation_data": str(validation_path),
        "validation_data_sha256": _sha256(validation_path),
        "train_records": len(train_records),
        "train_examples": len(train_dataset),
        "validation_records": len(validation_records),
        "validation_examples": len(eval_dataset),
        "sequence_handling": (
            "assistant-only loss windows; prompt repeated per chunk; overlapping prior "
            "answer tokens are context-only"
            if args.chunk_long_examples
            else "one full sequence per assistant response; no truncation or chunking; "
            "prompt tokens are masked from loss"
        ),
        "settings": settings,
    }
    resume_checkpoint = (
        _validate_resume_checkpoint(args.resume_from_checkpoint, output_dir, run_config)
        if args.resume_from_checkpoint else None
    )

    print(
        f"Qwen2.5 Schema 0 LoRA: {len(train_records):,} training records "
        f"({len(train_dataset):,} {'chunks' if args.chunk_long_examples else 'full examples'}), "
        f"{len(validation_records):,} validation records "
        f"({len(eval_dataset):,} {'chunks' if args.chunk_long_examples else 'full examples'}) "
        f"on {args.device} "
        f"in {args.precision.upper()}."
    )
    compute_dtype = {"bf16": torch.bfloat16, "fp32": torch.float32}[args.precision]
    model = AutoModelForCausalLM.from_pretrained(
        base_model,
        local_files_only=True,
        use_safetensors=True,
        dtype=compute_dtype,
        attn_implementation="sdpa",
    )
    available_modules = {name.rsplit(".", 1)[-1] for name, _ in model.named_modules()}
    missing_modules = set(LORA_TARGET_MODULES) - available_modules
    if missing_modules:
        raise ValueError(
            "The selected Qwen2.5 model is missing expected LoRA modules: "
            + ", ".join(sorted(missing_modules))
        )
    model.config.use_cache = False
    model.to(args.device)
    model = get_peft_model(
        model,
        LoraConfig(
            r=args.lora_rank,
            lora_alpha=args.lora_alpha,
            lora_dropout=args.lora_dropout,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=list(LORA_TARGET_MODULES),
        ),
    )
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model.print_trainable_parameters()

    if resume_checkpoint is None:
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=False, exist_ok=False)
        with (output_dir / "run_config.json").open("x", encoding="utf-8") as handle:
            json.dump(run_config, handle, ensure_ascii=False, indent=2)
            handle.write("\n")

    training_args = TrainingArguments(
        output_dir=str(output_dir),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.gradient_accumulation_steps,
        learning_rate=args.learning_rate,
        bf16=args.precision == "bf16",
        optim="adamw_torch",
        weight_decay=0.01,
        max_grad_norm=1.0,
        gradient_checkpointing=True,
        eval_strategy="steps",
        eval_steps=args.eval_steps,
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=3,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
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
        use_cpu=args.device == "cpu",
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=train_dataset,
        eval_dataset=eval_dataset,
        data_collator=make_data_collator(tokenizer.pad_token_id, args.max_seq_length),
        processing_class=tokenizer,
        callbacks=[EarlyStoppingCallback(early_stopping_patience=1)],
    )
    started = time.time()
    train_result = trainer.train(
        resume_from_checkpoint=str(resume_checkpoint) if resume_checkpoint else None,
    )
    trainer.save_model(str(output_dir))
    tokenizer.save_pretrained(output_dir)
    report = {
        **run_config,
        "status": "completed",
        "elapsed_seconds": round(time.time() - started, 2),
        "train_result": train_result.metrics,
        "eval_metrics": trainer.evaluate(),
        "best_checkpoint": trainer.state.best_model_checkpoint,
        "best_eval_loss": trainer.state.best_metric,
        "adapter_files": sorted(path.name for path in output_dir.glob("adapter*")),
    }
    with (output_dir / "finetune_report.json").open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
