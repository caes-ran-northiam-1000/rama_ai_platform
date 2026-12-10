"""Generate a concise API index for the names exported by rashell.__all__."""

from __future__ import annotations

import inspect
from pathlib import Path

import rashell


def main() -> None:
    rows = ["# Public API", "", "Generated from `rashell.__all__`.", ""]
    for name in rashell.__all__:
        value = getattr(rashell, name)
        summary = (inspect.getdoc(value) or "").splitlines()
        rows.append(f"## `{name}`")
        rows.append("")
        rows.append(summary[0] if summary else "Public symbol.")
        rows.append("")
    output = Path(__file__).resolve().parents[1] / "docs" / "API.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(rows), encoding="utf-8")
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
