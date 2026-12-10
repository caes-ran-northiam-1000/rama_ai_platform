"""Verify that the source distribution contains package assets, not local cruft."""

from __future__ import annotations

import sys
import tarfile
from pathlib import Path


def main() -> int:
    archives = sorted(Path("dist").glob("rashell-*.tar.gz"), key=lambda path: path.stat().st_mtime)
    if not archives:
        print("No rashell source distribution found in dist/", file=sys.stderr)
        return 1

    with tarfile.open(archives[-1], "r:gz") as archive:
        members = [member.name for member in archive.getmembers() if member.isfile()]

    required_suffixes = (
        "/src/rashell/py.typed",
        "/src/rashell/style/shell.qss",
        "/tests/test_smoke.py",
        "/LICENSE",
    )
    missing = [suffix for suffix in required_suffixes if not any(path.endswith(suffix) for path in members)]
    forbidden = [
        path for path in members
        if (
            ".DS_Store" in path
            or "__pycache__" in path
            or path.endswith(".pyc")
            or (
                ".egg-info/" in path
                and not path.endswith(".egg-info/SOURCES.txt")
            )
        )
    ]
    if missing or forbidden:
        if missing:
            print(f"Missing from source distribution: {', '.join(missing)}", file=sys.stderr)
        if forbidden:
            print(f"Generated files included: {', '.join(forbidden)}", file=sys.stderr)
        return 1

    print(f"Manifest check passed: {archives[-1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
