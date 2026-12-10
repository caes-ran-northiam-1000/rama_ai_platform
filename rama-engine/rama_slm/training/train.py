"""Scratch training with optional validation-based checkpoint selection."""
from __future__ import annotations

import copy
import json
import math
import random
from contextlib import nullcontext
from pathlib import Path

from .common import encode_record_windows, make_batch, seed_everything, select_device


def _read_objective_records(path: str | Path, split: str, objective: str) -> list[dict]:
    """Read only fields needed for training, avoiding retained nested metadata."""
    records = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            item = json.loads(line)
            if item.get("split") != split:
                raise ValueError(f"{path}:{line_number}: split={item.get('split')!r} is not allowed here.")
            if item.get("objective") != objective:
                continue
            metadata = item.get("metadata", {})
            source = (metadata.get("source_group") or metadata.get("source_file")) if isinstance(metadata, dict) else None
            records.append({
                "record_id": item.get("record_id", ""),
                "split": split,
                "objective": objective,
                "text": item.get("text", ""),
                "prompt": item.get("prompt", ""),
                "target": item.get("target", ""),
                "source": str(source or "unknown source"),
            })
    return records


def _source_loss_weights(source_token_counts: dict[str, int], enabled: bool) -> dict[str, float]:
    sources = [source for source, count in source_token_counts.items() if count > 0]
    if not enabled or len(sources) < 2:
        return {source: 1.0 for source in sources}
    total_tokens = sum(source_token_counts[source] for source in sources)
    return {source: total_tokens / (len(sources) * source_token_counts[source]) for source in sources}


def _validation_loss(model, examples, sources, source_weights, micro_batch_size: int,
                    device, torch, functional, fp16_enabled: bool = False) -> float:
    total_loss = 0.0
    total_tokens = 0
    model.eval()
    with torch.no_grad():
        for start in range(0, len(examples), micro_batch_size):
            indices = list(range(start, min(start + micro_batch_size, len(examples))))
            x, y = make_batch(examples, indices, device)
            amp_context = (torch.autocast(device_type=device, dtype=torch.float16)
                           if fp16_enabled else nullcontext())
            with amp_context:
                logits = model(x)
            per_token_loss = functional.cross_entropy(
                logits.float().reshape(-1, logits.size(-1)), y.reshape(-1),
                ignore_index=-100, reduction="none",
            ).view(len(indices), -1)
            weights = torch.tensor([source_weights.get(sources[index], 1.0) for index in indices],
                                   dtype=per_token_loss.dtype, device=device).unsqueeze(1)
            loss = (per_token_loss * weights).sum()
            total_loss += float(loss.cpu())
            total_tokens += int((y != -100).sum().item())
    model.train()
    if total_tokens == 0:
        raise ValueError("Validation set has no target tokens for this objective.")
    return total_loss / total_tokens


