"""Typed, validated, observable preferences (per app).

Preference-store guarantees:

* ``get()`` is strict (unknown keys raise) unless you pass a fallback;
* ``reset()`` / ``reset_all()``, per-key ``Pref.reset()``;
* schema versions with migrations (``schema=2, migrations={2: fn}``);
* validators (``register(..., validator=fn)``) with readable errors;
* ``secret=True`` keys are kept in the OS keyring, never in QSettings;
* ``export_dict()`` / ``import_dict()`` for JSON profiles;
* ``subscribe()`` auto-disconnects when its owner dies (no leaked bindings);
* optional namespaces isolate independent window preference contexts;
* ``save_geometry`` keeps the maximised state, ``restore_geometry`` makes sure
  the window lands on a visible screen.
"""

from __future__ import annotations

import copy
import json
import math
import re
import warnings
from urllib.parse import quote
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QObject, QSettings, Signal
from rashell.diagnostics import debug_exception
from PySide6.QtWidgets import QMainWindow

from . import secrets
from .constants import (
    DRAWER_DEFAULT, DRAWER_MAX, DRAWER_MIN, PREFS_SCHEMA,
    SIDE_PANEL_DEFAULT, SIDE_PANEL_MAX, SIDE_PANEL_MIN,
    ZOOM_MAX, ZOOM_MIN,
)
from .filters import FILTERS
from .themes import THEMES

_MISSING: Any = object()
_SHELL_SCHEMA_KEY = "_shell_schema"
_APP_SCHEMA_KEY = "_schema"

Validator = Callable[[Any], "str | bool | None"]


@dataclass
class _Spec:
    default: Any
    kind: type
    lo: float | None = None
    hi: float | None = None
    choices: Any = None            # collection or zero-arg callable returning one
    declared: Any = None           # default exactly as passed to register()
    validator: Validator | None = None
    secret: bool = False
    restart_required: bool = False
    label: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class PrefError(KeyError):
    """Unknown preference key (readable message, unlike a bare KeyError)."""

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""


class PrefValidationError(ValueError):
    """A value was rejected by a validator."""

    def __init__(self, key: str, message: str):
        super().__init__(f"{key}: {message}")
        self.key, self.reason = key, message


class _MemoryStore:
    """Minimal QSettings stand-in: nothing touches the disk (for tests)."""

    def __init__(self) -> None:
        self._d: dict[str, Any] = {}

    def value(self, key: str, default: Any = None) -> Any:
        return self._d.get(key, default)

    def setValue(self, key: str, value: Any) -> None:
        self._d[key] = value

    def contains(self, key: str) -> bool:
        return key in self._d

    def remove(self, key: str) -> None:
        self._d.pop(key, None)

    def allKeys(self) -> list[str]:
        return list(self._d)

    def sync(self) -> None:
        pass


class _NamespacedStore:
    """Prefix a QSettings-compatible store without exposing group state."""

    def __init__(self, store: Any, namespace: str) -> None:
        self._store = store
        self._prefix = namespace.strip("/") + "/"

    def value(self, key: str, default: Any = None) -> Any:
        return self._store.value(self._prefix + key, default)

    def setValue(self, key: str, value: Any) -> None:
        self._store.setValue(self._prefix + key, value)

    def contains(self, key: str) -> bool:
        return self._store.contains(self._prefix + key)

    def remove(self, key: str) -> None:
        self._store.remove(self._prefix + key)

    def allKeys(self) -> list[str]:
        return [key[len(self._prefix):] for key in self._store.allKeys()
                if key.startswith(self._prefix)]

    def sync(self) -> None:
        self._store.sync()


class RawStore:
    """What migrations get: raw access to stored values (before typing)."""

    def __init__(self, qs: Any):
        self._qs = qs

    def get(self, key: str, default: Any = None) -> Any:
        return self._qs.value(key, default)

    def set(self, key: str, value: Any) -> None:
        self._qs.setValue(key, value)

    def remove(self, key: str) -> None:
        self._qs.remove(key)

    def rename(self, old: str, new: str) -> None:
        if self._qs.contains(old):
            if not self._qs.contains(new):
                self._qs.setValue(new, self._qs.value(old))
            self._qs.remove(old)

    def keys(self) -> list[str]:
        return list(self._qs.allKeys())

    def __contains__(self, key: str) -> bool:
        return bool(self._qs.contains(key))


