"""Shared plumbing for ``rama_server.v4.repro``.

Self-contained (does not import the missions slice) so the package can be
lifted or tested in isolation. Mirrors the conventions used by
``v4/missions/_common.py``: ISO-8601 UTC timestamps, ``prefix_hexid`` ids,
canonical sorted-key JSON, sha256 content hashes.
"""
from __future__ import annotations

from ...data_paths import store_path
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

ENV_DB_PATH = "RAMA_V4_REPRO_DB"
DB_FILENAME = "v4_repro.sqlite3"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str = "rep") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def canonical(obj: Any) -> str:
    """Deterministic JSON serialization used for hashing and storage."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def sha256_hex(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def hash_obj(obj: Any) -> str:
    """sha256 over the canonical JSON form of ``obj``."""
    return sha256_hex(canonical(obj))


def dumps(value: Any) -> str | None:
    if value is None:
        return None
    return canonical(value)


def loads(raw: str | None, default: Any = None) -> Any:
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default if default is not None else None


def default_db_path() -> Path:
    """``<backend>/data/v4_repro.sqlite3`` (repo layout), env-overridable."""
    override = os.environ.get(ENV_DB_PATH)
    if override:
        return Path(override)
    # _common.py -> repro -> v4 -> rama_server -> backend
    backend_dir = Path(__file__).resolve().parents[3]
    return store_path(backend_dir / "data", "v4", DB_FILENAME)


# Sections of a record that participate in replay comparison, in the order
# they are reported by ``replay.compare_records``.
CONTEXT_SECTIONS: tuple[str, ...] = (
    "question",
    "scope",
    "plan",
    "sources",
    "retrieval",
    "model",
    "prompt",
    "agent",
    "tools",
    "outputs",
    "interventions",
    "policy_decisions",
    "evaluations",
    "timings",
)

# Determinism disclaimer required by REPRODUCIBILITY.md — surfaced on every
# replay analysis so callers never over-promise reproducibility.
DETERMINISM_NOTE = (
    "Reproducibility records preserve run context; they do not guarantee "
    "deterministic reproduction. Provider/model nondeterminism (sampling, "
    "floating point, hardware, library versions, external APIs) means an "
    "exact replay may legitimately drift."
)
