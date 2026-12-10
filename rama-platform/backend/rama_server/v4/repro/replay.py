"""Replay analysis for reproducibility records.

Implements the three modes distinguished by
``docs/v4/packages/master_v4/07_INTELLIGENCE_AND_AGENTS/REPRODUCIBILITY.md``:

1. ``exact_replay`` — same captured inputs and a compatible runtime; compare
   output hashes and report drift section-by-section.
2. ``repeat_updated`` — re-run after sources/settings changed; diff
   sources and outputs.
3. ``independent_validation`` — checklist for validating with different
   methods or models.

Nothing here promises determinism: provider/model nondeterminism,
floating-point variance, hardware and library drift can all legitimately
change outputs between runs (see ``DETERMINISM_NOTE``).
"""
from __future__ import annotations

from typing import Any

from ._common import CONTEXT_SECTIONS, DETERMINISM_NOTE, hash_obj

REPLAY_EXACT = "exact_replay"
REPLAY_REPEAT_UPDATED = "repeat_updated"
REPLAY_INDEPENDENT = "independent_validation"

# Sections compared by ``compare_records``. ``timings`` is reported but
# never affects ``same_inputs`` (wall-clock values are inherently unstable).
COMPARE_SECTIONS = tuple(s for s in CONTEXT_SECTIONS if s != "timings")


def _section_value(record: dict[str, Any], section: str) -> Any:
    return record.get(section)


def _section_diff(a: dict[str, Any], b: dict[str, Any], section: str) -> dict[str, Any]:
    va = _section_value(a, section)
    vb = _section_value(b, section)
    ha = hash_obj(va) if va not in (None, {}, [], "") else None
    hb = hash_obj(vb) if vb not in (None, {}, [], "") else None
    changed = ha != hb
    detail: dict[str, Any] = {"changed": changed}
    if changed:
        detail["a_hash"] = ha
        detail["b_hash"] = hb
        # Lightweight structural hints for the most common drift causes.
        if section == "sources":
            detail["source_diff"] = _source_set_diff(va or [], vb or [])
        elif section == "outputs":
            detail["output_diff"] = _output_set_diff(va or [], vb or [])
        elif section == "model":
            detail["model_fields"] = _dict_field_diff(va or {}, vb or {})
        elif section == "retrieval":
            detail["retrieval_fields"] = _dict_field_diff(va or {}, vb or {})
        elif section == "plan":
            detail["plan_fields"] = _dict_field_diff(va or {}, vb or {})
    return detail


def _dict_field_diff(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    keys = sorted(set(a) | set(b))
    changed = {}
    for k in keys:
        va, vb = a.get(k), b.get(k)
        if hash_obj(va) != hash_obj(vb):
            changed[k] = {"a": va, "b": vb}
    return changed


def _source_key(s: Any) -> str:
    if isinstance(s, dict):
        for k in ("record_id", "source_id", "document_id", "id", "cite_id"):
            if s.get(k):
                return f"{k}:{s[k]}"
        return "sha256:" + str(s.get("text_sha256") or hash_obj(s))
    return "value:" + str(s)


def _source_set_diff(a: list[Any], b: list[Any]) -> dict[str, Any]:
    """added/removed/changed sources between two runs (by stable key)."""
    amap = {_source_key(s): s for s in a}
    bmap = {_source_key(s): s for s in b}
    added = [bmap[k] for k in bmap if k not in amap]
    removed = [amap[k] for k in amap if k not in bmap]
    changed = []
    for k in amap.keys() & bmap.keys():
        if hash_obj(amap[k]) != hash_obj(bmap[k]):
            changed.append({"key": k, "a": amap[k], "b": bmap[k]})
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": len(amap.keys() & bmap.keys()) - len(changed),
    }


def _output_set_diff(a: list[Any], b: list[Any]) -> dict[str, Any]:
    def _okey(o: Any) -> str:
        if isinstance(o, dict):
            return str(o.get("name") or o.get("sha256") or hash_obj(o))
        return "value"

    amap = {_okey(o): o for o in a}
    bmap = {_okey(o): o for o in b}
    added = [bmap[k] for k in bmap if k not in amap]
    removed = [amap[k] for k in amap if k not in bmap]
    changed = [
        {"name": k}
        for k in amap.keys() & bmap.keys()
        if hash_obj(amap[k]) != hash_obj(bmap[k])
    ]
    return {"added": added, "removed": removed, "changed": changed}


