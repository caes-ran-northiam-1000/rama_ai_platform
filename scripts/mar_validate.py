#!/usr/bin/env python3
"""MAR validator — read-only governance checker (v1.2, source-verified).

Validates docs/v5/registry/MAR.yaml: unique string IDs, required fields,
controlled vocabularies, symlink-safe repo-confined paths, typed
dependency/supersession/lifecycle fields, hard-dep cycles, supersession
chain cycles, review-record rules, status↔lifecycle coherence.
NEVER mutates state, never approves anything.

Usage: /opt/anaconda3/bin/python3 scripts/mar_validate.py [--repo ROOT]
Exit 0 = clean; 1 = violations; 2 = unreadable/malformed registry.
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    print("PyYAML required", file=sys.stderr)
    raise SystemExit(2)

REPO = Path(__file__).resolve().parent.parent
MAR_REL = Path("docs/v5/registry/MAR.yaml")

CLASSES = {"master_plan", "architecture", "adr", "phase_spec", "contract",
           "work_package", "implementation_report", "test_plan", "evidence",
           "finding", "decision", "security", "ux", "ops", "release"}
STATUSES = {"draft", "proposed", "reviewed", "approved", "active",
            "superseded", "archived", "rejected",
            "accepted", "integrated", "released"}
AUTHORITIES = {"normative", "supporting", "informative", "historical"}
REQUIRED = ["id", "title", "class", "status", "authority", "phase", "owner"]
ID_PREFIXES = ("ART-", "ADR-", "REQ-", "CTR-", "PH-", "WP-", "EVD-", "FND-",
               "DEC-", "JNY-", "RISK-", "REL-", "INT-")
DEP_PREFIXES = ("hard:", "soft:", "info:")
# statuses that require an exact lifecycle stage token to be present
ACCEPTANCE_STATUSES = ("accepted", "integrated", "released")


def _resolve_repo(repo: Path, p: str) -> Path | None:
    """Return candidate path if it stays inside repo after resolving
    symlinks; None if absolute, '..', or symlink-escape."""
    pp = Path(p)
    if pp.is_absolute() or ".." in pp.parts:
        return None
    root = repo.resolve()
    cur = repo
    for part in pp.parts:
        cur = cur / part
        if cur.is_symlink():
            tgt = cur.resolve()
            if tgt != root and root not in tgt.parents:
                return None
    cand = repo / pp
    # final resolved target must remain under root (covers file symlinks)
    try:
        if cand.exists():
            resolved = cand.resolve()
            if resolved != root and root not in resolved.parents:
                return None
    except OSError:
        return None
    return cand


def _dep_key(dep: str) -> str:
    return dep.split(":", 1)[1] if ":" in dep else dep


def _check_deps(aid: str, field: str, value, ids: set[str],
                errs: list[str]) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        errs.append(f"{aid}: {field} must be a list")
        return
    for entry in value:
        if not isinstance(entry, str):
            errs.append(f"{aid}: {field} entry must be string: {entry!r}")
            continue
        if ":" in entry and not entry.startswith(DEP_PREFIXES):
            errs.append(f"{aid}: malformed {field} prefix '{entry}'")
        key = _dep_key(entry)
        if key not in ids:
            errs.append(f"{aid}: dangling {field} '{entry}'")


def validate(repo: Path = REPO) -> list[str]:
    errs: list[str] = []
    mar_path = repo / MAR_REL
    try:
        raw = yaml.safe_load(mar_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return [f"MAR.yaml malformed YAML: {exc}"]
    except OSError as exc:
        return [f"MAR.yaml unreadable: {exc}"]
    if not isinstance(raw, dict) or not isinstance(raw.get("artifacts"), list):
        return ["MAR.yaml missing 'artifacts' list"]
    arts = raw["artifacts"]

    seen: dict[str, dict] = {}
    for i, a in enumerate(arts):
        if not isinstance(a, dict):
            errs.append(f"artifact[{i}]: not a mapping")
            continue
        aid = a.get("id")
        label = aid if isinstance(aid, str) and aid else f"artifact[{i}]"
        if aid is not None and not isinstance(aid, str):
            errs.append(f"{label}: id must be a string, got {type(aid).__name__}")
            continue
        if not aid:
            errs.append(f"{label}: missing 'id'")
            continue
        if aid in seen:
            errs.append(f"{aid}: duplicate ID")
        seen[aid] = a
        for f in REQUIRED:
            if f not in a or a[f] in (None, ""):
                errs.append(f"{aid}: missing required field '{f}'")
        for fname, vocab in (("class", CLASSES), ("status", STATUSES),
                             ("authority", AUTHORITIES)):
            v = a.get(fname)
            if not isinstance(v, str):
                errs.append(f"{aid}: {fname} must be a string, got {type(v).__name__}")
            elif v not in vocab:
                errs.append(f"{aid}: invalid {fname} {v!r}")
        if not str(aid).startswith(ID_PREFIXES):
            errs.append(f"{aid}: id lacks known prefix")

        p = a.get("path")
        if p is not None:
            if not isinstance(p, str):
                errs.append(f"{aid}: path must be a string")
            else:
                cand = _resolve_repo(repo, p)
                if cand is None:
                    errs.append(f"{aid}: path escapes repository: {p!r}")
                elif not cand.exists():
                    errs.append(f"{aid}: path does not exist: {p}")
        for tf in ("path_external", "branch", "review"):
            if a.get(tf) is not None and not isinstance(a.get(tf), str):
                errs.append(f"{aid}: {tf} must be a string")
        if p is None and not a.get("path_external") and not a.get("branch"):
            errs.append(f"{aid}: no path/path_external/branch — unverifiable")

        lifecycle = a.get("lifecycle")
        if lifecycle is not None and not isinstance(lifecycle, str):
            errs.append(f"{aid}: lifecycle must be a string")
        status = a.get("status")
        if status in ACCEPTANCE_STATUSES:
            lc = lifecycle if isinstance(lifecycle, str) else ""
            stages = [t.strip().split(" ")[0].split("(")[0]
                      for t in lc.split("→")]
            if status not in stages:
                errs.append(f"{aid}: status '{status}' requires lifecycle "
                            f"stage '{status}'")

        if (a.get("authority") == "normative"
                and status in ("approved", "accepted", "active")
                and not a.get("review")):
            errs.append(f"{aid}: normative '{status}' lacks review record")

        sup = a.get("superseded_by")
        if sup is not None:
            if not isinstance(sup, str):
                errs.append(f"{aid}: superseded_by must be a string")
            elif sup not in seen and sup not in {
                    x.get("id") for x in arts
                    if isinstance(x, dict) and isinstance(x.get("id"), str)}:
                errs.append(f"{aid}: superseded_by '{sup}' not found")
        if status == "superseded" and not sup:
            errs.append(f"{aid}: status 'superseded' without superseded_by")

    ids = set(seen)

    # relationships (typed, validated against known IDs)
    for aid, a in seen.items():
        _check_deps(aid, "depends_on", a.get("depends_on"), ids, errs)
        _check_deps(aid, "related", a.get("related"), ids, errs)

    # supersession chain cycles — follow superseded_by links fully
    for aid in seen:
        chain, cur, steps = set(), aid, 0
        while cur and steps <= len(seen):
            if cur in chain:
                errs.append(f"supersession cycle involving '{aid}'")
                break
            chain.add(cur)
            nxt = seen.get(cur, {}).get("superseded_by")
            # only follow valid string ids — malformed values were already
            # reported in pass 1; never let them reach set membership
            cur = nxt if isinstance(nxt, str) else None
            steps += 1

    # hard dependency cycles (bare deps and 'hard:'-prefixed are hard)
    def hard_deps(a: dict) -> list[str]:
        out = []
        for d in a.get("depends_on") or []:
            if not isinstance(d, str):
                continue
            if d.startswith("hard:") or ":" not in d:
                key = _dep_key(d)
                if key in ids:
                    out.append(key)
        return out

    graph = {aid: hard_deps(a) for aid, a in seen.items()}
    color: dict[str, int] = {}

    def dfs(n: str, stack: list[str]) -> None:
        color[n] = 1
        for d in graph.get(n, []):
            if color.get(d) == 1:
                errs.append(f"hard dependency cycle: {' -> '.join(stack + [d])}")
            elif color.get(d, 0) == 0:
                dfs(d, stack + [d])
        color[n] = 2

    for n in graph:
        if color.get(n, 0) == 0:
            dfs(n, [n])

    return errs


def main() -> int:
    repo = Path(sys.argv[sys.argv.index("--repo") + 1]) if "--repo" in sys.argv else REPO
    try:
        errs = validate(repo)
    except Exception as exc:
        print(f"MAR validation ERROR: {exc}")
        return 2
    if errs:
        print(f"MAR validation FAILED ({len(errs)} issue(s)):")
        for e in errs:
            print(f"  - {e}")
        return 1
    print("MAR validation OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
