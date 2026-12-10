"""Versioned configuration profiles and recoverable local backups."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import re

from rashell.diagnostics import debug_exception


class ProfileError(ValueError):
    pass


def _validate_theme_pack(data: Any, label: str) -> None:
    if not isinstance(data, dict) or data.get("format") != "rama-shell-theme-pack" or data.get("version") != 1:
        raise ProfileError(f"Invalid theme pack: {label}")
    themes = data.get("themes")
    if not isinstance(themes, list):
        raise ProfileError(f"Theme pack has no themes list: {label}")
    keys: list[str] = []
    for item in themes:
        if not isinstance(item, dict):
            raise ProfileError(f"Theme entry must be an object: {label}")
        key, name, mode, colors = item.get("key"), item.get("name"), item.get("mode"), item.get("colors")
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", key):
            raise ProfileError(f"Theme has an unsafe key: {label}")
        if not isinstance(name, str) or not name.strip() or mode not in ("light", "dark"):
            raise ProfileError(f"Theme metadata is invalid: {label}")
        if not isinstance(colors, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in colors.items()):
            raise ProfileError(f"Theme colours are invalid: {label}")
        keys.append(key)
    if len(keys) != len(set(keys)):
        raise ProfileError(f"Duplicate theme keys in {label}")


class ConfigProfileManager:
    """Persist validated preference profiles without ever serializing secrets."""

    FORMAT = "rama-shell-config-backup"
    VERSION = 1

    def __init__(self, prefs: Any, directory: str | Path) -> None:
        self.prefs = prefs
        self.directory = Path(directory).expanduser()
        self.backup_dir = self.directory.parent / ".backups"
        self.theme_dir = self.directory.parent / "themes"

    @staticmethod
    def _atomic_write(path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, path)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            except OSError as exc:
                debug_exception(f"cleaning up temporary profile {path.name}", exc)

    def export_profile(self, path: str | Path, *, only_changed: bool = False) -> Path:
        target = Path(path).expanduser()
        self._atomic_write(target, self.prefs.export_json(indent=2, only_changed=only_changed))
        return target

    def import_profile(self, path: str | Path, *, backup_first: bool = True) -> tuple[list[str], list[str]]:
        source = Path(path).expanduser()
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProfileError(f"Cannot read profile {source}: {exc}") from exc
        if not isinstance(payload, dict) or payload.get("format") != "rama-shell-profile" or payload.get("version") != 1:
            raise ProfileError("Unsupported or malformed Rama Shell profile")
        values = payload.get("values")
        if payload.get("namespace", "") != getattr(self.prefs, "namespace", ""):
            raise ProfileError("Profile belongs to a different window preference context")
        if not isinstance(values, dict):
            raise ProfileError("Profile must contain a values object")
        if backup_first:
            self.create_backup(label="before-profile-import")
        result = self.prefs.import_dict(values)
        self.prefs.sync()
        return result

    def _read_theme_packs(self) -> dict[str, str]:
        packs: dict[str, str] = {}
        if not self.theme_dir.exists():
            return packs
        for source in sorted(self.theme_dir.glob("*.json")):
            if not source.is_file() or len(source.name) > 96:
                continue
            content = source.read_text(encoding="utf-8")
            if len(content.encode("utf-8")) > 1_000_000:
                raise ProfileError(f"Theme pack is too large to back up: {source.name}")
            data = json.loads(content)
            _validate_theme_pack(data, source.name)
            packs[source.name] = content
        return packs

    def _restore_theme_packs(self, packs: Any) -> None:
        if packs is None:
            return
        if not isinstance(packs, dict):
            raise ProfileError("Backup theme_packs must be an object")
        total = 0
        validated: list[tuple[str, str]] = []
        for filename, content in packs.items():
            if not isinstance(filename, str) or Path(filename).name != filename or not filename.endswith(".json"):
                raise ProfileError(f"Unsafe theme pack filename: {filename!r}")
            if not isinstance(content, str):
                raise ProfileError(f"Theme pack content must be text: {filename}")
            encoded_size = len(content.encode("utf-8"))
            total += encoded_size
            if encoded_size > 1_000_000 or total > 20_000_000:
                raise ProfileError("Backup theme packs exceed the allowed size")
            data = json.loads(content)
            _validate_theme_pack(data, filename)
            validated.append((filename, content))
        for filename, content in validated:
            self._atomic_write(self.theme_dir / filename, content)

    def create_backup(self, *, label: str = "manual") -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        safe_label = "".join(ch.lower() if ch.isalnum() else "-" for ch in label).strip("-")[:32]
        name = f"{stamp}-{safe_label or 'backup'}.json"
        target = self.backup_dir / name
        payload = {
            "format": self.FORMAT,
            "version": self.VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "app": getattr(self.prefs, "app", ""),
            "namespace": getattr(self.prefs, "namespace", ""),
            "values": self.prefs.export_dict(),
            "theme_packs": self._read_theme_packs(),
        }
        self._atomic_write(target, json.dumps(payload, indent=2, ensure_ascii=False))
        return target

    def restore_backup(self, path: str | Path, *, backup_first: bool = True) -> tuple[list[str], list[str]]:
        source = Path(path).expanduser()
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProfileError(f"Cannot read backup {source}: {exc}") from exc
        if not isinstance(payload, dict) or payload.get("format") != self.FORMAT or payload.get("version") != self.VERSION:
            raise ProfileError("Unsupported or malformed Rama Shell backup")
        if payload.get("namespace", "") != getattr(self.prefs, "namespace", ""):
            raise ProfileError("Backup belongs to a different window preference context")
        values = payload.get("values")
        if not isinstance(values, dict):
            raise ProfileError("Backup must contain a values object")
        if backup_first:
            self.create_backup(label="before-restore")
        theme_packs = payload.get("theme_packs", {})
        # Validate all theme files before applying any preference changes.
        self._restore_theme_packs(theme_packs)
        result = self.prefs.import_dict(values)
        self.prefs.sync()
        return result

    def list_backups(self) -> list[Path]:
        if not self.backup_dir.exists():
            return []
        return sorted(self.backup_dir.glob("*.json"), reverse=True)

    def prune(self, keep: int = 30) -> int:
        if keep < 1:
            raise ValueError("At least one backup must be retained")
        backups = self.list_backups()
        removed = backups[keep:]
        for path in removed:
            path.unlink(missing_ok=True)
        return len(removed)
