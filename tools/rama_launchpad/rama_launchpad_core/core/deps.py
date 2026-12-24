"""Pure startup-order and platform executable path helpers."""
from __future__ import annotations

import os
from pathlib import Path


def start_order(specs: list[dict]) -> list[str]:
    """Keys in a valid start order (dependencies first). Raises ValueError on
    unknown dependencies or cycles. Apps without depends_on keep their
    original relative order."""
    keys = [s["key"] for s in specs]
    known = set(keys)
    deps = {s["key"]: list(s.get("depends_on") or []) for s in specs}
    for key, ds in deps.items():
        missing = [d for d in ds if d not in known]
        if missing:
            raise ValueError(f"{key} depends on unknown app(s): {', '.join(missing)}")
    order: list[str] = []
    state: dict[str, int] = {}

    def visit(key: str, trail: tuple[str, ...]) -> None:
        if state.get(key) == 2:
            return
        if state.get(key) == 1:
            raise ValueError("dependency cycle: " + " -> ".join(trail + (key,)))
        state[key] = 1
        for dependency in deps[key]:
            visit(dependency, trail + (key,))
        state[key] = 2
        order.append(key)

    for key in keys:
        visit(key, ())
    return order


def venv_executable(venv: str | Path, name: str, *, windows: bool | None = None) -> Path:
    """Resolve an executable inside a Python virtual environment.

    Windows venvs use Scripts and executable suffixes; POSIX environments
    use bin. The preferred non-existent path is returned as a useful
    diagnostic target when the environment has not been created yet.
    """
    if not name or Path(name).name != name or name in {".", ".."}:
        raise ValueError("Executable name must be a single path segment.")
    root = Path(venv)
    is_windows = os.name == "nt" if windows is None else windows
    if not is_windows:
        return root / "bin" / name
    script_dir = root / "Scripts"
    candidates = [
        script_dir / (name if name.lower().endswith((".exe", ".cmd", ".bat")) else name + ".exe"),
        script_dir / (name + ".cmd"),
        script_dir / (name + ".bat"),
        script_dir / name,
    ]
    return next((candidate for candidate in candidates if candidate.is_file()), candidates[0])