Migration = Callable[[RawStore], None]


class Pref(QObject):
    """Handle for one preference: ``.value``, ``.set(v)``, ``.reset()`` and ``.changed(value)``."""

    changed = Signal(object)

    def __init__(self, prefs: Prefs, key: str):
        super().__init__(prefs)
        self._prefs, self.key = prefs, key
        prefs.changed.connect(self._on)

    def _on(self, key: str, value: Any) -> None:
        if key == self.key:
            self.changed.emit(value)

    @property
    def value(self) -> Any:
        return self._prefs[self.key]

    @property
    def default(self) -> Any:
        return self._prefs.default(self.key)

    def set(self, value: Any) -> bool:
        return self._prefs.set(self.key, value)

    def reset(self) -> bool:
        return self._prefs.reset(self.key)


class ScopedPrefs:
    """``prefs.scope("myapp")``: every key is prefixed with ``myapp.``."""

    def __init__(self, prefs: Prefs, prefix: str):
        self._p = prefs
        self.prefix = prefix.rstrip(".") + "."

    def key(self, name: str) -> str:
        return self.prefix + name

    def register(self, name: str, default: Any, **kwargs: Any) -> Pref:
        return self._p.register(self.key(name), default, **kwargs)

    def __getitem__(self, name: str) -> Any:
        return self._p[self.key(name)]

    def get(self, name: str, fallback: Any = _MISSING) -> Any:
        return self._p.get(self.key(name), fallback)

    def set(self, name: str, value: Any) -> bool:
        return self._p.set(self.key(name), value)

    def reset(self, name: str) -> bool:
        return self._p.reset(self.key(name))


