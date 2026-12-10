"""Allowlisted computation operations for the V5 safe executor v1.

Every op is a pure function ``op(tables, args, params) -> dict`` registered
in ``OPS``. There is deliberately NO generic expression evaluator, NO
import of user code, NO file/network access inside ops — they see only the
already-loaded in-memory ``Table`` objects. Adding an op means adding a
reviewed function here; nothing else in the executor changes.

Supported v1 surface (Phase-6 blueprint P6-WP05 subset):
- ``describe``   — schema inference + per-column profiles (any #inputs)
- ``aggregate``  — group-by + summary metrics (single input)
- ``correlate``  — pearson / spearman correlations (single input)
"""
from __future__ import annotations

import math
import statistics
from typing import Any
from collections.abc import Callable

import numpy as np

from .io import InputError, Table, column_values, iter_numeric_pairs

MAX_GROUPS = 10_000          # aggregate output cap — refuse silent truncation
MAX_CORR_PAIRS = 50          # cap on auto-generated column pairs
AGGREGATIONS = frozenset({"count", "sum", "mean", "min", "max", "std", "distinct"})


# ---------------------------------------------------------------- helpers

def _require_single_table(op: str, tables: list[Table]) -> Table:
    if len(tables) != 1:
        raise InputError(
            "UNSUPPORTED_INPUT",
            f"op {op!r} requires exactly 1 input table, got {len(tables)}")
    return tables[0]


def _numeric(table: Table, col: str) -> tuple[list[float], int]:
    vals, nulls = column_values(table, col, numeric=True)
    return [float(v) for v in vals], nulls


def _infer_type(table: Table, col: str) -> str:
    """Column type: integer | number | boolean | string.

    Numeric parsing decides integer-vs-number; a column whose non-empty
    cells are exclusively true/false/0/1 is boolean. Everything else is
    string — type inference is conservative and recorded in the output.
    """
    idx = table.columns.index(col)
    seen = 0
    bool_cells = 0
    all_int = True
    any_numeric = False
    for row in table.rows:
        cell = row[idx].strip().lower()
        if not cell:
            continue
        seen += 1
        if cell in ("true", "false", "0", "1"):
            bool_cells += 1
        try:
            f = float(cell)
            any_numeric = True
            if not f.is_integer():
                all_int = False
        except ValueError:
            all_int = False
    if seen == 0:
        return "empty"
    if bool_cells == seen:
        return "boolean"
    if not any_numeric:
        return "string"
    return "integer" if all_int else "number"


def _profile_column(table: Table, col: str) -> dict[str, Any]:
    idx = table.columns.index(col)
    nulls = sum(1 for r in table.rows if not r[idx].strip())
    profile: dict[str, Any] = {
        "name": col,
        "type": _infer_type(table, col),
        "non_null": table.row_count - nulls,
        "nulls": nulls,
    }
    if profile["type"] in ("integer", "number"):
        vals, _ = _numeric(table, col)
        if vals:
            profile.update({
                "min": min(vals), "max": max(vals),
                "mean": statistics.fmean(vals),
                "std": statistics.stdev(vals) if len(vals) > 1 else 0.0,
            })
    elif profile["type"] == "string":
        distinct = {r[idx] for r in table.rows if r[idx].strip()}
        profile["distinct"] = len(distinct)
    return profile


# ------------------------------------------------------------------- ops

def op_describe(tables: list[Table], args: dict[str, Any],
                params: dict[str, Any]) -> dict[str, Any]:
    """Profile every input table: inferred schema + column stats."""
    out_tables = []
    for i, t in enumerate(tables):
        out_tables.append({
            "input_index": i,
            "format": t.source_format,
            "rows": t.row_count,
            "columns": [_profile_column(t, c) for c in t.columns],
            "truncated_cells": t.truncated_cells,
        })
    return {"tables": out_tables}


def op_aggregate(tables: list[Table], args: dict[str, Any],
                 params: dict[str, Any]) -> dict[str, Any]:
    """Group rows by ``group_by`` columns and compute requested metrics.

    args = {
      "group_by": [col, ...],                    # required, >=1
      "metrics": {col: ["count","sum","mean","min","max","std","distinct"]}
    }
    Unparseable numerics count as nulls; ``count`` counts non-null values,
    ``distinct`` counts distinct non-null values.
    """
    t = _require_single_table("aggregate", tables)
    group_by = args.get("group_by")
    metrics = args.get("metrics")
    if not isinstance(group_by, list) or not group_by or \
            not all(isinstance(c, str) for c in group_by):
        raise InputError("INVALID_ARGS",
                         "aggregate requires args.group_by: non-empty list")
    if not isinstance(metrics, dict) or not metrics:
        raise InputError("INVALID_ARGS",
                         "aggregate requires args.metrics: {col: [aggs]}")
    for col in group_by:
        if col not in t.columns:
            raise InputError("UNKNOWN_COLUMN", f"group_by col {col!r} missing")
    for col, aggs in metrics.items():
        if col not in t.columns:
            raise InputError("UNKNOWN_COLUMN", f"metric col {col!r} missing")
        if not isinstance(aggs, list) or not aggs or \
                not set(aggs) <= AGGREGATIONS:
            raise InputError("INVALID_ARGS",
                             f"unknown aggregations for {col!r}: {aggs}")

    gidx = [t.columns.index(c) for c in group_by]
    # Precompute per-metric-column index once; per-group stats scan only the
    # group's rows (bounded by MAX_GROUPS × input size).
    midx = {c: t.columns.index(c) for c in metrics}
    groups: dict[tuple[str, ...], list[list[str]]] = {}
    for row in t.rows:
        key = tuple(row[i].strip() for i in gidx)
        groups.setdefault(key, []).append(row)
        if len(groups) > MAX_GROUPS:
            raise InputError("LIMIT_EXCEEDED",
                             f"group count exceeds {MAX_GROUPS} cap — "
                             "result would be silently truncated")

    def agg_values(col: str, rows: list[list[str]]) -> dict[str, Any]:
        ci = midx[col]
        vals: list[float] = []
        nulls = 0
        distinct: set[str] = set()
        for r in rows:
            cell = r[ci].strip()
            if cell:
                distinct.add(cell)
            try:
                vals.append(float(cell))
            except ValueError:
                nulls += 1  # empty or unparseable cell
        out: dict[str, Any] = {"nulls": nulls,
                               "distinct": len(distinct)}
        for a in metrics[col]:
            if a == "count":
                out["count"] = len(vals)
            elif a == "sum":
                out["sum"] = math.fsum(vals)
            elif a == "mean":
                out["mean"] = statistics.fmean(vals) if vals else None
            elif a == "min":
                out["min"] = min(vals) if vals else None
            elif a == "max":
                out["max"] = max(vals) if vals else None
            elif a == "std":
                out["std"] = statistics.stdev(vals) if len(vals) > 1 else 0.0
        return out

    result_groups = []
    for key, rows in groups.items():
        entry = {"key": dict(zip(group_by, key)),
                 "row_count": len(rows), "metrics": {}}
        for col in metrics:
            entry["metrics"][col] = agg_values(col, rows)
        result_groups.append(entry)
    result_groups.sort(key=lambda g: json_key(g["key"]))
    return {"group_by": group_by, "groups": result_groups,
            "group_count": len(result_groups)}


