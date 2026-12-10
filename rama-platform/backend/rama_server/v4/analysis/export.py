"""Analytics export — JSON and CSV serialization for analytic results.

``export_json`` produces a stable, JSON-serializable document.
``export_csv`` flattens a result into rows; it requires the caller (or the
helpers here) to describe which part of the payload is tabular via
``rows_key`` and optional ``columns`` ordering.
"""
from __future__ import annotations

import csv
import io
import json
from typing import Any
from collections.abc import Mapping, Sequence


def export_json(payload: Any, *, indent: int = 2,
                sort_keys: bool = True) -> str:
    """Serialize *payload* to a JSON string (ASCII-safe by default off).

    ``ensure_ascii=False`` keeps unicode terms readable; ``sort_keys`` gives
    deterministic diffs for cached exports.
    """
    return json.dumps(payload, indent=indent, sort_keys=sort_keys,
                      ensure_ascii=False, default=str)


def _flatten_row(row: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten nested dicts/lists one level into ``a.b``/``a.0`` columns."""
    if isinstance(row, Mapping):
        out: dict[str, Any] = {}
        for k, v in row.items():
            key = f"{prefix}{k}" if not prefix else f"{prefix}.{k}"
            out.update(_flatten_row(v, key))
        return out
    if isinstance(row, (list, tuple)):
        out = {}
        for i, v in enumerate(row):
            out.update(_flatten_row(v, f"{prefix}[{i}]"))
        return out
    return {prefix or "value": row}


def rows_from_result(result: Mapping[str, Any], *,
                     rows_key: str | None = None) -> list[dict[str, Any]]:
    """Extract a list-of-dicts table from an analytics payload.

    Resolution order: explicit ``rows_key`` path (dot-separated) → first
    list-of-mappings value → ``result`` itself if it is a list (wrapped).
    """
    if rows_key:
        # Accept keys relative to the result body ("documents") or to the
        # full runner payload ("result.documents").
        keys = [rows_key]
        if rows_key.startswith("result."):
            keys.append(rows_key[len("result."):])
        elif rows_key == "result":
            keys.append("")
        last_error: Exception | None = None
        for key in keys:
            node: Any = result
            for part in key.split(".") if key else []:
                if isinstance(node, Mapping):
                    node = node.get(part)
                else:
                    node = None
                    break
            if isinstance(node, list):
                return [_flatten_row(r) for r in node]
            last_error = ValueError(
                f"rows_key {rows_key!r} did not resolve to a list")
        raise last_error or ValueError(
            f"rows_key {rows_key!r} did not resolve to a list")
    # Heuristic: first list-of-mappings value. Check one level of nesting
    # (runner payload {"result": {...}}) then the mapping's own values.
    def _is_table(v: Any) -> bool:
        return (isinstance(v, list) and bool(v)
                and all(isinstance(r, Mapping) for r in v))

    inner = result.get("result") if isinstance(result, Mapping) else None
    if isinstance(inner, Mapping):
        for value in inner.values():
            if _is_table(value):
                return [_flatten_row(r) for r in value]
    if isinstance(result, Mapping):
        for value in result.values():
            if _is_table(value):
                return [_flatten_row(r) for r in value]
    if _is_table(result):
        return [_flatten_row(r) for r in result]
    raise ValueError(
        "no tabular rows found; pass rows_key to disambiguate")


def export_csv(payload: Mapping[str, Any] | Sequence[Any], *,
               rows_key: str | None = None,
               columns: Sequence[str] | None = None) -> str:
    """Flatten *payload* into CSV text.

    ``payload`` may be a full query-runner payload (``{"result": {...}}``)
    or a bare result mapping. ``rows_key`` selects the tabular section;
    ``columns`` fixes column order (extra columns appended alphabetically).
    """
    table = payload.get("result", payload) if isinstance(
        payload, Mapping) else payload
    rows = rows_from_result(
        table if isinstance(table, Mapping) else {"items": table},
        rows_key=rows_key)
    if not rows:
        return ""
    fieldnames: list[str] = []
    seen: set[str] = set()
    if columns:
        fieldnames.extend(columns)
        seen.update(columns)
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                fieldnames.append(key)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames,
                            extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if row.get(k) is None else row.get(k))
                         for k in fieldnames})
    return buf.getvalue()


__all__ = ["export_json", "export_csv", "rows_from_result"]
