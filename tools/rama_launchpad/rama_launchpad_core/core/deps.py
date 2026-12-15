"""Startup ordering from ``depends_on`` declarations (pure, no I/O)."""
from __future__ import annotations


def start_order(specs: list[dict]) -> list[str]:
    """Keys in a valid start order (dependencies first). Raises ValueError on
    unknown dependencies or cycles. Apps without ``depends_on`` keep their
    original relative order."""
    keys = [s["key"] for s in specs]
    known = set(keys)
    deps = {s["key"]: list(s.get("depends_on") or []) for s in specs}
    for key, ds in deps.items():
        missing = [d for d in ds if d not in known]
        if missing:
            raise ValueError(f"{key} depends on unknown app(s): {', '.join(missing)}")
    order: list[str] = []
    state: dict[str, int] = {}          # 1 = visiting, 2 = done

    def visit(key: str, trail: tuple[str, ...]) -> None:
        if state.get(key) == 2:
            return
        if state.get(key) == 1:
            raise ValueError("dependency cycle: " + " -> ".join(trail + (key,)))
        state[key] = 1
        for d in deps[key]:
            visit(d, trail + (key,))
        state[key] = 2
        order.append(key)

    for key in keys:
        visit(key, ())
    return order