def json_key(d: dict[str, str]) -> str:
    return repr(sorted(d.items()))


def _rankdata(xs: list[float]) -> list[float]:
    """Average-rank transform (ties share the mean rank) — spearman input."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    a, b = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    if a.std() == 0 or b.std() == 0:
        return None  # zero variance — correlation undefined, say so
    return float(np.corrcoef(a, b)[0, 1])


def op_correlate(tables: list[Table], args: dict[str, Any],
                 params: dict[str, Any]) -> dict[str, Any]:
    """Correlation between numeric column pairs.

    args = {
      "pairs": [[a, b], ...]            # optional explicit pairs
      "method": "pearson" | "spearman"  # default pearson
      "columns": [col, ...]             # optional: restrict auto-pair set
    }
    If ``pairs`` is absent, all numeric column pairs are computed (capped).
    """
    t = _require_single_table("correlate", tables)
    method = args.get("method", "pearson")
    if method not in ("pearson", "spearman"):
        raise InputError("INVALID_ARGS",
                         f"correlate method must be pearson|spearman, got {method!r}")

    pairs: list[tuple[str, str]] = []
    explicit = args.get("pairs")
    if explicit is not None:
        if not isinstance(explicit, list) or not explicit:
            raise InputError("INVALID_ARGS", "pairs must be a non-empty list")
        for p in explicit:
            if not (isinstance(p, list) and len(p) == 2 and
                    all(isinstance(c, str) for c in p)):
                raise InputError("INVALID_ARGS", f"bad pair spec: {p!r}")
            pairs.append((p[0], p[1]))
    else:
        numeric_cols = [c for c in t.columns
                        if c in t.numeric_columns()]
        restrict = args.get("columns")
        if restrict is not None:
            if not isinstance(restrict, list) or \
                    not all(isinstance(c, str) for c in restrict):
                raise InputError("INVALID_ARGS", "columns must be a list")
            missing = [c for c in restrict if c not in t.columns]
            if missing:
                raise InputError("UNKNOWN_COLUMN", f"missing: {missing}")
            numeric_cols = [c for c in numeric_cols if c in restrict]
        for i, a in enumerate(numeric_cols):
            for b in numeric_cols[i + 1:]:
                pairs.append((a, b))
                if len(pairs) >= MAX_CORR_PAIRS:
                    break
            if len(pairs) >= MAX_CORR_PAIRS:
                break
        if not pairs:
            raise InputError("INVALID_ARGS",
                             "no numeric column pairs available for correlation")

    results = []
    for a, b in pairs:
        xs, ys = [], []
        for x, y in iter_numeric_pairs(t, a, b):
            xs.append(x)
            ys.append(y)
        n = len(xs)
        entry: dict[str, Any] = {"x": a, "y": b, "n": n,
                                 "method": method}
        if n < 2:
            entry["correlation"] = None
            entry["note"] = "insufficient pairwise-complete observations"
        else:
            if method == "spearman":
                r = _pearson(_rankdata(xs), _rankdata(ys))
            else:
                r = _pearson(xs, ys)
            entry["correlation"] = r
            if r is None:
                entry["note"] = "zero variance in one or both columns"
        results.append(entry)
    return {"method": method, "pairs": results}


# ------------------------------------------------------------ registry

from .contracts import ComputeOp  # noqa: E402  (registry needs the enum)

OPS: dict[str, Callable[..., dict[str, Any]]] = {
    ComputeOp.DESCRIBE.value: op_describe,
    ComputeOp.AGGREGATE.value: op_aggregate,
    ComputeOp.CORRELATE.value: op_correlate,
}


def get_op(name: str) -> Callable[..., dict[str, Any]]:
    """Look up an allowlisted op by name. Unknown → InputError rejection."""
    op = OPS.get(name)
    if op is None:
        raise InputError("UNSUPPORTED_OP",
                         f"operation {name!r} is not in the v1 allowlist "
                         f"({sorted(OPS)})")
    return op