def compare_records(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Generic section-by-section comparison of two record dicts.

    Returns a structured diff; callers layer the replay-mode interpretation
    on top via :func:`exact_replay_report` / :func:`repeat_updated_report`.
    """
    sections = {
        s: _section_diff(a, b, s)
        for s in COMPARE_SECTIONS
    }
    inputs_same = (a.get("inputs_hash") or "") == (b.get("inputs_hash") or "")
    out_a = a.get("output_hash") or ""
    out_b = b.get("output_hash") or ""
    outputs = {
        "a_hash": out_a or None,
        "b_hash": out_b or None,
        "identical": bool(out_a) and out_a == out_b,
        "a_count": len(a.get("outputs") or []),
        "b_count": len(b.get("outputs") or []),
    }
    changed_sections = [s for s, d in sections.items() if d["changed"]]
    return {
        "record_a": a.get("record_id"),
        "record_b": b.get("record_id"),
        "kind_a": a.get("kind"),
        "kind_b": b.get("kind"),
        "same_inputs": inputs_same,
        "inputs_hash_a": a.get("inputs_hash"),
        "inputs_hash_b": b.get("inputs_hash"),
        "same_output_hash": outputs["identical"],
        "outputs": outputs,
        "changed_sections": changed_sections,
        "sections": sections,
        "determinism_note": DETERMINISM_NOTE,
    }


def diff_records(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Alias of :func:`compare_records` for API symmetry."""
    return compare_records(a, b)


# ---------------------------------------------------------------------------
# Mode 1 — exact replay
# ---------------------------------------------------------------------------

def exact_replay_report(
    original: dict[str, Any],
    rerun: dict[str, Any],
) -> dict[str, Any]:
    """Analyze a run intended as an *exact replay* of ``original``.

    Same captured inputs + compatible runtime is the precondition; this
    function verifies ``inputs_hash`` equality, then compares output hashes
    and reports which sections drifted. A hash mismatch is *drift*, not
    proof of a bug — see ``determinism_note``.
    """
    diff = compare_records(original, rerun)
    same_inputs = diff["same_inputs"]
    verdict = "incomparable"
    if same_inputs:
        verdict = (
            "outputs_identical"
            if diff["same_output_hash"]
            else "outputs_drifted"
        )
    else:
        verdict = "inputs_differ_not_exact_replay"
    return {
        "mode": REPLAY_EXACT,
        "verdict": verdict,
        "precondition_met": same_inputs,
        "comparison": diff,
        "output_identical": diff["same_output_hash"],
        "drifted_sections": diff["changed_sections"],
        "interpretation": (
            "Inputs are identical; output drift (if any) reflects runtime "
            "nondeterminism or environment change, not a different task."
            if same_inputs and not diff["same_output_hash"]
            else "Inputs differ — this run is not an exact replay; use "
                 "repeat_updated or independent_validation instead."
            if not same_inputs
            else "Exact replay reproduced identical outputs."
        ),
        "determinism_note": DETERMINISM_NOTE,
    }


# ---------------------------------------------------------------------------
# Mode 2 — repeat with updated sources
# ---------------------------------------------------------------------------

def repeat_updated_report(
    original: dict[str, Any],
    new_run: dict[str, Any],
) -> dict[str, Any]:
    """Analyze a *repeat* run made after sources/settings were updated.

    Unlike exact replay, changed inputs are expected; the report focuses on
    which sources and outputs changed.
    """
    diff = compare_records(original, new_run)
    src_diff = diff["sections"].get("sources", {}).get("source_diff") or {}
    return {
        "mode": REPLAY_REPEAT_UPDATED,
        "verdict": "repeat_with_updated_inputs",
        "comparison": diff,
        "inputs_changed": not diff["same_inputs"],
        "changed_sections": diff["changed_sections"],
        "sources": {
            "added": src_diff.get("added", []),
            "removed": src_diff.get("removed", []),
            "changed": [
                {"key": c.get("key")} for c in src_diff.get("changed", [])
            ],
            "unchanged": src_diff.get("unchanged", 0),
        },
        "output_identical": diff["same_output_hash"],
        "interpretation": (
            "Re-run under updated inputs. Compare source/output deltas to "
            "judge whether the new evidence changed the result; do not "
            "treat output differences as regressions without review."
        ),
        "determinism_note": DETERMINISM_NOTE,
    }


# ---------------------------------------------------------------------------
# Mode 3 — independent validation
# ---------------------------------------------------------------------------

def independent_validation_checklist(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Checklist for validating a run with different methods or models.

    Each item is ``{"item", "status", "detail"}`` with status ``pending``
    until a reviewer marks it; the function only seeds the checklist.
    """
    model = record.get("model") or {}
    retrieval = record.get("retrieval") or {}
    agent = record.get("agent") or {}
    has_sources = bool(record.get("sources"))
    has_outputs = bool(record.get("outputs"))

    items = [
        {
            "item": "re-run with a different model or provider",
            "status": "pending",
            "detail": (
                f"original model/backend: "
                f"{model.get('model') or model.get('backend') or 'unknown'}"
            ),
        },
        {
            "item": "re-run with a different retrieval method or settings",
            "status": "pending",
            "detail": (
                f"original retrieval backend: "
                f"{retrieval.get('backend') or retrieval.get('kind') or 'unknown'}"
            ),
        },
        {
            "item": "use updated or independent source set",
            "status": "pending",
            "detail": (
                f"{len(record.get('sources') or [])} sources captured; "
                "independent validation may use a different corpus"
            ),
        },
        {
            "item": "preserve both runs' outputs and hashes",
            "status": "done" if has_outputs else "pending",
            "detail": (
                f"output_hash={record.get('output_hash') or 'none'}"
            ),
        },
        {
            "item": "human/reviewer comparison of conclusions",
            "status": "pending",
            "detail": "compare answers qualitatively; hash equality is not required",
        },
        {
            "item": "record validation outcome as an intervention",
            "status": "pending",
            "detail": "use ReproService.add_intervention on both records",
        },
    ]
    if agent:
        items.append({
            "item": "re-run agent with a different manifest version",
            "status": "pending",
            "detail": (
                f"original agent: {agent.get('agent_id')}@{agent.get('version')}"
            ),
        })
    if not has_sources:
        items.append({
            "item": "note: original run used no retrieved sources",
            "status": "info",
            "detail": "source-level comparison is not applicable",
        })
    return items


__all__ = [
    "REPLAY_EXACT",
    "REPLAY_REPEAT_UPDATED",
    "REPLAY_INDEPENDENT",
    "COMPARE_SECTIONS",
    "compare_records",
    "diff_records",
    "exact_replay_report",
    "repeat_updated_report",
    "independent_validation_checklist",
]
