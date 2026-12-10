"""Shared helpers for the v4 evidence package.

Kept dependency-free (stdlib only) so ``ledger``, ``provenance``,
``versions`` and ``bridge`` can be imported independently of the FastAPI
app or OWIS services.
"""
from __future__ import annotations

from ...data_paths import store_path
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB_NAME = "v4_evidence.sqlite3"


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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
    """Resolve ``data/v4_evidence.sqlite3``.

    Order: ``RAMA_DATA_ROOT`` env var, then the first ancestor of this file
    containing a ``data/`` directory (``rama-platform/data`` in this repo),
    then ``./data`` relative to the cwd.
    """
    env = os.environ.get("RAMA_DATA_ROOT")
    if env:
        return store_path(Path(env), "v4", DEFAULT_DB_NAME)
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / "data"
        if candidate.is_dir():
            return store_path(candidate, "v4", DEFAULT_DB_NAME)
    return store_path(Path.cwd() / "data", "v4", DEFAULT_DB_NAME)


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
