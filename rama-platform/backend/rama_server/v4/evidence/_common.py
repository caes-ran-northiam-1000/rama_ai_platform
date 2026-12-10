"""Shared helpers for the v4 evidence package.

Kept dependency-free (stdlib only) so ``ledger``, ``provenance``,
``versions`` and ``bridge`` can be imported independently of the FastAPI
app or OWIS services.
"""
from __future__ import annotations

from ...data_paths import canonical_data_root, store_path
import hashlib
import json
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

DEFAULT_DB_NAME = "v4_evidence.sqlite3"


def utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def canonical_json(value: Any) -> str:
    """Deterministic JSON used for hashing and envelope serialization."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def sha256_hex(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def content_hash(content: str | bytes) -> str:
    """Hash of source/artifact content (``sha256:`` prefixed for clarity)."""
    return "sha256:" + sha256_hex(content)


def default_db_path() -> Path:
    """Resolve the active evidence store inside Rama's one data root."""
    return store_path(canonical_data_root(), "v4", DEFAULT_DB_NAME)


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def loads(raw: Any, default: Any = None) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001 - corrupt JSON column degrades to default
        return default
