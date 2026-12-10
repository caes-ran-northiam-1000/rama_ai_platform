"""Backup manifest and restore verification for Sydney-managed data.

This module creates a manifest of files and verifies that a backup contains the
same relative paths and SHA-256 hashes. It does not encrypt backups and should
not be treated as a complete disaster-recovery solution.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from collections.abc import Iterable


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_manifest(paths: Iterable[str | Path], output: str | Path) -> dict:
    entries = []
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            raise FileNotFoundError(str(path))
        if path.is_file():
            entries.append(
                {
                    "path": path.as_posix(),
                    "size": path.stat().st_size,
                    "sha256": sha256_file(path),
                }
            )
            continue
        for child in sorted(path.rglob("*")):
            if child.is_file():
                entries.append(
                    {
                        "path": child.as_posix(),
                        "size": child.stat().st_size,
                        "sha256": sha256_file(child),
                    }
                )
    manifest = {
        "schema": "sydney.backup_manifest.v1",
        "created_at": __import__("time").time(),
        "files": entries,
    }
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest


def verify_backup(manifest_path: str | Path, root: str | Path = ".") -> dict:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if manifest.get("schema") != "sydney.backup_manifest.v1":
        raise ValueError("unsupported backup manifest schema")
    missing, changed, verified = [], [], 0
    for entry in manifest.get("files", []):
        path = Path(root) / entry["path"]
        if not path.exists():
            missing.append(entry["path"])
            continue
        if path.stat().st_size != entry["size"] or sha256_file(path) != entry["sha256"]:
            changed.append(entry["path"])
            continue
        verified += 1
    return {
        "verified": verified,
        "missing": missing,
        "changed": changed,
        "ok": not missing and not changed,
    }
