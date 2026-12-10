"""Rama config control plane — canonical schema, validated patching, revision tracking.

Every Rama app reads ``config.json`` through this module (or ``rama_slm.cli.load_config``,
which delegates here). ``config_me`` is the control-point UI; this module is the
single source of truth for what is configurable, how it is validated, and whether a
change can be applied live or requires an app restart.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Schema registry — every configurable leaf, its type, and live-vs-restart.
# "live" sections are re-read per request by consumers that support hot reload;
# "restart" sections require the owning app to relaunch (or call reload_config).
# ---------------------------------------------------------------------------

SCHEMA: dict[str, dict[str, Any]] = {
    "paths": {"live": False, "desc": "Corpus/account store locations"},
    "model": {"live": False, "desc": "Base model backend, path, adapter, precision"},
    "generation": {"live": True, "desc": "Sampling, context, system prompt"},
    "communication": {"live": True, "desc": "Intent/depth budgets and context limits"},
    "retrieval": {"live": True, "desc": "Hybrid retrieval, semantic index, RRF"},
    "evaluation": {"live": True, "desc": "Deterministic/semantic eval toggles"},
    "performance": {"live": True, "desc": "Stage timings, model-call policy"},
    "sentiment": {"live": True, "desc": "Sentiment classifier enable/paths"},
    "device": {"live": False, "desc": "Default compute device"},
}

# Leaf validators: name -> (cast, predicate, description). Missing entries are
# passed through as strings/bools/lists/dicts untouched.
_LEAF_RULES: dict[str, tuple[str, Callable[[Any], bool], str]] = {
    "context_length": ("int", lambda v: v is None or (isinstance(v, int) and v > 0), "context tokens"),
    "max_new_tokens": ("int", lambda v: v is None or (isinstance(v, int) and v >= 0), "max new tokens (0=auto)"),
    "temperature": ("float", lambda v: isinstance(v, (int, float)) and 0 < v <= 2, "sampling temperature"),
    "top_p": ("float", lambda v: isinstance(v, (int, float)) and 0 < v <= 1, "top-p"),
    "top_k": ("int", lambda v: isinstance(v, int) and v >= 0, "top-k"),
    "repetition_penalty": ("float", lambda v: isinstance(v, (int, float)) and v > 0, "repeat penalty"),
    "num_beams": ("int", lambda v: isinstance(v, int) and v >= 1, "beam count"),
    "learning_rate": ("float", lambda v: isinstance(v, (int, float)) and v > 0, "LR"),
    "batch_size": ("int", lambda v: isinstance(v, int) and v >= 1, "batch size"),
    "epochs": ("float", lambda v: isinstance(v, (int, float)) and v > 0, "epochs"),
    "seed": ("int", lambda v: isinstance(v, int), "random seed"),
    "rrf_k": ("int", lambda v: isinstance(v, int) and v >= 0, "RRF constant"),
    "max_expansions": ("int", lambda v: isinstance(v, int) and v >= 0, "query expansions"),
    "chunk_tokens": ("int", lambda v: isinstance(v, int) and v > 0, "chunk size"),
    "chunk_overlap_tokens": ("int", lambda v: isinstance(v, int) and v >= 0, "chunk overlap"),
    "max_sequence_tokens": ("int", lambda v: isinstance(v, int) and v > 0, "embed seq len"),
    "embedding_batch_size": ("int", lambda v: isinstance(v, int) and v >= 1, "embed batch"),
    "max_revision_attempts": ("int", lambda v: isinstance(v, int) and v >= 0, "eval revisions"),
    "validation_fraction": ("float", lambda v: isinstance(v, (int, float)) and 0 <= v < 1, "val fraction"),
    "test_fraction": ("float", lambda v: isinstance(v, (int, float)) and 0 <= v < 1, "test fraction"),
    "split_seed": ("int", lambda v: isinstance(v, int), "split seed"),
}

_REVISION_FILE = ".config_revision"
_LOCK = threading.Lock()
_mtime_cache: dict[str, tuple[float, int]] = {}


def config_path(project_root: str | Path) -> Path:
    root = Path(project_root)
    canonical = root / "config" / "config.json"
    legacy = root / "config.json"
    if canonical.is_file() or not legacy.is_file():
        return canonical
    return legacy


def revision_path(project_root: str | Path) -> Path:
    return Path(project_root) / _REVISION_FILE


def read_revision(project_root: str | Path) -> int:
    try:
        return int(revision_path(project_root).read_text().strip())
    except (OSError, ValueError):
        return 0


def bump_revision(project_root: str | Path) -> int:
    rev = read_revision(project_root) + 1
    revision_path(project_root).write_text(f"{rev}\n", encoding="utf-8")
    return rev


def _coerce(key: str, raw: Any) -> Any:
    """Coerce a UI string into the leaf's native type using schema rules."""
    if isinstance(raw, str):
        text = raw.strip()
        rule = _LEAF_RULES.get(key)
        if rule:
            cast = {"int": int, "float": float}[rule[0]]
            try:
                return cast(text)
            except ValueError:
                return raw  # let validation report it
        if text.lower() in {"true", "false"}:
            return text.lower() == "true"
        if text == "":
            return ""
        try:
            return int(text)
        except ValueError:
            pass
        try:
            return float(text)
        except ValueError:
            pass
    return raw


