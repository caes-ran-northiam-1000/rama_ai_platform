#!/usr/bin/env python3
"""LoRA fine-tune a local Qwen3 causal model on Rama Schema 0 chat-SFT data."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from pathlib import Path

from rama_slm.data.schema0_training import validate_training_jsonl, validate_training_record

QWEN3_MODEL_TYPE = "qwen3"
LORA_TARGET_MODULES = (
    "q_proj", "k_proj", "v_proj", "o_proj",
    "gate_proj", "up_proj", "down_proj",
)


def _token_ids(tokenizer, messages: list[dict[str, str]], add_generation_prompt: bool) -> list[int]:
    encoded = tokenizer.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=add_generation_prompt,
        enable_thinking=False,
    )
    token_ids = encoded["input_ids"]
    if token_ids and isinstance(token_ids[0], list):
        if len(token_ids) != 1:
            raise ValueError("Expected one tokenized chat sequence.")
        token_ids = token_ids[0]
    return list(token_ids)


def _fit_prompt_messages(
    messages: list[dict[str, str]],
    tokenizer,
    max_prompt_length: int,
) -> list[dict[str, str]]:
    system = messages[:1] if messages and messages[0]["role"] == "system" else []
    dialogue = messages[len(system):]
    selected = []

    def prompt_ids(candidate: list[dict[str, str]]) -> list[int]:
        return _token_ids(tokenizer, system + candidate, add_generation_prompt=True)

    for message in reversed(dialogue):
        candidate = [message, *selected]
        if len(prompt_ids(candidate)) <= max_prompt_length:
            selected = candidate
            continue
        if not selected and message["role"] == "user":
            content_ids = tokenizer.encode(message["content"], add_special_tokens=False)
            low, high = 0, len(content_ids)
            while low < high:
                middle = (low + high + 1) // 2
                shortened = tokenizer.decode(
                    content_ids[:middle], skip_special_tokens=True,
                )
                candidate_message = {**message, "content": shortened}
                if len(prompt_ids([candidate_message])) <= max_prompt_length:
                    low = middle
                else:
                    high = middle - 1
            shortened = tokenizer.decode(content_ids[:low], skip_special_tokens=True)
            if shortened:
                selected = [{**message, "content": shortened}]
        break

    fitted = system + selected
    if not any(message["role"] == "user" for message in fitted):
        raise ValueError("Prompt truncation could not preserve the current user message.")
    if len(prompt_ids(selected)) > max_prompt_length:
        raise ValueError("Prompt truncation could not meet the configured token limit.")
    return fitted


def build_chunked_examples(
    records: list[dict],
    tokenizer,
    max_seq_length: int = 1024,
    chunk_overlap: int = 128,
    max_prompt_length: int | None = None,
) -> list[dict[str, list[int]]]:
    """Make assistant-only loss windows while preserving prompts and answer context."""
    if max_seq_length < 2:
        raise ValueError("max_seq_length must be at least 2.")
    if chunk_overlap < 0 or chunk_overlap >= max_seq_length:
        raise ValueError("chunk_overlap must be non-negative and smaller than max_seq_length.")
    if max_prompt_length is not None and not 1 <= max_prompt_length < max_seq_length:
        raise ValueError("max_prompt_length must be positive and smaller than max_seq_length.")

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
            prompt_messages = messages[:target_index]
            prompt_ids = _token_ids(tokenizer, prompt_messages, add_generation_prompt=True)
            if max_prompt_length is not None and len(prompt_ids) > max_prompt_length:
                prompt_messages = _fit_prompt_messages(
                    prompt_messages, tokenizer, max_prompt_length,
                )
                prompt_ids = _token_ids(
                    tokenizer, prompt_messages, add_generation_prompt=True,
                )
            target_ids = _token_ids(
                tokenizer, [*prompt_messages, message], add_generation_prompt=False,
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
            answer_ids = target_ids[len(prompt_ids):]
            if not answer_ids:
                raise ValueError(
                    f"Record {record_id!r}, message {target_index} has no target tokens."
                )
            if len(prompt_ids) >= max_seq_length:
                raise ValueError(
                    f"Prompt for record {record_id!r}, message {target_index} uses "
                    f"{len(prompt_ids)} tokens, not less than max_seq_length={max_seq_length}."
                )

            target_start = 0
            while target_start < len(answer_ids):
                context_start = max(0, target_start - chunk_overlap)
                context_ids = answer_ids[context_start:target_start]
                target_capacity = max_seq_length - len(prompt_ids) - len(context_ids)
                if target_capacity < 1:
                    raise ValueError(
                        f"Prompt plus overlap leaves no target capacity for record {record_id!r}."
                    )
                target_end = min(len(answer_ids), target_start + target_capacity)
                input_ids = prompt_ids + context_ids + answer_ids[target_start:target_end]
                labels = (
                    [-100] * (len(prompt_ids) + len(context_ids))
                    + answer_ids[target_start:target_end]
                )
                if len(input_ids) > max_seq_length:
                    raise ValueError("Internal error: a Qwen training window exceeds max_seq_length.")
                examples.append({
                    "input_ids": input_ids,
                    "attention_mask": [1] * len(input_ids),
                    "labels": labels,
                })
                target_start = target_end

        if target_count == 0:
            raise ValueError(f"Record {record_id!r} has no assistant target.")
    return examples


def make_data_collator(pad_token_id: int, max_seq_length: int):
    def collate(examples: list[dict[str, list[int]]]) -> dict:
        import torch

        if not examples:
            raise ValueError("Cannot collate an empty batch.")
        if any(len(row["input_ids"]) > max_seq_length for row in examples):
            raise ValueError(f"A tokenized example exceeds max_seq_length={max_seq_length}.")
        padded_length = max(len(row["input_ids"]) for row in examples)
        input_ids, attention_masks, labels = [], [], []
        for row in examples:
            padding = padded_length - len(row["input_ids"])
            input_ids.append(row["input_ids"] + [pad_token_id] * padding)
            attention_masks.append(row["attention_mask"] + [0] * padding)
            labels.append(row["labels"] + [-100] * padding)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attention_masks, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }

    return collate


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_records(path: Path, limit: int | None, seed: int) -> list[dict]:
    report = validate_training_jsonl(path)
    if not report["valid"]:
        details = "; ".join(
            f"line {item['line']}: {', '.join(item['errors'])}"
            for item in report["errors"][:5]
        )
        raise ValueError(f"Invalid Schema 0 chat-SFT data in {path}: {details}")
    records = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if limit is not None and len(records) > limit:
        records = random.Random(seed).sample(records, limit)
    return records


def _assert_disjoint_splits(splits: dict[str, list[dict]]) -> None:
    messages_to_split = {}
    for split_name, records in splits.items():
        for record in records:
            key = json.dumps(record["messages"], ensure_ascii=False, separators=(",", ":"))
            previous_split = messages_to_split.setdefault(key, split_name)
            if previous_split != split_name:
                raise ValueError(
                    f"Exact duplicate message content appears in both {previous_split} "
                    f"and {split_name}; split groups before training."
                )


def _validate_resume_checkpoint(
    checkpoint_path: Path,
    output_dir: Path,
    run_config: dict,
) -> Path:
    checkpoint = checkpoint_path.expanduser().resolve()
    destination = output_dir.expanduser().resolve()
    if checkpoint.parent != destination:
        raise ValueError("Resume checkpoint must be directly inside the selected output directory.")
    if not destination.is_dir():
        raise FileNotFoundError(f"Resume output directory does not exist: {destination}")
    config_path = destination / "run_config.json"
    if not config_path.is_file():
        raise FileNotFoundError(f"Run metadata is missing: {config_path}")
    saved_config = json.loads(config_path.read_text(encoding="utf-8"))
    if saved_config != run_config:
        raise ValueError(
            "Cannot resume: model, data hashes, or training settings differ from this run."
        )
    required_files = {
        "trainer_state.json",
        "optimizer.pt",
        "scheduler.pt",
        "rng_state.pth",
        "adapter_config.json",
        "adapter_model.safetensors",
    }
    if not checkpoint.is_dir():
        raise FileNotFoundError(f"Resume checkpoint does not exist: {checkpoint}")
    missing = sorted(name for name in required_files if not (checkpoint / name).is_file())
    if missing:
        raise ValueError(
            f"Resume checkpoint is incomplete: {', '.join(missing)}"
        )
    return checkpoint


def build_parser() -> argparse.ArgumentParser:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-model", type=Path,
        default=project_root / "Qwen : Qwen3-0.6B",
        help="Local Qwen3 model directory.",
    )
    parser.add_argument("--train-data", required=True, type=Path)
    parser.add_argument("--validation-data", required=True, type=Path)
    parser.add_argument("--test-data", type=Path, help="Held-out file; recorded but never trained on.")
    parser.add_argument("--output-dir", required=True, type=Path, help="New adapter output directory.")
    parser.add_argument(
        "--resume-from-checkpoint", type=Path,
        help="Resume from a complete checkpoint in this run's output directory.",
    )
    parser.add_argument("--device", choices=("mps", "cpu"), default="mps")
    parser.add_argument("--precision", choices=("bf16", "fp16", "fp32"), default="bf16")
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--max-steps", type=int, default=-1)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--gradient-accumulation-steps", type=int, default=16)
    parser.add_argument("--learning-rate", type=float, default=1e-4)
    parser.add_argument("--max-seq-length", type=int, default=1024)
    parser.add_argument("--chunk-overlap", type=int, default=128)
    parser.add_argument("--max-train-samples", type=int)
    parser.add_argument("--max-eval-samples", type=int, default=128)
    parser.add_argument("--save-steps", type=int, default=5)
    parser.add_argument("--lora-rank", type=int, default=8)
    parser.add_argument("--lora-alpha", type=int, default=16)
    parser.add_argument("--lora-dropout", type=float, default=0.05)
    parser.add_argument("--logging-steps", type=int, default=10)
    parser.add_argument("--seed", type=int, default=17)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    base_model = args.base_model.expanduser().resolve()
    train_path = args.train_data.expanduser().resolve()
    validation_path = args.validation_data.expanduser().resolve()
    test_path = args.test_data.expanduser().resolve() if args.test_data else None
    output_dir = args.output_dir.expanduser().resolve()

    for path, label in ((train_path, "Training"), (validation_path, "Validation")):
        if not path.is_file():
            raise FileNotFoundError(f"{label} JSONL does not exist: {path}")
    if test_path is not None and not test_path.is_file():
        raise FileNotFoundError(f"Held-out test JSONL does not exist: {test_path}")
    if not base_model.is_dir():
        raise FileNotFoundError(f"Local Qwen3 model directory does not exist: {base_model}")
    if output_dir.exists() and not args.resume_from_checkpoint:
        raise FileExistsError(f"Choose a fresh adapter output directory: {output_dir}")
    if args.device == "cpu" and args.max_seq_length > 2048:
        raise ValueError("CPU training on this local workflow is limited to 2,048 tokens.")
    if args.epochs <= 0 or args.max_steps == 0 or args.max_steps < -1:
        raise ValueError("epochs must be positive and max_steps must be -1 or a positive integer.")
    if args.batch_size < 1 or args.gradient_accumulation_steps < 1:
        raise ValueError("batch-size and gradient-accumulation-steps must be positive.")
    if args.learning_rate <= 0 or args.lora_rank < 1 or args.lora_alpha < 1:
        raise ValueError("learning-rate, lora-rank, and lora-alpha must be positive.")
    if not 0 <= args.lora_dropout < 1:
        raise ValueError("lora-dropout must be in the range [0, 1).")
    if args.max_seq_length < 64 or args.logging_steps < 1:
        raise ValueError("max-seq-length must be at least 64 and logging-steps must be positive.")
    if args.save_steps < 1:
        raise ValueError("save-steps must be positive.")
    if args.max_train_samples is not None and args.max_train_samples < 1:
        raise ValueError("max-train-samples must be positive when supplied.")
    if args.max_eval_samples < 1:
        raise ValueError("max-eval-samples must be positive.")

    train_records = _load_records(train_path, args.max_train_samples, args.seed)
    validation_records = _load_records(
        validation_path, args.max_eval_samples, args.seed + 1,
    )
    split_records = {"train": train_records, "validation": validation_records}
    if test_path is not None:
        split_records["test"] = _load_records(test_path, None, args.seed + 2)
    _assert_disjoint_splits(split_records)
    if not train_records:
        raise ValueError("The training split must contain at least one record.")

    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import (
        AutoConfig,
        AutoModelForCausalLM,
        AutoTokenizer,
        Trainer,
        TrainingArguments,
    )

    if args.device == "mps" and not torch.backends.mps.is_available():
        raise RuntimeError("MPS is unavailable. Use --device cpu or check the PyTorch installation.")
    config = AutoConfig.from_pretrained(base_model, local_files_only=True)
    if config.model_type != QWEN3_MODEL_TYPE:
        raise ValueError(
            f"This trainer requires model_type={QWEN3_MODEL_TYPE!r}; "
            f"the selected model is {config.model_type!r}."
        )
    if args.max_seq_length > config.max_position_embeddings:
        raise ValueError(
            f"max_seq_length={args.max_seq_length} exceeds the model limit "
            f"of {config.max_position_embeddings}."
        )

    tokenizer = AutoTokenizer.from_pretrained(base_model, local_files_only=True)
    if not tokenizer.chat_template:
        raise ValueError("The selected Qwen3 tokenizer does not define a chat template.")
    if tokenizer.pad_token_id is None:
        if tokenizer.eos_token is None:
            raise ValueError("The tokenizer has neither a pad token nor an EOS token.")
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"

    train_dataset = build_chunked_examples(
        train_records, tokenizer, args.max_seq_length, args.chunk_overlap,
    )
    eval_dataset = (
        build_chunked_examples(
            validation_records, tokenizer, args.max_seq_length, args.chunk_overlap,
        )
        if validation_records else []
    )
    if not train_dataset:
        raise ValueError("No assistant-target chunks were produced from the training split.")

    settings = {
        "device": args.device,
        "precision": args.precision,
        "epochs": args.epochs,
        "max_steps": args.max_steps,
        "batch_size": args.batch_size,
        "gradient_accumulation_steps": args.gradient_accumulation_steps,
        "learning_rate": args.learning_rate,
        "max_seq_length": args.max_seq_length,
        "chunk_overlap": args.chunk_overlap,
        "max_train_samples": args.max_train_samples,
        "max_eval_samples": args.max_eval_samples,
        "save_steps": args.save_steps,
        "lora_rank": args.lora_rank,
        "lora_alpha": args.lora_alpha,
        "lora_dropout": args.lora_dropout,
        "seed": args.seed,
    }
    run_config = {
        "trainer": "rama.qwen3_lora.schema0.v2",
        "base_model": str(base_model),
        "base_model_type": config.model_type,
        "base_model_architecture": config.architectures,
        "training_data": str(train_path),
        "training_data_sha256": _sha256(train_path),
        "validation_data": str(validation_path),
        "validation_data_sha256": _sha256(validation_path),
        "test_data": str(test_path) if test_path else None,
        "test_data_sha256": _sha256(test_path) if test_path else None,
        "train_records": len(train_records),
        "train_chunks": len(train_dataset),
        "validation_records": len(validation_records),
        "validation_chunks": len(eval_dataset),
        "chunking": "assistant-only loss; prompt repeated per chunk; overlapping prior answer tokens are context-only",
        "settings": settings,
    }
    resume_checkpoint = (
        _validate_resume_checkpoint(args.resume_from_checkpoint, output_dir, run_config)
        if args.resume_from_checkpoint else None
    )

    print(
        f"Qwen3 Schema 0 LoRA: {len(train_records):,} training records "
        f"({len(train_dataset):,} chunks), {len(validation_records):,} validation records "
        f"({len(eval_dataset):,} chunks) on {args.device} in {args.precision.upper()}."
    )
    print("The 8 GB Mac shares memory between the OS and MPS; start with a short pilot.")
    compute_dtype = {
        "bf16": torch.bfloat16,
        "fp16": torch.float16,
        "fp32": torch.float32,
    }[args.precision]
    model = AutoModelForCausalLM.from_pretrained(
        base_model,
        local_files_only=True,
        use_safetensors=True,
        dtype=compute_dtype,
        attn_implementation="sdpa",
    )
    available_modules = {
        name.rsplit(".", 1)[-1]
        for name, _ in model.named_modules()
    }
    missing_modules = set(LORA_TARGET_MODULES) - available_modules
    if missing_modules:
        raise ValueError(
            "The selected Qwen3 model is missing expected LoRA modules: "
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
        max_steps=args.max_steps,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.gradient_accumulation_steps,
        learning_rate=args.learning_rate,
        bf16=args.precision == "bf16",
        fp16=args.precision == "fp16",
        optim="adamw_torch",
        weight_decay=0.01,
        max_grad_norm=1.0,
        gradient_checkpointing=True,
        eval_strategy="no",
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=2,
        load_best_model_at_end=False,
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
        eval_dataset=eval_dataset or None,
        data_collator=make_data_collator(tokenizer.pad_token_id, args.max_seq_length),
        processing_class=tokenizer,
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
        "eval_metrics": trainer.evaluate() if eval_dataset else {},
        "adapter_files": sorted(path.name for path in output_dir.glob("adapter*")),
    }
    with (output_dir / "finetune_report.json").open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
