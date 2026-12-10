"""Canonical JSON + request fingerprints for V5 execution — pure, no I/O.

:func:`canonical_json` produces a byte-stable serialization (sorted keys,
no whitespace) so semantically identical payloads hash identically.
:func:`request_fingerprint` binds a payload to an idempotency *scope* —
two identical payloads under different scopes produce different digests,
which is what makes scoped idempotency keys safe to reuse.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from typing import Any

SCHEMA_VERSION = "v5.idempotency/1"
FINGERPRINT_PREFIX = "sha256:"


def _normalize(value: Any) -> Any:
    """Recursively coerce ``value`` into JSON-canonical primitives."""
    if value is None or isinstance(value, (str, int, float, bool)):
        if isinstance(value, float) and value != value:  # NaN
            raise ValueError("canonical_json cannot encode NaN")
        return value
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key in sorted(value, key=lambda k: str(k)):
            out[str(key)] = _normalize(value[key])
        return out
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_normalize(v) for v in value), key=repr)
    if hasattr(value, "model_dump"):  # pydantic v2 model
        return _normalize(value.model_dump(mode="json"))
    if hasattr(value, "__dataclass_fields__"):
        import dataclasses
        return _normalize(dataclasses.asdict(value))
    raise TypeError(
        f"canonical_json cannot encode {type(value).__name__}")


def canonical_json(payload: Any) -> str:
    """Deterministic JSON serialization: sorted keys, minimal separators.

    Dict key order never affects the output; tuples become arrays, sets are
    sorted, datetimes are ISO-8601 UTC, pydantic models/dataclasses are
    dumped. Non-finite floats and unknown types raise.
    """
    return json.dumps(
        _normalize(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def request_fingerprint(scope: str, payload: Any) -> str:
    """Stable ``sha256:<hex>`` digest binding ``payload`` to ``scope``.

    The fingerprint input is ``{"scope": scope, "payload": payload}``
    canonicalized — so identical payloads under different scopes hash
    differently, and dict key order inside ``payload`` is irrelevant.
    """
    if not scope:
        raise ValueError("idempotency scope must be a non-empty string")
    doc = {"scope": scope, "payload": payload}
    digest = hashlib.sha256(canonical_json(doc).encode("utf-8")).hexdigest()
    return f"{FINGERPRINT_PREFIX}{digest}"