def validate_patch(config: dict, patch: dict) -> list[str]:
    """Return human-readable errors for an invalid patch; empty = valid."""
    errors: list[str] = []
    for section, leaves in patch.items():
        if section not in SCHEMA:
            errors.append(f"unknown config section: {section}")
            continue
        if not isinstance(leaves, dict):
            # scalar section leaf (e.g. device: "auto")
            value = _coerce(section, leaves)
            rule = _LEAF_RULES.get(section)
            if rule and not rule[1](value):
                errors.append(f"{section}: invalid value ({leaves!r})")
            continue
        for key, raw in leaves.items():
            value = _coerce(key, raw)
            rule = _LEAF_RULES.get(key)
            if rule and not rule[1](value):
                errors.append(f"{section}.{key}: invalid {rule[2]} ({raw!r})")
    return errors


def apply_patch(project_root: str | Path, patch: dict, *, backup: bool = True) -> dict:
    """Merge ``patch`` into config.json with validation + .bak + revision bump.

    Returns the new full config. Raises ValueError on invalid patch (no write).
    """
    root = Path(project_root)
    path = config_path(root)
    current = load_config(path, strict=True)  # never patch over a corrupt file
    errors = validate_patch(current, patch)
    if errors:
        raise ValueError("; ".join(errors))
    new = deepcopy(current)
    for section, leaves in patch.items():
        if not isinstance(leaves, dict):
            new[section] = _coerce(section, leaves)
            continue
        node = new.setdefault(section, {})
        if not isinstance(node, dict):
            node = {}
            new[section] = node
        for key, raw in leaves.items():
            node[key] = _coerce(key, raw)
    if backup and path.exists():
        bak = path.with_suffix(".json.bak")
        try:
            import shutil
            shutil.copy2(path, bak)
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(new, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    with _LOCK:
        bump_revision(root)
        # sentinel forces the next config_changed() to report a change
        _mtime_cache[str(path)] = (-1, -1)
    return new


def load_config(path: str | Path | None = None, *, strict: bool = False) -> dict:
    """Load config.json (or given path); tolerant of missing files.

    strict=True raises ConfigCorruptError on parse failure — used by
    apply_patch so a corrupt file is never silently overwritten (F28)."""
    p = Path(path) if path else config_path(Path.cwd())
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
        if strict:
            raise ConfigCorruptError(f"{p} is not a JSON object")
        return {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        if strict:
            raise ConfigCorruptError(f"cannot parse {p}: {exc}") from exc
        return {}


class ConfigCorruptError(RuntimeError):
    pass


def config_changed(project_root: str | Path) -> bool:
    """Cheap revision+mtime check for hot-reload consumers. Call reload_config()
    when this returns True. First call primes the cache and returns False."""
    root = Path(project_root)
    path = config_path(root)
    rev = read_revision(root)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        mtime = 0
    key = str(path)
    cached = _mtime_cache.get(key)
    _mtime_cache[key] = (mtime, rev)
    return cached is not None and cached != (mtime, rev)


def reloadable_sections() -> list[str]:
    return [name for name, meta in SCHEMA.items() if meta["live"]]