class Prefs(QObject):
    """Typed preference store backed by QSettings.

    * ``prefs["key"]`` reads, ``prefs.set("key", value)`` writes and validates.
    * ``prefs.get("key")`` is strict; ``prefs.get("key", fallback)`` is lenient.
    * ``changed(key, value)`` fires only when a value actually changes, so
      two-way bindings can never loop.
    * ``register()`` adds a key and returns a :class:`Pref` handle. Registering
      again with a *different* default/range keeps the first definition and
      emits a RuntimeWarning.
    * list/dict values are stored as JSON.
    * ``defaults`` overrides registered defaults (e.g. ``{"theme": "nord"}``).
    * ``path`` stores to an .ini file; ``memory=True`` never touches the disk.
    * ``schema`` + ``migrations`` upgrade older stored data (see :meth:`_migrate`).
    """

    changed = Signal(str, object)

    def __init__(
        self,
        org: str,
        app: str,
        *,
        path: str | None = None,
        memory: bool = False,
        defaults: Mapping[str, Any] | None = None,
        schema: int = 1,
        migrations: Mapping[int, Migration] | None = None,
        namespace: str | None = None,
    ):
        super().__init__()
        self.org, self.app = org, app
        self.namespace = (namespace or "").strip("/")
        if self.namespace and any(
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", part)
            for part in self.namespace.split("/")
        ):
            raise ValueError("Preference namespace must contain safe identifier segments")
        if memory:
            store: Any = _MemoryStore()
        elif path:
            store = QSettings(path, QSettings.Format.IniFormat)
        else:
            store = QSettings(org, app)
        self._qs = _NamespacedStore(store, self.namespace) if self.namespace else store
        self._secret_service = f"{org}.{app}" + (f".{self.namespace.replace('/', '.')}" if self.namespace else "")
        self._specs: dict[str, _Spec] = {}
        self._values: dict[str, Any] = {}
        self._handles: dict[str, Pref] = {}
        self._overrides = dict(defaults or {})
        self.schema = int(schema)
        self._migrate(dict(migrations or {}))
        self.register("theme", "midnight", choices=lambda: THEMES.keys(), label="Theme")
        self.register("follow_system_theme", False, label="Follow system light/dark")
        self.register("theme_light", "daylight", choices=lambda: [k for k, t in THEMES.items() if t.mode == "light"], label="Light theme")
        self.register("theme_dark", "midnight", choices=lambda: [k for k, t in THEMES.items() if t.mode == "dark"], label="Dark theme")
        self.register("ui_zoom", 1.0, lo=ZOOM_MIN, hi=ZOOM_MAX, label="Interface zoom")
        self.register("ui_font_family", "")
        self.register("ui_font_style", "")
        self.register("reduce_transparency", False, label="Reduce transparency")
        self.register("reduce_motion", False, label="Reduce motion")
        self.register("high_contrast", False, label="High contrast")
        self.register("window_frame", "native", choices=("native", "custom"),
                      restart_required=True, label="Window frame")
        self.register("unified_titlebar", False, restart_required=True,
                      label="Unified macOS title bar")
        self.register("backdrop", "mica", choices=("none", "mica", "acrylic"),
                      label="Window backdrop (Windows 11)")
        self.register("skin", "flat", choices=("flat", "material", "fluent"), label="Component skin")
        self.register("filter_preset", "none", choices=lambda: FILTERS.keys())
        self.register("filter_amount", 100, lo=0, hi=100)
        self.register("filter_brightness", 0, lo=-50, hi=50)
        self.register("filter_contrast", 0, lo=-50, hi=50)
        self.register("filter_saturation", 0, lo=-100, hi=100)
        self.register("drawer_expanded", True)
        self.register("drawer_width", DRAWER_DEFAULT, lo=DRAWER_MIN, hi=DRAWER_MAX)
        self.register("side_panel_expanded", False)
        self.register("side_panel_width", SIDE_PANEL_DEFAULT, lo=SIDE_PANEL_MIN, hi=SIDE_PANEL_MAX)
        self.register("toasts_enabled", True, label="Show notifications")
        self.register("command_palette_recent", [], kind=list)

    # -- schema / migrations -------------------------------------------------
    def _migrate(self, migrations: dict[int, Migration]) -> None:
        """Run shell migrations, then the app's, each exactly once, in order."""
        raw = RawStore(self._qs)
        stored_shell = self._stored_schema(_SHELL_SCHEMA_KEY, PREFS_SCHEMA)
        if stored_shell is None:
            # Malformed marker: treat as current rather than crash or downgrade.
            stored_shell = PREFS_SCHEMA
        if stored_shell < PREFS_SCHEMA:
            # Existing values remain valid; newly introduced settings take defaults.
            if stored_shell < 5 and raw.get("window_frame") == "custom":
                # 1.1.x defaulted to the frameless window; 1.2 uses the native
                # title bar. Drop the stored value so the new default applies.
                # (Pick "Custom frameless window" again in Settings to opt back in.)
                raw.remove("window_frame")
            self._qs.setValue(_SHELL_SCHEMA_KEY, PREFS_SCHEMA)
        elif stored_shell > PREFS_SCHEMA:
            warnings.warn(
                f"Stored shell preferences use schema {stored_shell}, newer than this shell's {PREFS_SCHEMA}.",
                RuntimeWarning, stacklevel=3,
            )
        stored_app = self._stored_schema(_APP_SCHEMA_KEY, 1)
        if stored_app is None:
            stored_app = 1
        for version in sorted(v for v in migrations if stored_app < v <= self.schema):
            migrations[version](raw)
            self._qs.setValue(_APP_SCHEMA_KEY, version)
        if stored_app > self.schema:
            warnings.warn(
                f"Stored preferences use schema {stored_app}, newer than this app's {self.schema}.",
                RuntimeWarning, stacklevel=3,
            )
        elif self.schema > stored_app:
            self._qs.setValue(_APP_SCHEMA_KEY, self.schema)

    def _stored_schema(self, key: str, default: int) -> int | None:
        """Read a schema marker; None when the stored value is not an integer."""
        try:
            return int(self._qs.value(key, default) or default)
        except (TypeError, ValueError):
            return None

    # -- schema --------------------------------------------------------------
    def register(
        self,
        key: str,
        default: Any,
        *,
        kind: type | None = None,
        lo: float | None = None,
        hi: float | None = None,
        choices: Any = None,
        validator: Validator | None = None,
        secret: bool = False,
        restart_required: bool = False,
        label: str = "",
    ) -> Pref:
        """Declare a key. Registering an existing key returns its handle."""
        if key in self._handles:
            old = self._specs[key]
            clashes = []
            if default != old.declared:
                clashes.append("default")
            if lo is not None and lo != old.lo:
                clashes.append("lo")
            if hi is not None and hi != old.hi:
                clashes.append("hi")
            if kind is not None and kind is not old.kind:
                clashes.append("kind")
            if clashes:
                warnings.warn(
                    f"Preference {key!r} is already registered with a different "
                    f"{'/'.join(clashes)}; keeping the first definition.",
                    RuntimeWarning, stacklevel=2,
                )
            return self._handles[key]
        spec = _Spec(default, kind or type(default), lo, hi, choices, declared=default,
                     validator=validator, secret=secret, restart_required=restart_required,
                     label=label)
        if key in self._overrides:
            spec.default = self._coerce(spec, self._overrides[key])
        self._specs[key] = spec
        if secret:
            raw: Any = secrets.get_secret(self._secret_service, key) or None
        else:
            raw = self._qs.value(key, self._encode(spec, spec.default))
        self._values[key] = self._coerce(spec, raw)
        handle = Pref(self, key)
        self._handles[key] = handle
        return handle

    def scope(self, prefix: str) -> ScopedPrefs:
        return ScopedPrefs(self, prefix)

    # -- coercion --------------------------------------------------------------
    @staticmethod
    def _encode(spec: _Spec, value: Any) -> Any:
        return json.dumps(value) if spec.kind in (list, dict) else value

    @staticmethod
    def _coerce(spec: _Spec, raw: Any) -> Any:
        if raw is None:
            return copy.deepcopy(spec.default)
        if spec.kind in (list, dict):
            value = raw
            if isinstance(value, str):  # QSettings hands back a bare string
                try:
                    value = json.loads(value) if value.strip() else spec.default
                except ValueError:
                    return copy.deepcopy(spec.default)
            if spec.kind is list and isinstance(value, tuple):
                value = list(value)
            return value if isinstance(value, spec.kind) else copy.deepcopy(spec.default)
        try:
            if spec.kind is bool:
                value = (
                    raw.strip().lower() in ("1", "true", "yes", "on")
                    if isinstance(raw, str) else bool(raw)
                )
            elif spec.kind is int:
                value = round(float(raw))
            elif spec.kind is float:
                value = float(raw)
                if not math.isfinite(value):
                    return spec.default
            else:
                value = str(raw)
        except (TypeError, ValueError):
            return spec.default
        if spec.kind in (int, float):
            if spec.lo is not None:
                value = max(spec.lo, value)
            if spec.hi is not None:
                value = min(spec.hi, value)
            if spec.kind is int:
                value = int(value)
        if spec.choices is not None:
            allowed = spec.choices() if callable(spec.choices) else spec.choices
            if value not in allowed:
                return spec.default
        return value

    # -- access ----------------------------------------------------------------
    def _unknown(self, key: str) -> PrefError:
        return PrefError(
            f"Preference {key!r} is not registered. "
            f"Call prefs.register({key!r}, <default>) first (known keys: "
            f"{', '.join(sorted(self._specs))})."
        )

    def __getitem__(self, key: str) -> Any:
        try:
            return self._values[key]
        except KeyError:
            raise self._unknown(key) from None

    def __contains__(self, key: object) -> bool:
        return key in self._specs

    def keys(self) -> list[str]:
        return list(self._specs)

    def get(self, key: str, fallback: Any = _MISSING) -> Any:
        """Strict by default: unknown keys raise :class:`PrefError`.

        Pass an explicit *fallback* to opt into the lenient behaviour.
        """
        if key in self._values:
            return self._values[key]
        if fallback is _MISSING:
            raise self._unknown(key)
        return fallback

    def spec(self, key: str) -> _Spec:
        try:
            return self._specs[key]
        except KeyError:
            raise self._unknown(key) from None

    def default(self, key: str) -> Any:
        return copy.deepcopy(self.spec(key).default)

    @staticmethod
    def _type_error(spec: _Spec, value: Any) -> str | None:
        """Reject values that would otherwise silently coerce to a default."""
        kind = spec.kind
        if kind is bool:
            valid = type(value) is bool
        elif kind is int:
            valid = type(value) is int
        elif kind is float:
            valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
        else:
            valid = isinstance(value, kind)
        return None if valid else f"expected {kind.__name__}, got {type(value).__name__}"

    def validate(self, key: str, value: Any) -> str | None:
        """Error text if *value* would be rejected, else None."""
        spec = self.spec(key)
        type_error = self._type_error(spec, value)
        if type_error:
            return type_error
        candidate = self._coerce(spec, value)
        if spec.choices is not None:
            allowed = spec.choices() if callable(spec.choices) else spec.choices
            if candidate not in allowed:
                return f"must be one of: {', '.join(map(str, allowed))}"
        if spec.validator is None:
            return None
        try:
            verdict = spec.validator(candidate)
        except Exception as exc:  # validators are user supplied
            debug_exception(f"preference validator {key}", exc)
            return str(exc) or "invalid value"
        if verdict is None or verdict is True:
            return None
        return verdict if isinstance(verdict, str) else "invalid value"

    def set(self, key: str, value: Any) -> bool:
        """Validate and store. Returns True if the value changed.

        Raises :class:`PrefValidationError` when a validator rejects the value.
        """
        spec = self._specs.get(key)
        if spec is None:
            raise self._unknown(key)
        error = self.validate(key, value)
        if error:
            raise PrefValidationError(key, error)
        new = self._coerce(spec, value)
        old = self._values[key]
        same = (
            abs(old - new) < 1e-9
            if isinstance(new, float) and isinstance(old, float)
            else old == new
        )
        if same:
            return False
        self._values[key] = new
        if spec.secret:
            if not secrets.set_secret(self._secret_service, key, str(new)):
                warnings.warn(
                    f"Secret preference {key!r} is available for this session but could not be saved to the OS keyring. Install the optional 'keyring' dependency and configure a system keyring to persist it.",
                    RuntimeWarning, stacklevel=2,
                )
        else:
            self._qs.setValue(key, self._encode(spec, new))
        self.changed.emit(key, new)
        return True

    def reset(self, key: str) -> bool:
        """Back to the registered default (a stored override is removed)."""
        spec = self.spec(key)
        if spec.secret:
            old = self._values[key]
            new = copy.deepcopy(spec.default)
            self._values[key] = new
            secrets.delete_secret(self._secret_service, key)
            changed = old != new
            if changed:
                self.changed.emit(key, new)
            return changed
        changed = self.set(key, copy.deepcopy(spec.default))
        self._qs.remove(key)
        return changed

    def reset_all(self, prefix: str | None = None, *, keys: Iterable[str] | None = None) -> int:
        """Reset every key (optionally only those starting with *prefix*). Returns how many changed."""
        chosen = list(keys) if keys is not None else [
            k for k in self._specs if prefix is None or k.startswith(prefix)
        ]
        return sum(1 for k in chosen if self.reset(k))

    def is_default(self, key: str) -> bool:
        spec = self.spec(key)
        return bool(self._values[key] == spec.default)

    def sync(self) -> None:
        self._qs.sync()

    # -- observing -------------------------------------------------------------
    def subscribe(
        self, key: str, fn: Callable[[Any], None], owner: QObject | None = None
    ) -> Callable[[], None]:
        """Call ``fn(value)`` whenever *key* changes. Returns a disconnect function.

        With *owner*, the connection dies with it, so bindings never leak.
        """
        handle = self._handles.get(key)
        if handle is None:
            raise self._unknown(key)
        connection = handle.changed.connect(fn)
        state = {"live": True}

        def disconnect() -> None:
            if state["live"]:
                state["live"] = False
                try:
                    import warnings
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", RuntimeWarning)
                        QObject.disconnect(connection)
                except (RuntimeError, TypeError):
                    pass

        if owner is not None:
            owner.destroyed.connect(lambda *_: disconnect())
        return disconnect

    # -- profiles (JSON import / export) -----------------------------------------
    def export_dict(self, *, prefix: str | None = None, only_changed: bool = False) -> dict[str, Any]:
        """Values as plain JSON-able data. Secrets are never exported."""
        out: dict[str, Any] = {}
        for key, spec in self._specs.items():
            if spec.secret or (prefix and not key.startswith(prefix)):
                continue
            if key == "command_palette_recent":
                continue
            if only_changed and self._values[key] == spec.default:
                continue
            out[key] = copy.deepcopy(self._values[key])
        return out

    def import_dict(self, data: Mapping[str, Any]) -> tuple[list[str], list[str]]:
        """Apply a profile. Returns ``(applied, skipped)`` (unknown/invalid keys are skipped)."""
        staged: list[tuple[str, Any]] = []
        skipped: list[str] = []
        for key, value in data.items():
            spec = self._specs.get(key)
            if spec is None or spec.secret:
                skipped.append(key)
                continue
            # Profile files are JSON, so require a compatible JSON type instead
            # of allowing a malformed value to silently coerce to a default.
            compatible = (
                isinstance(value, spec.kind) and not (spec.kind is int and isinstance(value, bool))
                if spec.kind not in (int, float) else
                isinstance(value, (int, float)) and not isinstance(value, bool)
            )
            if not compatible:
                skipped.append(key)
                continue
            error = self.validate(key, value)
            candidate = self._coerce(spec, value)
            if error or (spec.choices is not None and candidate not in (spec.choices() if callable(spec.choices) else spec.choices)):
                skipped.append(key)
                continue
            staged.append((key, value))
        # Nothing is mutated until every item has been examined. Invalid fields
        # are skipped individually; valid fields are then committed in order.
        applied: list[str] = []
        for key, value in staged:
            self.set(key, value)
            applied.append(key)
        return applied, skipped

    def export_json(self, *, indent: int = 2, **kwargs: Any) -> str:
        payload = {"format": "rama-shell-profile", "version": 1, "app": self.app,
                   "namespace": self.namespace, "values": self.export_dict(**kwargs)}
        return json.dumps(payload, indent=indent)

    def import_json(self, text: str) -> tuple[list[str], list[str]]:
        payload = json.loads(text)
        if not isinstance(payload, dict) or payload.get("format") != "rama-shell-profile":
            raise ValueError("Not a Rama Shell profile file")
        if payload.get("version") != 1:
            raise ValueError(f"Unsupported profile version: {payload.get('version')!r}")
        if payload.get("namespace", "") != self.namespace:
            raise ValueError("Profile belongs to a different window preference context")
        values = payload.get("values")
        if not isinstance(values, dict):
            raise ValueError("Profile has no 'values' object")
        return self.import_dict(values)

    # -- window geometry ---------------------------------------------------------
    def save_geometry(self, window: QMainWindow, *, key: str = "main") -> None:
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", key):
            raise ValueError("Window geometry key must be a safe 1–64 character identifier")
        prefix = "" if key == "main" else f"windows/{key}/"
        screen_key = _screen_geometry_key(window)
        screen_prefix = prefix + f"screens/{screen_key}/"
        self._qs.setValue(prefix + "last_screen", screen_key)
        maximized = bool(window.isMaximized() or window.isFullScreen())
        if not maximized:
            geometry = window.saveGeometry()
            self._qs.setValue(screen_prefix + "geometry", geometry)
            self._qs.setValue(prefix + "geometry", geometry)
        self._qs.setValue(screen_prefix + "window_maximized", maximized)
        self._qs.setValue(prefix + "window_maximized", maximized)

    def restore_geometry(self, window: QMainWindow, *, key: str = "main") -> None:
        """Restore size/position, then guarantee the window is reachable.

        A saved position on a monitor that is no longer attached would
        otherwise open the window off-screen.
        """
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", key):
            raise ValueError("Window geometry key must be a safe 1–64 character identifier")
        from PySide6.QtGui import QGuiApplication

        prefix = "" if key == "main" else f"windows/{key}/"
        screen_key = str(self._qs.value(prefix + "last_screen", _screen_geometry_key(window)))
        screen_prefix = prefix + f"screens/{screen_key}/"
        geometry_key = (
            screen_prefix + "geometry"
            if self._qs.contains(screen_prefix + "geometry")
            else prefix + "geometry"
        )
        if self._qs.contains(geometry_key):
            window.restoreGeometry(self._qs.value(geometry_key))
        frame = window.frameGeometry()
        visible = False
        for screen in QGuiApplication.screens():
            overlap = frame.intersected(screen.availableGeometry())
            if overlap.width() >= 120 and overlap.height() >= 60:
                visible = True
                break
        if not visible:
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                window.resize(min(window.width(), area.width()), min(window.height(), area.height()))
                window.move(area.center() - window.rect().center())
        maximized_key = (
            screen_prefix + "window_maximized"
            if self._qs.contains(screen_prefix + "window_maximized")
            else prefix + "window_maximized"
        )
        if self._qs.value(maximized_key, False) in (True, "true", "1", 1):
            window.setWindowState(window.windowState() | _maximized_state())


def _screen_geometry_key(window: QMainWindow) -> str:
    """Return a stable QSettings-safe key for the screen currently hosting a window."""
    screen = window.screen()
    if screen is None:
        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.primaryScreen()
    return quote(screen.name(), safe="") if screen is not None and screen.name() else "default"


def _maximized_state() -> Any:
    from PySide6.QtCore import Qt

    return Qt.WindowState.WindowMaximized
