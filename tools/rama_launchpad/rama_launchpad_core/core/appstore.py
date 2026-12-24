"""User overlay for the built-in app registry (~/.rama_launchpad/apps.json).

    {
      "hidden":    ["slm"],
      "overrides": {"rcs": {"name": "Coffee", "cwd": "/abs/path", "env": {"A": "1"}}},
      "add":       [{"key": "my-tool", "name": "My Tool", "kind": "app",
                     "section": "Tools", "cmd": ["python3", "tool.py"],
                     "cwd": "~/code/tool", "desc": "My tool", "glyph": "★",
                     "port": 8900, "depends_on": ["platform"]}]
    }

Strings in cmd/cwd/env/url expand "~" and "${ROOT}". Invalid entries are
skipped and reported, never fatal.
"""
from __future__ import annotations
import json
from pathlib import Path

from rama_launchpad_core.core.deps import start_order
from rama_launchpad_core.core.specs import validate_spec

LOCKED_FIELDS = {"key", "kind"}          # overrides may not change identity


def _expand(value, root: Path):
    if isinstance(value, str):
        if value == "${ROOT}":
            return str(root)
        if value.startswith("${ROOT}/") or value.startswith("${ROOT}\\"):
            suffix = value[len("${ROOT}"):].lstrip("/\\")
            return str(root / Path(suffix))
        value = value.replace("${ROOT}", str(root))
        return str(Path(value).expanduser()) if value.startswith("~") else value
    if isinstance(value, list):
        return [_expand(v, root) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, root) for k, v in value.items()}
    return value


def load_overlay(path: Path | str) -> tuple[dict, list[str]]:
    path = Path(path)
    if not path.exists():
        return {}, []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, [f"{path.name}: unreadable ({exc})"]
    if not isinstance(data, dict):
        return {}, [f"{path.name}: top level must be an object"]
    return data, []


def apply_overlay(apps: list[dict], overlay: dict, root: Path) -> tuple[list[dict], list[str]]:
    """Return (merged specs, warnings). Never mutates ``apps``."""
    warnings: list[str] = []
    merged = [dict(a) for a in apps]
    by_key = {a["key"]: a for a in merged}

    hidden = overlay.get("hidden") or []
    for key, patch in (overlay.get("overrides") or {}).items():
        spec = by_key.get(key)
        if spec is None or not isinstance(patch, dict):
            warnings.append(f"override ignored: unknown app '{key}'")
            continue
        for field, value in patch.items():
            if field in LOCKED_FIELDS:
                warnings.append(f"override '{key}.{field}' ignored (locked)")
                continue
            spec[field] = _expand(value, root)

    for entry in overlay.get("add") or []:
        problems = validate_spec(entry)
        key = entry.get("key", "?") if isinstance(entry, dict) else "?"
        if problems:
            warnings.append(f"added app '{key}' skipped: {'; '.join(problems)}")
            continue
        if entry["key"] in by_key:
            warnings.append(f"added app '{entry['key']}' skipped: duplicate key")
            continue
        spec = {"glyph": "•", "desc": "User-defined entry.", "section": "Tools", **_expand(entry, root)}
        merged.append(spec); by_key[spec["key"]] = spec

    try:
        start_order(merged)
    except ValueError as exc:
        warnings.append(f"dependency problem: {exc}")

    merged = [a for a in merged if a["key"] not in set(map(str, hidden))]
    return merged, warnings
