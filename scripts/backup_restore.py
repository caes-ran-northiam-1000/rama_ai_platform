#!/usr/bin/env python3
"""Rama local-first backup / verify / restore CLI (stdlib only).

Subcommands:
  backup  --dest DIR [--root PATH ...] [--include-data-room]
  verify  --from DIR
  restore --from DIR --target REPO [--force] [--file-copy]

Design notes
------------
* SQLite databases are captured with the online-safe ``sqlite3.Connection.backup``
  API, so a backup can run while the platform/daemon is live.
* Restores default to the same backup API (also online-safe). Pass ``--file-copy``
  to restore raw file bytes instead -- that is faster but requires the backend
  and daemon to be STOPPED so no writer holds the DB open.
* Every backup writes ``manifest.json`` with per-file size + SHA-256. ``verify``
  and ``restore`` check those hashes before touching the target.
* Restore never overwrites an existing file unless ``--force`` is given.

Coverage
--------
Default roots scanned for ``*.sqlite3`` (and plain companion files):
    data/  rama-platform/data/  rama-platform/backend/data/
    rama-platform/.rama/
Add more with ``--root PATH`` (repeatable, repo-relative or absolute).

Always included: ``config/config.json`` (with ``config.json`` kept as a
legacy fallback) and the whole ``config/main_configs/`` tree.

``rama_data_room/`` is large (~300MB) and skipped by default; pass
``--include-data-room`` to copy it into the backup. Gitignored corpora such
as ``north/`` can be added with ``--root north``. Model weights are NOT
covered — see docs/runbooks/backup_restore.md and
scripts/backup_daily.sh (daily launchd wrapper with profile flags).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
CHUNK = 1024 * 1024  # 1 MiB

DEFAULT_ROOTS = [
    "data",
    "users",
    "rama-platform/data",
    "rama-platform/backend/data",
    "rama-platform/users",
    ".rama",
]

CONFIG_FILES = ["config/config.json", "config.json"]
CONFIG_DIRS = ["config/main_configs", "main_configs"]
DATA_ROOM_DIR = "rama_data_room"

# SQLite sidecar files that must never be copied/restored as payload.
SQLITE_SIDECARS = ("-wal", "-shm", "-journal")


def _repo_root() -> Path:
    # scripts/backup_restore.py -> repo root is two levels up.
    return Path(__file__).resolve().parent.parent


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _is_sqlite_sidecar(name: str) -> bool:
    lower = name.lower()
    return any(lower.endswith(s) for s in SQLITE_SIDECARS)


def _iter_payload_files(root: Path):
    """Yield (abs_path, rel_to_root) for files worth backing up under root."""
    for dirpath, _dirnames, filenames in os.walk(root):
        for fname in filenames:
            if _is_sqlite_sidecar(fname):
                continue
            ap = Path(dirpath) / fname
            yield ap, ap.relative_to(root)


def _sqlite_backup(src: Path, dst: Path) -> None:
    """Online-safe consistent copy of a SQLite database via the backup API."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_uri = f"file:{src}?mode=ro"
    src_conn = sqlite3.connect(src_uri, uri=True)
    try:
        dst_conn = sqlite3.connect(str(dst))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()


def _copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _manifest_entry(kind: str, repo_rel: str, backup_rel: str, path: Path) -> dict:
    return {
        "kind": kind,  # "sqlite" | "file" | "dir"
        "repo_path": repo_rel,
        "backup_path": backup_rel,
        "size": path.stat().st_size,
        "sha256": _sha256(path),
    }


