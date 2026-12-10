"""Config schema v2 — per-leaf metadata: type, range, apply-mode, secrets.

Single source of truth for what every config leaf means, what values are
legal, and what happens when it changes (live / reload_model / reindex /
restart). The UI generates editors from this; validators use it; nothing
else hardcodes leaf semantics.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class Leaf:
    path: str                       # e.g. "generation.temperature"
    type: str                       # int|float|bool|str|path|enum|list|dict
    default: Any = None
    nullable: bool = False
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple | None = None
    apply: str = "live"             # live|reload_model|reindex|restart
    desc: str = ""
    secret: bool = False


LEAVES: dict[str, Leaf] = {leaf.path: leaf for leaf in [
    # generation
    Leaf("generation.temperature", "float", 0.7, minimum=0, maximum=2,
         desc="Sampling temperature", apply="live"),
    Leaf("generation.top_p", "float", 0.9, minimum=0, maximum=1, apply="live"),
    Leaf("generation.top_k", "int", 40, minimum=0, apply="live"),
    Leaf("generation.repetition_penalty", "float", 1.05, minimum=0.8, maximum=2,
         apply="live"),
    Leaf("generation.max_new_tokens", "int", None, minimum=1, nullable=True, apply="live"),
    Leaf("generation.context_length", "int", None, nullable=True, minimum=1,
         apply="reload_model", desc="0/empty = auto from model config"),
    Leaf("generation.system_prompt", "str", "", apply="live",
         desc="System prompt prepended to every generation"),
    Leaf("generation.seed", "int", None, nullable=True, minimum=0, apply="live"),
    # retrieval
    Leaf("retrieval.chunk_tokens", "int", 256, minimum=64, apply="reindex"),
    Leaf("retrieval.chunk_overlap_tokens", "int", 64, minimum=0, apply="reindex"),
    Leaf("retrieval.max_sequence_tokens", "int", 512, minimum=64, apply="reindex"),
    Leaf("retrieval.semantic_enabled", "bool", True, apply="reindex"),
    Leaf("retrieval.semantic_model", "str", "sentence-transformers/all-MiniLM-L6-v2",
         apply="reindex"),
    Leaf("retrieval.semantic_device", "str", "cpu", choices=("cpu", "mps", "cuda"),
         apply="reindex"),
    # paths
    Leaf("paths.knowledge_store", "path", "knowledge_store", apply="restart"),
    Leaf("paths.feedback_store", "path", "feedback", apply="restart"),
    Leaf("paths.users_store", "path", "users", apply="restart"),
    # communication
    Leaf("communication.depth_mode", "enum", "balanced",
         choices=("brief", "balanced", "deep"), apply="live"),
    Leaf("communication.max_generation_tokens", "int", 600, minimum=64, nullable=True, apply="live"),
    Leaf("communication.token_warning_threshold", "float", 0.75,
         minimum=0, maximum=1, apply="live"),
    Leaf("communication.planning_token_budget", "int", 160, minimum=0, apply="live"),
    Leaf("communication.final_token_budget", "int", 320, minimum=0, apply="live"),
    Leaf("communication.target_user_words", "int", 90, minimum=1, apply="live"),
    Leaf("communication.minimum_words", "int", 35, minimum=1, apply="live"),
    Leaf("communication.maximum_words", "int", 240, minimum=1, apply="live"),
    Leaf("communication.context_message_limit", "int", 8, minimum=1, apply="live"),
    Leaf("communication.context_token_limit", "int", 2400, minimum=1, apply="live"),
    Leaf("communication.max_context_passes", "int", 3, minimum=1, apply="live"),
    # evaluation
    Leaf("evaluation.deterministic_enabled", "bool", True, apply="live"),
    Leaf("evaluation.semantic_enabled", "bool", True, apply="live"),
    Leaf("evaluation.revision_enabled", "bool", True, apply="live"),
    Leaf("evaluation.maximum_attempts", "int", 2, minimum=0, maximum=5, apply="live"),
    # performance
    Leaf("performance.execution_profile", "enum", "balanced",
         choices=("balanced", "fast"), apply="live"),
    Leaf("performance.local_runtime_path", "str", "", apply="restart"),
    Leaf("performance.stage_timings_enabled", "bool", True, apply="live"),
    Leaf("performance.parallel_io_enabled", "bool", True, apply="live"),
    Leaf("performance.avoid_model_calls", "bool", False, apply="live"),
    # sentiment
    Leaf("sentiment.enabled", "bool", False, apply="live"),
    Leaf("sentiment.script_path", "path", "", apply="restart"),
    Leaf("sentiment.model_path", "path", "", apply="restart"),
    # device (scalar section)
    Leaf("device", "enum", "auto", choices=("auto", "mps", "cpu", "cuda"),
         apply="reload_model", desc="Compute device for model runtime"),
    # model profile keys live under "model" but are managed by the options
    # dialog; register the leaves the schema owns so validation covers them.
    Leaf("model.path", "path", "", apply="restart"),
    Leaf("model.model_id", "str", "", apply="restart"),
    Leaf("model.adapter_path", "path", "", nullable=True, apply="reload_model"),
    Leaf("model.backend", "str", "", apply="restart"),
    Leaf("model.revision", "str", "", nullable=True, apply="restart"),
    Leaf("model.trust_remote_code", "bool", False, apply="restart"),
    Leaf("model.lora_rank", "int", None, nullable=True, minimum=1, apply="restart"),
    Leaf("model.lora_alpha", "int", None, nullable=True, minimum=1, apply="restart"),
]}


def leaf_for(path: str) -> Leaf | None:
    return LEAVES.get(path)


def leaves_in(section: str) -> list[Leaf]:
    prefix = f"{section}."
    return [l for p, l in LEAVES.items() if p.startswith(prefix)]


def get_leaf(config: dict, path: str) -> Any:
    node = config
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def set_leaf(config: dict, path: str, value: Any) -> None:
    parts = path.split(".")
    node = config
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


class ParseError(ValueError):
    pass


def parse_text(leaf: Leaf, text: str) -> Any:
    """Parse human-entered text strictly by the leaf's declared type.
    Never guesses — a string leaf stays a string even if it looks numeric."""
    text = (text or "").strip()
    if text == "" and leaf.nullable:
        return None
    if leaf.type == "bool":
        low = text.lower()
        if low in {"true", "1", "yes", "on"}:
            return True
        if low in {"false", "0", "no", "off"}:
            return False
        raise ParseError(f"expected true/false, got {text!r}")
    if leaf.type in {"int", "float"}:
        if text.lower() in {"nan", "inf", "-inf", "infinity", "-infinity"}:
            raise ParseError("non-finite numbers are not allowed")
        try:
            value = int(text) if leaf.type == "int" else float(text)
        except ValueError:
            raise ParseError(f"expected {leaf.type}, got {text!r}") from None
        if isinstance(value, float) and not math.isfinite(value):
            raise ParseError("non-finite numbers are not allowed")
        _check_range(leaf, value)
        _check_choices(leaf, value)
        return value
    if leaf.type == "enum":
        if leaf.choices and text not in leaf.choices:
            raise ParseError(f"must be one of {leaf.choices}")
        return text
    if leaf.type == "list":
        return [x.strip() for x in text.split(",") if x.strip()]
    if leaf.type == "dict":
        import json
        try:
            value = json.loads(text)
        except ValueError:
            raise ParseError("invalid JSON") from None
        if not isinstance(value, dict):
            raise ParseError("expected a JSON object")
        return value
    return text  # str, path


def _check_range(leaf: Leaf, value: Any) -> None:
    if leaf.minimum is not None and value < leaf.minimum:
        raise ParseError(f"must be >= {leaf.minimum}")
    if leaf.maximum is not None and value > leaf.maximum:
        raise ParseError(f"must be <= {leaf.maximum}")


def _check_choices(leaf: Leaf, value: Any) -> None:
    if leaf.choices and value not in leaf.choices:
        raise ParseError(f"must be one of {leaf.choices}")


def validate_value(path: str, value: Any) -> list[str]:
    """Validate one leaf value against its schema entry."""
    leaf = LEAVES.get(path)
    if leaf is None:
        return []
    errors = []
    if value is None:
        if not leaf.nullable:
            errors.append(f"{path}: null not allowed")
        return errors
    if isinstance(value, bool) and leaf.type not in {"bool"}:
        errors.append(f"{path}: bool is not a valid {leaf.type}")
        return errors
    try:
        if leaf.type == "int" and not isinstance(value, int):
            errors.append(f"{path}: expected int, got {type(value).__name__}")
        elif leaf.type == "float" and not isinstance(value, (int, float)):
            errors.append(f"{path}: expected number, got {type(value).__name__}")
        elif leaf.type in {"str", "path", "enum"} and not isinstance(value, str):
            errors.append(f"{path}: expected string")
        elif leaf.type == "dict" and not isinstance(value, dict):
            errors.append(f"{path}: expected object")
        elif leaf.type == "list" and not isinstance(value, list):
            errors.append(f"{path}: expected list")
    except Exception:
        pass
    if not errors:
        try:
            _check_range(leaf, value)
            _check_choices(leaf, value)
        except ParseError as exc:
            errors.append(f"{path}: {exc}")
    return errors


# Cross-field rules — registered as small functions over the full config.
CrossRule = Callable[[dict], str | None]

CROSS_RULES: list[CrossRule] = [
    lambda c: (
        "retrieval.chunk_overlap_tokens must be < chunk_tokens"
        if get_leaf(c, "retrieval.chunk_overlap_tokens") is not None
        and get_leaf(c, "retrieval.chunk_tokens") is not None
        and get_leaf(c, "retrieval.chunk_overlap_tokens") >= get_leaf(c, "retrieval.chunk_tokens")
        else None
    ),
    lambda c: (
        "communication.minimum_words must be <= maximum_words"
        if get_leaf(c, "communication.minimum_words") is not None
        and get_leaf(c, "communication.maximum_words") is not None
        and get_leaf(c, "communication.minimum_words") > get_leaf(c, "communication.maximum_words")
        else None
    ),
    lambda c: (
        "communication.target_user_words should be within [minimum_words, maximum_words]"
        if all(get_leaf(c, f"communication.{k}") is not None for k in
               ("target_user_words", "minimum_words", "maximum_words"))
        and not (get_leaf(c, "communication.minimum_words")
                 <= get_leaf(c, "communication.target_user_words")
                 <= get_leaf(c, "communication.maximum_words"))
        else None
    ),
]


def validate_config(config: dict) -> list[str]:
    """Full-config validation: every known leaf + cross-field rules.
    Unknown keys are preserved but reported as warnings (not errors)."""
    errors: list[str] = []
    warnings: list[str] = []

    def walk(node: dict, prefix: str) -> None:
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else key
            leaf = LEAVES.get(path)
            if leaf is None and isinstance(value, dict):
                walk(value, path)
                continue
            if leaf is None:
                warnings.append(f"{path}: not in schema (preserved)")
                continue
            errors.extend(validate_value(path, value))

    walk(config, "")
    for rule in CROSS_RULES:
        try:
            msg = rule(config)
            if msg:
                errors.append(msg)
        except Exception:
            pass
    return errors, warnings


def diff_configs(old: dict, new: dict) -> list[dict]:
    """Leaf-level diff annotated with apply mode."""
    changes = []
    paths = set()
    def collect(node, prefix=""):
        for k, v in node.items():
            p = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                collect(v, p)
            else:
                paths.add(p)
    collect(old); collect(new)
    for path in sorted(paths):
        ov, nv = get_leaf(old, path), get_leaf(new, path)
        if ov != nv:
            leaf = LEAVES.get(path)
            changes.append({
                "path": path,
                "old": ov, "new": nv,
                "apply": leaf.apply if leaf else "restart",
                "secret": bool(leaf and leaf.secret),
            })
    return changes
