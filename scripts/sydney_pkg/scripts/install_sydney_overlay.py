#!/usr/bin/env python3
"""Install the Sydney overlay into an existing Rama repository.

The installer only creates files beneath:

    rama-platform/backend/rama_server/sydney/

It does not overwrite existing Rama source files.
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SOURCE_BACKEND = PACKAGE_ROOT / "sydney_overlay" / "backend"
SOURCE_CORE = PACKAGE_ROOT / "core_rag"
SOURCE_PLATFORM = PACKAGE_ROOT / "platform_hardening"
TARGET = Path("rama-platform/backend/rama_server/sydney")


def copy_tree(source: Path, target: Path, dry_run: bool) -> list[str]:
    copied = []
    for path in source.rglob("*"):
        if path.is_dir() or path.name.startswith("__pycache__"):
            continue
        relative = path.relative_to(source)
        destination = target / relative
        copied.append(destination.as_posix())
        if dry_run:
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    return copied


def main() -> int:
    parser = argparse.ArgumentParser(description="Install the Sydney overlay")
    parser.add_argument("--apply", action="store_true", help="copy files")
    parser.add_argument("--dry-run", action="store_true", help="show planned files")
    args = parser.parse_args()

    if not args.apply and not args.dry_run:
        parser.error("choose --apply or --dry-run")

    planned = []
    planned += copy_tree(SOURCE_BACKEND, TARGET / "routers", args.dry_run)
    planned += copy_tree(SOURCE_CORE, TARGET / "core_rag", args.dry_run)
    planned += copy_tree(SOURCE_PLATFORM, TARGET / "platform_hardening", args.dry_run)

    for item in sorted(set(planned)):
        print(("would copy: " if args.dry_run else "copied: ") + item)

    if args.apply:
        print(f"Sydney overlay installed under {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