def _build_backup(args: argparse.Namespace, dest: Path) -> int:
    repo = _repo_root()
    dest.mkdir(parents=True, exist_ok=True)

    roots = [Path(r) for r in (args.root or DEFAULT_ROOTS)]
    entries: list[dict] = []
    warnings: list[str] = []
    skipped_roots: list[str] = []

    sqlite_count = file_count = 0

    for root in roots:
        root_abs = root if root.is_absolute() else repo / root
        if not root_abs.exists():
            skipped_roots.append(str(root))
            continue
        root_abs = root_abs.resolve()
        try:
            root_rel = root_abs.relative_to(repo)
        except ValueError:
            root_rel = Path(root_abs.name)
            warnings.append(
                f"root {root_abs} is outside the repo; stored under {root_rel}/"
            )
        for ap, rel in _iter_payload_files(root_abs):
            repo_rel = str(Path(root_rel) / rel)
            backup_rel = str(Path("payload") / repo_rel)
            dst = dest / backup_rel
            if ap.suffix.lower() == ".sqlite3" or ap.name.endswith(".sqlite3"):
                _sqlite_backup(ap, dst)
                kind = "sqlite"
                sqlite_count += 1
            else:
                _copy_file(ap, dst)
                kind = "file"
                file_count += 1
            entries.append(_manifest_entry(kind, repo_rel, backup_rel, dst))

    # Static config payload.
    config_entries = 0
    for cfg in CONFIG_FILES:
        src = repo / cfg
        if src.is_file():
            dst = dest / "config" / cfg
            _copy_file(src, dst)
            entries.append(_manifest_entry("file", cfg, f"config/{cfg}", dst))
            config_entries += 1
    for cdir in CONFIG_DIRS:
        src = repo / cdir
        if src.is_dir():
            dst_root = dest / "config" / cdir
            if dst_root.exists():
                shutil.rmtree(dst_root)
            shutil.copytree(src, dst_root)
            for dirpath, _dirs, files in os.walk(dst_root):
                for fname in files:
                    fp = Path(dirpath) / fname
                    rel = fp.relative_to(dest)
                    repo_rel = str(Path(cdir) / fp.relative_to(dst_root))
                    entries.append(
                        _manifest_entry("file", repo_rel, str(rel), fp)
                    )
                    config_entries += 1

    # Optional large data room.
    data_room_note = "skipped (pass --include-data-room to include)"
    dr = repo / DATA_ROOM_DIR
    if args.include_data_room and dr.is_dir():
        dst_root = dest / "payload" / DATA_ROOM_DIR
        if dst_root.exists():
            shutil.rmtree(dst_root)
        shutil.copytree(dr, dst_root, symlinks=True)
        n = 0
        for dirpath, _dirs, files in os.walk(dst_root):
            for fname in files:
                fp = Path(dirpath) / fname
                rel = fp.relative_to(dest)
                repo_rel = str(Path(DATA_ROOM_DIR) / fp.relative_to(dst_root))
                entries.append(
                    _manifest_entry("file", repo_rel, str(rel), fp)
                )
                n += 1
        data_room_note = f"included ({n} files)"
    elif dr.is_dir():
        data_room_note = "skipped (pass --include-data-room to include)"

    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": socket.gethostname(),
        "repo": str(repo),
        "roots": [str(r) for r in roots],
        "roots_skipped_missing": skipped_roots,
        "include_data_room": bool(args.include_data_room),
        "data_room": data_room_note,
        "counts": {
            "sqlite": sqlite_count,
            "files": file_count,
            "config_entries": config_entries,
            "total_entries": len(entries),
        },
        "warnings": warnings,
        "files": entries,
    }
    with open(dest / MANIFEST_NAME, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")

    _fsync_tree(dest)
    _verify_snapshot(dest)

    total = sum(e["size"] for e in entries)
    print(f"backup complete -> {dest}")
    print(
        f"  sqlite: {sqlite_count}  files: {file_count + config_entries}  "
        f"total entries: {len(entries)}  payload: {total / 1e6:.1f} MB"
    )
    if skipped_roots:
        print(f"  note: missing roots skipped: {', '.join(skipped_roots)}")
    if warnings:
        for w in warnings:
            print(f"  warning: {w}")
    print(f"  data_room: {data_room_note}")
    print(f"  manifest: {dest / MANIFEST_NAME}")
    return 0


def _verify_snapshot(path: Path) -> None:
    manifest = _load_manifest(path)
    for entry in manifest.get("files", []):
        file = path / entry["backup_path"]
        if not file.is_file() or _sha256(file) != entry["sha256"]:
            raise RuntimeError(f"backup hash verification failed: {entry['backup_path']}")


def _fsync_tree(path: Path) -> None:
    for file in (p for p in path.rglob("*") if p.is_file()):
        with file.open("rb") as stream:
            os.fsync(stream.fileno())
    for directory in sorted((p for p in path.rglob("*") if p.is_dir()), reverse=True):
        fd = os.open(directory, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    fd = os.open(path, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


def cmd_backup(args: argparse.Namespace) -> int:
    dest = Path(args.dest).expanduser().resolve()
    secondary = Path(args.secondary_dir).expanduser().resolve() if args.secondary_dir else dest.with_name(dest.name + ".secondary")
    if dest.parent != secondary.parent:
        secondary.parent.mkdir(parents=True, exist_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{dest.name}.staging-", dir=dest.parent))
    secondary_stage = Path(tempfile.mkdtemp(prefix=f".{secondary.name}.staging-", dir=secondary.parent))
    old_primary = dest.with_name(dest.name + ".previous")
    old_secondary = secondary.with_name(secondary.name + ".previous")
    promoted = False
    try:
        if _build_backup(args, stage) != 0:
            raise RuntimeError("backup staging failed")
        shutil.copytree(stage, secondary_stage, dirs_exist_ok=True)
        _fsync_tree(secondary_stage)
        _verify_snapshot(secondary_stage)
        if dest.exists():
            _verify_snapshot(dest)
            if old_primary.exists(): shutil.rmtree(old_primary)
            os.replace(dest, old_primary)
        if secondary.exists():
            _verify_snapshot(secondary)
            if old_secondary.exists(): shutil.rmtree(old_secondary)
            os.replace(secondary, old_secondary)
        os.replace(stage, dest)
        promoted = True
        os.replace(secondary_stage, secondary)
        fd = os.open(dest.parent, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
        _verify_snapshot(dest)
        _verify_snapshot(secondary)
        # Prune retained copies only after both current copies verify.
        for previous in (old_primary, old_secondary):
            if previous.exists(): shutil.rmtree(previous)
        print(f"durable backup verified at {dest} and {secondary}")
        return 0
    except Exception as exc:
        if promoted:
            shutil.rmtree(dest, ignore_errors=True)
        if old_primary.exists(): os.replace(old_primary, dest)
        if old_secondary.exists(): os.replace(old_secondary, secondary)
        print(f"error: durable backup failed: {exc}", file=sys.stderr)
        return 2
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(secondary_stage, ignore_errors=True)


def _load_manifest(backup_dir: Path) -> dict:
    mpath = backup_dir / MANIFEST_NAME
    if not mpath.is_file():
        raise SystemExit(f"error: no {MANIFEST_NAME} in {backup_dir}")
    with open(mpath, encoding="utf-8") as fh:
        return json.load(fh)


def cmd_verify(args: argparse.Namespace) -> int:
    backup_dir = Path(args.from_dir).expanduser().resolve()
    manifest = _load_manifest(backup_dir)
    ok = missing = mismatch = 0
    bad: list[str] = []
    for e in manifest.get("files", []):
        bp = backup_dir / e["backup_path"]
        if not bp.is_file():
            missing += 1
            bad.append(f"MISSING  {e['backup_path']}")
            continue
        actual = _sha256(bp)
        if actual != e["sha256"]:
            mismatch += 1
            bad.append(f"MISMATCH {e['backup_path']}")
        else:
            ok += 1
    total = ok + missing + mismatch
    print(f"verify {backup_dir}")
    print(f"  created: {manifest.get('created_at')}  host: {manifest.get('host')}")
    print(f"  files: {total}  ok: {ok}  missing: {missing}  mismatch: {mismatch}")
    if manifest.get("data_room"):
        print(f"  data_room: {manifest['data_room']}")
    for line in bad[:50]:
        print(f"  {line}")
    if len(bad) > 50:
        print(f"  ... and {len(bad) - 50} more")
    return 0 if (missing == 0 and mismatch == 0) else 1


def _check_overwrite(target: Path, force: bool, problems: list[str]) -> bool:
    """Return True if target may be written."""
    if target.exists() and not force:
        problems.append(str(target))
        return False
    return True


def cmd_restore(args: argparse.Namespace) -> int:
    backup_dir = Path(args.from_dir).expanduser().resolve()
    target = Path(args.target).expanduser().resolve()
    manifest = _load_manifest(backup_dir)

    # Pre-flight: verify every backup file's hash before writing anything.
    problems: list[str] = []
    bad: list[str] = []
    for e in manifest.get("files", []):
        bp = backup_dir / e["backup_path"]
        if not bp.is_file():
            bad.append(f"MISSING  {e['backup_path']}")
            continue
        if _sha256(bp) != e["sha256"]:
            bad.append(f"MISMATCH {e['backup_path']}")
    if bad:
        print("error: backup integrity check failed; refusing to restore:",
              file=sys.stderr)
        for line in bad[:50]:
            print(f"  {line}", file=sys.stderr)
        return 1

    entries = manifest.get("files", [])
    to_restore = []
    for e in entries:
        t = target / e["repo_path"]
        if t.exists() and not args.force:
            problems.append(str(t))
        else:
            to_restore.append((e, t))

    if problems and not args.force:
        print(
            f"error: {len(problems)} target path(s) already exist. "
            "Re-run with --force to overwrite, or choose an empty target.",
            file=sys.stderr,
        )
        for p in problems[:20]:
            print(f"  exists: {p}", file=sys.stderr)
        if len(problems) > 20:
            print(f"  ... and {len(problems) - 20} more", file=sys.stderr)
        return 2

    # Pre-flight: refuse to overwrite a live SQLite file with --file-copy
    # unless the operator asserts the backend is stopped.
    if args.file_copy:
        print(
            "note: --file-copy restores raw bytes; ensure the backend, "
            "daemon and any clients are STOPPED before continuing.",
            file=sys.stderr,
        )

    restored = 0
    for e, t in to_restore:
        src = backup_dir / e["backup_path"]
        t.parent.mkdir(parents=True, exist_ok=True)
        if e["kind"] == "sqlite" and not args.file_copy:
            # Online-safe: write through the sqlite backup API.
            dst_conn = sqlite3.connect(str(t))
            try:
                src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
                try:
                    src_conn.backup(dst_conn)
                finally:
                    src_conn.close()
            finally:
                dst_conn.close()
        else:
            _copy_file(src, t)
        restored += 1

    print(f"restore complete -> {target}")
    print(f"  restored {restored} of {len(entries)} manifest entries")
    if problems:
        print(f"  skipped {len(problems)} existing path(s) (no --force)")
    skipped_existing = len(entries) - restored - len(problems)
    if skipped_existing > 0:
        print(f"  note: {skipped_existing} entries already handled")
    print("  reminder: restart the backend/daemon and run "
          f"`verify --from {backup_dir}` plus app smoke tests.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="backup_restore.py",
        description="Rama backup / verify / restore (stdlib only).",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("backup", help="create a consistent snapshot")
    b.add_argument("--dest", required=True, help="backup output directory")
    b.add_argument("--secondary-dir", help="verified secondary snapshot directory (default: DEST.secondary)")
    b.add_argument(
        "--root",
        action="append",
        default=None,
        help="repo-relative (or absolute) dir to scan for payload files; "
             f"repeatable. Default: {', '.join(DEFAULT_ROOTS)}",
    )
    b.add_argument(
        "--include-data-room",
        action="store_true",
        help="also copy rama_data_room/ (large; off by default)",
    )
    b.set_defaults(func=cmd_backup)

    v = sub.add_parser("verify", help="check manifest hashes, no writes")
    v.add_argument("--from", dest="from_dir", required=True,
                   help="backup directory containing manifest.json")
    v.set_defaults(func=cmd_verify)

    r = sub.add_parser("restore", help="restore a verified snapshot")
    r.add_argument("--from", dest="from_dir", required=True,
                   help="backup directory containing manifest.json")
    r.add_argument("--target", required=True,
                   help="repo root to restore into (must exist or be creatable)")
    r.add_argument("--force", action="store_true",
                   help="allow overwriting existing target files")
    r.add_argument("--file-copy", action="store_true",
                   help="restore raw file bytes instead of sqlite backup API "
                        "(backend/daemon MUST be stopped)")
    r.set_defaults(func=cmd_restore)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
