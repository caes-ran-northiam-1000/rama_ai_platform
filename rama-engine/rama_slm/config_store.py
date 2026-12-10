"""ConfigStore — the single write path for every Rama config profile.

Every save (UI, CLI, script) goes through write(): validate -> lock ->
re-read/conflict-check -> timestamped backup (abort on failure) -> atomic
replace -> per-profile revision bump -> audit line. Nothing else writes
config files.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .config_center import SCHEMA, _coerce, validate_patch, ConfigCorruptError

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def _revision_file(profile: Path) -> Path:
    return profile.with_name(f".{profile.stem}.revision")


def read_revision(profile: Path) -> int:
    try:
        return int(_revision_file(profile).read_text().strip())
    except (OSError, ValueError):
        return 0


def _atomic_write(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".cfg.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_config(profile: Path, *, strict: bool = True) -> dict:
    try:
        data = json.loads(profile.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        if strict:
            raise ConfigCorruptError(f"cannot parse {profile}: {exc}") from exc
        return {}
    if not isinstance(data, dict):
        if strict:
            raise ConfigCorruptError(f"{profile} is not a JSON object")
        return {}
    return data


def validate_config(config: dict) -> list[str]:
    """Validate a full config dict — schema v2 leaves + cross-field rules.
    Unknown sections are preserved but reported as warnings (returned via
    validate_config_detailed); hard errors still block the write."""
    try:
        from .config_schema import validate_config as schema_validate
        errors, _warnings = schema_validate(config)
        return errors
    except Exception:
        pass
    errors: list[str] = []
    for section, value in config.items():
        if section not in SCHEMA:
            errors.append(f"unknown config section: {section}")
            continue
        if isinstance(value, dict):
            for key, leaf in value.items():
                errs = validate_patch({section: {}}, {section: {key: leaf}})
                errors.extend(errs)
    return errors


def backup_dir(root: Path) -> Path:
    return root / "config_backups"


def list_backups(profile: Path, root: Path, keep: int = 50) -> list[Path]:
    """Timestamped backup folders for a profile, newest first."""
    name = profile.stem
    out = []
    for d in sorted(backup_dir(root).glob(f"{name}_*"), reverse=True):
        if (d / profile.name).is_file():
            out.append(d)
    return out[:keep]


def write(
    root: Path,
    profile: Path,
    config: dict,
    *,
    expected_revision: int | None = None,
    backup: bool = True,
) -> dict:
    """The one write path. Returns {"revision": int, "backup": str|None}.

    Raises ConfigCorruptError (unreadable profile), ValueError (invalid
    config or stale expected_revision), OSError (backup/write failure).
    """
    root = Path(root)
    profile = Path(profile)
    profile.parent.mkdir(parents=True, exist_ok=True)
    lock = _lock_for(str(profile.resolve()))
    with lock:
        current = read_config(profile, strict=True) if profile.exists() else {}
        rev = read_revision(profile)
        if expected_revision is not None and rev != expected_revision:
            raise ValueError(
                f"config conflict: profile revision {rev} != expected {expected_revision}"
            )
        errors = validate_config(config)
        if errors:
            raise ValueError("; ".join(errors[:10]))
        backup_path = None
        if backup and profile.exists():
            stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")[:-3]
            bdir = backup_dir(root) / f"{profile.stem}_{stamp}"
            bdir.mkdir(parents=True, exist_ok=True)
            dest = bdir / profile.name
            try:
                dest.write_bytes(profile.read_bytes())
            except OSError as exc:
                raise OSError(f"backup failed — save aborted: {exc}") from exc
            backup_path = str(bdir)
        _atomic_write(profile, (json.dumps(config, indent=2, ensure_ascii=False) + "\n").encode())
        new_rev = rev + 1
        _atomic_write(_revision_file(profile), f"{new_rev}\n".encode())
        _audit(root, profile, rev, new_rev, current, config)
        return {"revision": new_rev, "backup": backup_path}


def _audit(root: Path, profile: Path, old_rev: int, new_rev: int,
           old: dict, new: dict) -> None:
    """Append one JSON line per write to config_audit.log."""
    try:
        changed = []
        for section in set(old) | set(new):
            ov, nv = old.get(section), new.get(section)
            if ov != nv:
                changed.append(section)
        line = json.dumps({
            "ts": datetime.now().isoformat(timespec="seconds"),
            "profile": str(profile),
            "rev": f"{old_rev}->{new_rev}",
            "changed_sections": sorted(changed),
        }, ensure_ascii=False)
        log = root / "config_audit.log"
        # Bound the log: past ~1 MiB keep only the newest ~256 KiB.
        try:
            if log.stat().st_size > 1024 * 1024:
                data = log.read_bytes()[-256 * 1024:]
                nl = data.find(b"\n")
                log.write_bytes(data[nl + 1:] if 0 <= nl < len(data) - 1
                                else data)
        except OSError:
            pass
        with log.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def rollback(root: Path, profile: Path, backup: Path) -> dict:
    """Restore a profile from a timestamped backup folder."""
    src = Path(backup) / Path(profile).name
    if not src.is_file():
        raise FileNotFoundError(f"backup file missing: {src}")
    config = read_config(src, strict=True)
    return write(root, Path(profile), config)
