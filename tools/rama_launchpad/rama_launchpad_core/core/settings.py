"""Persistent, validated user settings (JSON, atomic writes)."""
from __future__ import annotations
import json
import os
import tempfile
from pathlib import Path
from threading import RLock

DATA_DIR = Path.home() / ".rama_launchpad"

# key -> (default, type, min, max)  — min/max only apply to numbers
SCHEMA: dict[str, tuple] = {
    "theme": ("light", str, None, None),
    "columns": (0, int, 0, 5),                     # 0 = automatic
    "probe_interval_s": (2.0, float, 0.5, 60.0),
    "probe_timeout_ms": (400, int, 100, 5000),
    "stop_grace_s": (3.0, float, 0.5, 30.0),
    "restart_delay_s": (2.3, float, 0.0, 30.0),
    "open_browser_timeout_s": (90, int, 10, 600),
    "auto_open_browser": (True, bool, None, None),
    "allow_external_stop": (False, bool, None, None),
    "confirm_external_stop": (True, bool, None, None),
    "confirm_stop_all": (True, bool, None, None),
    "animations": (True, bool, None, None),
    "intro_animation": (True, bool, None, None),
    "log_retention_rows": (100000, int, 1000, 1000000),
    "tail_lines": (400, int, 50, 5000),
    "autorestart": ([], list, None, None),          # app keys restarted after a crash
    "autorestart_max": (3, int, 1, 20),             # max restarts per 5 minutes
    "sort": ("default", str, None, None),           # default | name | status
    "show_section": ("All", str, None, None),
}
CHOICES = {"theme": ("light", "dark"), "sort": ("default", "name", "status")}


class Settings:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DATA_DIR / "settings.json"
        self._lock = RLock()
        self._values: dict = {k: v[0] if not isinstance(v[0], list) else list(v[0])
                              for k, v in SCHEMA.items()}
        self._listeners: list = []
        self.load()

    # -- access --------------------------------------------------------------
    def __getitem__(self, key: str):
        with self._lock:
            return self._values[key]

    def get(self, key: str, default=None):
        with self._lock:
            return self._values.get(key, default)

    def set(self, key: str, value, *, save: bool = True) -> None:
        if key not in SCHEMA:
            raise KeyError(key)
        value = self._coerce(key, value)
        with self._lock:
            if self._values.get(key) == value:
                return
            self._values[key] = value
        if save:
            self.save()
        for fn in tuple(self._listeners):
            try: fn(key, value)
            except Exception: pass

    def on_change(self, fn) -> None:
        self._listeners.append(fn)

    def reset(self) -> None:
        for k, v in SCHEMA.items():
            self.set(k, list(v[0]) if isinstance(v[0], list) else v[0], save=False)
        self.save()

    def as_dict(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._values))

    # -- validation ----------------------------------------------------------
    @staticmethod
    def _coerce(key: str, value):
        default, typ, lo, hi = SCHEMA[key]
        if typ is bool:
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        if typ is list:
            if isinstance(value, (list, tuple, set)):
                return sorted({str(v) for v in value})
            return list(default)
        try:
            value = typ(value)
        except (TypeError, ValueError):
            return default
        if typ in (int, float):
            if lo is not None: value = max(lo, value)
            if hi is not None: value = min(hi, value)
        if key in CHOICES and value not in CHOICES[key]:
            return default
        return value

    # -- persistence -----------------------------------------------------------
    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        with self._lock:
            for k, v in raw.items():
                if k in SCHEMA:
                    self._values[k] = self._coerce(k, v)

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.as_dict(), fh, indent=2, sort_keys=True)
            os.replace(tmp, self.path)
        except OSError:
            pass