def train(dataset: str | Path, tokenizer_path: str | Path, output: str | Path, objective: str,
          config: dict | None = None, init_checkpoint: str | Path | None = None, device: str = "auto",
          resume_checkpoint: str | Path | None = None,
          validation_dataset: str | Path | None = None, epochs: int | None = None,
          use_full_pass: bool = True) -> dict:
    import torch
    from torch.nn import functional as F
    from ..model.checkpoint import load_checkpoint, save_checkpoint
    from ..model.tokenizer import ByteBPETokenizer
    from ..model.transformer import RamaTransformer

    if init_checkpoint and resume_checkpoint:
        raise ValueError("Use either --init-checkpoint or --resume, not both.")
    config = {"d_model": 128, "n_heads": 4, "n_layers": 4, "block_size": 256, "dropout": 0.1,
              "batch_size": 8, "gradient_accumulation_steps": 1, "steps": 500,
              "learning_rate": 0.0003, "optimizer": "adamw", "warmup_ratio": 0.0,
              "max_grad_norm": 1.0, "weight_decay": 0.01, "fp16": False,
              "seed": 17, "deterministic": True, "balance_sources": True, **(config or {})}
    seed_everything(int(config["seed"]), bool(config["deterministic"]))
    device = select_device(device)
    optimizer_name = str(config["optimizer"]).casefold()
    if optimizer_name not in {"adamw", "adam"}:
        raise ValueError("optimizer must be 'adamw' or 'adam'.")
    learning_rate = float(config["learning_rate"])
    weight_decay = float(config["weight_decay"])
    dropout = float(config["dropout"])
    warmup_ratio = float(config["warmup_ratio"])
    max_grad_norm = float(config["max_grad_norm"])
    fp16_enabled = bool(config["fp16"])
    if learning_rate <= 0:
        raise ValueError("learning_rate must be positive.")
    if weight_decay < 0 or max_grad_norm < 0:
        raise ValueError("weight_decay and max_grad_norm cannot be negative.")
    if not 0 <= dropout < 1:
        raise ValueError("dropout must be in [0, 1).")
    if not 0 <= warmup_ratio < 1:
        raise ValueError("warmup_ratio must be in [0, 1).")
    if fp16_enabled and device not in {"cuda", "mps"}:
        raise ValueError("fp16 requires CUDA or MPS; disable fp16 or select a supported accelerator.")
    records = _read_objective_records(dataset, "train", objective)
    if not records:
        raise ValueError("No training records found. Training accepts split=train records only.")

    tokenizer_path = Path(tokenizer_path)
    if not tokenizer_path.exists():
        raise FileNotFoundError(f"Tokenizer not found at {tokenizer_path}; train it from the training split first.")
    tokenizer = ByteBPETokenizer.load(tokenizer_path)
    checkpoint_payload = None
    if init_checkpoint or resume_checkpoint:
        model, checkpoint_tokenizer, checkpoint_payload = load_checkpoint(
            resume_checkpoint or init_checkpoint, device=device,
        )
        if checkpoint_tokenizer.vocab_size != tokenizer.vocab_size or checkpoint_tokenizer.merges != tokenizer.merges:
            raise ValueError("Continuation checkpoint must use the same tokenizer.")
        if resume_checkpoint and checkpoint_payload.get("training_state", {}).get("objective") != objective:
            raise ValueError("--resume requires a checkpoint from the same stage; use --init-checkpoint to begin a new stage.")
        if isinstance(model.config, dict):
            model.config["dropout"] = dropout
        for module in model.modules():
            if isinstance(module, torch.nn.Dropout):
                module.p = dropout
        model.train()
    else:
        model = RamaTransformer(
            vocab_size=tokenizer.vocab_size, d_model=int(config["d_model"]),
            n_heads=int(config["n_heads"]), n_layers=int(config["n_layers"]),
            block_size=int(config["block_size"]), dropout=float(config["dropout"]),
        ).to(device)

    block_size = model.config["block_size"]
    training_examples = []
    training_sources = []
    for record in records:
        windows = encode_record_windows(record, tokenizer, objective, block_size, {"train"})
        training_examples.extend(windows)
        training_sources.extend([record["source"]] * len(windows))
    if not training_examples:
        raise ValueError("Training records contain no usable target tokens.")
    training_target_tokens = sum(sum(label != -100 for label in window[1]) for window in training_examples)
    training_source_token_counts = {}
    for source, window in zip(training_sources, training_examples):
        training_source_token_counts[source] = training_source_token_counts.get(source, 0) + sum(
            label != -100 for label in window[1]
        )
    balance_sources = bool(config.get("balance_sources", True))
    source_loss_weights = _source_loss_weights(training_source_token_counts, balance_sources)
    validation_records = []
    validation_examples = []
    validation_sources = []
    validation_record_count = 0
    if validation_dataset:
        validation_records = _read_objective_records(validation_dataset, "validation", objective)
        validation_record_count = len(validation_records)
        validation_limit = int(config.get("validation_sample_size", 512))
        if validation_limit > 0 and len(validation_records) > validation_limit:
            validation_rng = random.Random(int(config["seed"]) + 1)
            validation_records = validation_rng.sample(validation_records, validation_limit)
        for record in validation_records:
            windows = encode_record_windows(record, tokenizer, objective, block_size, {"validation"})
            validation_examples.extend(windows)
            validation_sources.extend([record["source"]] * len(windows))
    validation_source_token_counts = {}
    for source, window in zip(validation_sources, validation_examples):
        validation_source_token_counts[source] = validation_source_token_counts.get(source, 0) + sum(
            label != -100 for label in window[1]
        )
    validation_source_weights = _source_loss_weights(validation_source_token_counts, balance_sources)

    previous_state = (checkpoint_payload or {}).get("training_state", {})
    previous_optimizer = previous_state.get("optimizer")
    if resume_checkpoint and previous_optimizer and previous_optimizer != optimizer_name:
        raise ValueError("Cannot resume with a different optimizer; use --init-checkpoint to start a new stage.")
    optimizer_class = torch.optim.AdamW if optimizer_name == "adamw" else torch.optim.Adam
    optimizer = optimizer_class(model.parameters(), lr=learning_rate, weight_decay=weight_decay)
    if resume_checkpoint and previous_state.get("optimizer_state"):
        optimizer.load_state_dict(previous_state["optimizer_state"])

    batch_size = int(config["batch_size"])
    gradient_accumulation_steps = int(config.get("gradient_accumulation_steps", 1))
    micro_batch_size = int(config.get("micro_batch_size", batch_size))
    if batch_size < 1 or gradient_accumulation_steps < 1 or micro_batch_size < 1:
        raise ValueError("batch_size, gradient_accumulation_steps, and micro_batch_size must be positive.")
    effective_batch_size = batch_size * gradient_accumulation_steps
    full_pass_steps = math.ceil(len(training_examples) / effective_batch_size)
    configured_steps = int(config["steps"])
    if configured_steps < 1:
        raise ValueError("steps must be positive.")
    epochs = epochs if epochs is not None else config.get("epochs")
    if epochs is not None:
        epochs = int(epochs)
        if epochs < 1:
            raise ValueError("epochs must be positive.")
        steps = full_pass_steps * epochs
        minimum_validation_step = full_pass_steps
        minimum_steps_before_early_stopping = full_pass_steps
    else:
        # By default, don't stop before every training window has been
        # consumed at least once. An explicit --steps can request a shorter run.
        steps = max(configured_steps, full_pass_steps) if use_full_pass else configured_steps
        minimum_validation_step = full_pass_steps if use_full_pass else 1
        minimum_steps_before_early_stopping = full_pass_steps if use_full_pass else 0
    if resume_checkpoint and "warmup_steps" in previous_state:
        warmup_steps = int(previous_state["warmup_steps"])
    else:
        warmup_steps = math.ceil(steps * warmup_ratio)
    scaler = torch.amp.GradScaler("cuda") if fp16_enabled and device == "cuda" else None
    if scaler is not None and resume_checkpoint and previous_state.get("scaler_state"):
        scaler.load_state_dict(previous_state["scaler_state"])
    eval_every = int(config.get("eval_every", 100))
    patience = int(config.get("early_stopping_patience", 0))
    if validation_examples and eval_every < 1:
        raise ValueError("eval_every must be positive when validation data is enabled.")
    if patience < 0:
        raise ValueError("early_stopping_patience cannot be negative.")

    rng = random.Random(int(config["seed"]))
    sample_order = list(range(len(training_examples)))
    rng.shuffle(sample_order)
    sample_cursor = 0
    start_step = int(previous_state.get("steps_completed", 0)) if resume_checkpoint else 0
    if resume_checkpoint and previous_state.get("sampler_state"):
        saved_sampler = previous_state["sampler_state"]
        if isinstance(saved_sampler, dict) and saved_sampler.get("algorithm") == "shuffle_windows_without_replacement_v2":
            rng.setstate(saved_sampler["rng_state"])
            sample_order = list(saved_sampler["order"])
            sample_cursor = int(saved_sampler["cursor"])
            if len(sample_order) != len(training_examples) or sorted(sample_order) != list(range(len(training_examples))):
                raise ValueError("Saved sampler order does not match the current training dataset.")
            if not 0 <= sample_cursor <= len(sample_order):
                raise ValueError("Saved sampler cursor is outside the training dataset.")
        else:
            # Older checkpoints sampled source rows rather than token windows.
            # Keep their optimizer state and resume with a fresh window order.
            rng.setstate(saved_sampler.get("rng_state") if isinstance(saved_sampler, dict) else saved_sampler)
            sample_order = list(range(len(training_examples)))
            rng.shuffle(sample_order)

    def sampler_snapshot():
        return {
            "algorithm": "shuffle_windows_without_replacement_v2",
            "rng_state": rng.getstate(),
            "order": list(sample_order),
            "cursor": sample_cursor,
        }

    if resume_checkpoint and previous_state.get("torch_rng_state") is not None:
        torch.set_rng_state(previous_state["torch_rng_state"].cpu())
        if device.startswith("cuda") and previous_state.get("cuda_rng_state"):
            torch.cuda.set_rng_state_all(previous_state["cuda_rng_state"])

    history = []
    validation_history = list(previous_state.get("validation_history", [])) if resume_checkpoint else []
    best_validation_loss = float(previous_state.get("best_validation_loss", float("inf"))) if resume_checkpoint else float("inf")
    best_step = start_step if resume_checkpoint and best_validation_loss < float("inf") else 0
    best_model_state = {key: value.detach().cpu().clone() for key, value in model.state_dict().items()}
    best_optimizer_state = copy.deepcopy(optimizer.state_dict())
    best_scaler_state = copy.deepcopy(scaler.state_dict()) if scaler is not None else None
    best_sampler_state = sampler_snapshot()
    best_torch_rng_state = torch.get_rng_state()
    best_cuda_rng_state = torch.cuda.get_rng_state_all() if device.startswith("cuda") else None
    no_improvement = 0
    completed_steps = 0
    training_tokens_seen = 0
    training_tokens_seen_by_source = {source: 0 for source in training_source_token_counts}
    model.train()

    for step in range(1, steps + 1):
        if sample_cursor >= len(sample_order):
            sample_order = list(range(len(training_examples)))
            rng.shuffle(sample_order)
            sample_cursor = 0
        end_cursor = min(sample_cursor + effective_batch_size, len(sample_order))
        indices = sample_order[sample_cursor:end_cursor]
        sample_cursor = end_cursor
        batch_examples = [training_examples[index] for index in indices]
        batch_sources = [training_sources[index] for index in indices]
        target_token_count = sum(sum(label != -100 for label in example[1]) for example in batch_examples)
        if target_token_count < 1:
            raise ValueError("The sampled batch contains no target tokens.")
        training_tokens_seen += target_token_count
        for source, example in zip(batch_sources, batch_examples):
            training_tokens_seen_by_source[source] = training_tokens_seen_by_source.get(source, 0) + sum(
                label != -100 for label in example[1]
            )
        batch_source_weights = [source_loss_weights.get(source, 1.0) for source in batch_sources]
        optimizer.zero_grad(set_to_none=True)
        accumulated_loss = None
        for start in range(0, len(batch_examples), micro_batch_size):
            micro_indices = list(range(start, min(start + micro_batch_size, len(batch_examples))))
            x, y = make_batch(batch_examples, micro_indices, device)
            amp_context = (torch.autocast(device_type=device, dtype=torch.float16)
                           if fp16_enabled else nullcontext())
            with amp_context:
                logits = model(x)
            per_token_loss = F.cross_entropy(
                logits.float().reshape(-1, logits.size(-1)), y.reshape(-1),
                ignore_index=-100, reduction="none",
            ).view(len(micro_indices), -1)
            weights = torch.tensor([batch_source_weights[index] for index in micro_indices],
                                   dtype=per_token_loss.dtype, device=device).unsqueeze(1)
            loss_sum = (per_token_loss * weights).sum()
            normalized_loss = loss_sum / target_token_count
            if scaler is not None:
                scaler.scale(normalized_loss).backward()
            else:
                normalized_loss.backward()
            accumulated_loss = loss_sum.detach() if accumulated_loss is None else accumulated_loss + loss_sum.detach()
        global_step = start_step + step
        warmup_scale = min(1.0, global_step / warmup_steps) if warmup_steps else 1.0
        current_learning_rate = learning_rate * warmup_scale
        for parameter_group in optimizer.param_groups:
            parameter_group["lr"] = current_learning_rate
        if scaler is not None:
            scaler.unscale_(optimizer)
        if max_grad_norm > 0:
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_grad_norm)
        if scaler is not None:
            scaler.step(optimizer)
            scaler.update()
        else:
            optimizer.step()
        completed_steps = step
        if step == 1 or step % max(1, int(config.get("log_every", 50))) == 0 or step == steps:
            history.append({"step": global_step, "loss": float((accumulated_loss / target_token_count).cpu()),
                            "learning_rate": current_learning_rate})

        should_evaluate = validation_examples and (step % eval_every == 0 or step == steps)
        if should_evaluate:
            val_loss = _validation_loss(model, validation_examples, validation_sources,
                                        validation_source_weights, micro_batch_size, device, torch, F,
                                        fp16_enabled=fp16_enabled)
            validation_history.append({"step": global_step, "loss": val_loss})
            if val_loss < best_validation_loss and step >= minimum_validation_step:
                best_validation_loss = val_loss
                best_step = global_step
                best_model_state = {key: value.detach().cpu().clone() for key, value in model.state_dict().items()}
                best_optimizer_state = copy.deepcopy(optimizer.state_dict())
                best_scaler_state = copy.deepcopy(scaler.state_dict()) if scaler is not None else None
                best_sampler_state = sampler_snapshot()
                best_torch_rng_state = torch.get_rng_state()
                best_cuda_rng_state = torch.cuda.get_rng_state_all() if device.startswith("cuda") else None
                no_improvement = 0
            elif step >= minimum_validation_step:
                no_improvement += 1
            model.train()
            if patience and no_improvement >= patience and step >= minimum_steps_before_early_stopping:
                break

    if validation_examples:
        model.load_state_dict(best_model_state)
        steps_completed = best_step
        saved_optimizer_state = best_optimizer_state
        saved_scaler_state = best_scaler_state
        saved_sampler_state = best_sampler_state
        saved_torch_rng_state = best_torch_rng_state
        saved_cuda_rng_state = best_cuda_rng_state
    else:
        steps_completed = start_step + completed_steps
        saved_optimizer_state = optimizer.state_dict()
        saved_scaler_state = scaler.state_dict() if scaler is not None else None
        saved_sampler_state = sampler_snapshot()
        saved_torch_rng_state = torch.get_rng_state()
        saved_cuda_rng_state = torch.cuda.get_rng_state_all() if device.startswith("cuda") else None

    prior_loss_history = previous_state.get("loss_history", []) if resume_checkpoint else []
    prior_val_history = previous_state.get("validation_history", []) if resume_checkpoint else []
    training_state = {
        "objective": objective,
        "steps_completed": steps_completed,
        "steps_this_run": completed_steps,
        "seed": config["seed"],
        "optimizer": optimizer_name,
        "learning_rate": learning_rate,
        "warmup_steps": warmup_steps,
        "batch_size": batch_size,
        "gradient_accumulation_steps": gradient_accumulation_steps,
        "effective_batch_size": effective_batch_size,
        "max_grad_norm": max_grad_norm,
        "weight_decay": weight_decay,
        "dropout": dropout,
        "fp16": fp16_enabled,
        "fp16_gradient_scaler": scaler is not None,
        "loss_history": prior_loss_history + [entry for entry in history if entry["step"] <= steps_completed],
        "validation_history": prior_val_history + validation_history[len(prior_val_history):],
        "best_validation_loss": best_validation_loss if validation_examples else None,
        "best_validation_step": best_step if validation_examples else None,
        "optimizer_state": saved_optimizer_state,
        "scaler_state": saved_scaler_state,
        "sampler_state": saved_sampler_state,
        "torch_rng_state": saved_torch_rng_state,
        "cuda_rng_state": saved_cuda_rng_state,
    }
    path = save_checkpoint(
        output, model, tokenizer, training_state=training_state,
        metadata={"dataset": Path(dataset).name, "dataset_rows": len(records),
                  "training_windows": len(training_examples),
                  "optimizer": optimizer_name, "learning_rate": learning_rate,
                  "warmup_ratio": warmup_ratio, "warmup_steps": warmup_steps,
                  "batch_size": batch_size,
                  "gradient_accumulation_steps": gradient_accumulation_steps,
                  "effective_batch_size": effective_batch_size,
                  "micro_batch_size": micro_batch_size,
                  "max_grad_norm": max_grad_norm, "weight_decay": weight_decay,
                  "dropout": dropout, "fp16": fp16_enabled,
                  "fp16_gradient_scaler": scaler is not None,
                  "training_target_tokens": training_target_tokens,
                  "training_tokens_seen": training_tokens_seen,
                  "training_tokens_seen_by_source": training_tokens_seen_by_source,
                  "training_source_token_counts": training_source_token_counts,
                  "source_loss_weights": source_loss_weights,
                  "source_balanced": balance_sources and len(source_loss_weights) > 1,
                  "validation_dataset": Path(validation_dataset).name if validation_dataset else None,
                  "validation_rows": validation_record_count, "device": device,
                  "validation_examples_scored": len(validation_examples)},
    )
    return {
        "checkpoint": str(path), "device": device, "training_rows": len(records),
        "training_windows": len(training_examples),
        "training_target_tokens": training_target_tokens,
        "training_tokens_seen": training_tokens_seen,
        "training_tokens_seen_by_source": training_tokens_seen_by_source,
        "training_source_token_counts": training_source_token_counts,
        "source_loss_weights": source_loss_weights,
        "source_balanced": balance_sources and len(source_loss_weights) > 1,
        "optimizer": optimizer_name, "learning_rate": learning_rate,
        "warmup_ratio": warmup_ratio, "warmup_steps": warmup_steps,
        "batch_size": batch_size,
        "gradient_accumulation_steps": gradient_accumulation_steps,
        "effective_batch_size": effective_batch_size,
        "micro_batch_size": micro_batch_size,
        "max_grad_norm": max_grad_norm, "weight_decay": weight_decay,
        "dropout": dropout, "fp16": fp16_enabled,
        "fp16_gradient_scaler": scaler is not None,
        "full_pass_steps": full_pass_steps,
        "steps_planned": steps,
        "epochs_requested": epochs,
        "training_set_fully_consumed": completed_steps >= full_pass_steps,
        "validation_rows": validation_record_count,
        "validation_examples_scored": len(validation_examples), "steps_this_run": completed_steps,
        "steps_completed": steps_completed, "loss_history": history,
        "validation_history": validation_history,
        "best_validation_loss": best_validation_loss if validation_examples else None,
        "best_validation_step": best_step if validation_examples else None,
    }
