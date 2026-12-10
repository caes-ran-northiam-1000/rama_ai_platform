"""Declarative settings field specs (keyword-only after `label`)."""

from __future__ import annotations

from dataclasses import KW_ONLY, dataclass
from typing import Any, Callable


@dataclass
class Field:
    """Base declarative setting field.

    Only ``key`` and ``label`` are positional. Defaults, hints, validators,
    conditions, callbacks and restart metadata are keyword-only.
    """

    key: str
    label: str
    _: KW_ONLY
    default: Any = None
    hint: str = ""
    validator: Callable[[Any], str | bool | None] | None = None
    restart_required: bool = False
    visible_if: Callable[[Any], bool] | None = None
    enabled_if: Callable[[Any], bool] | None = None
    on_change: Callable[..., None] | None = None


@dataclass
class Toggle(Field):
    _: KW_ONLY
    default: Any = False


@dataclass
class Number(Field):
    _: KW_ONLY
    default: Any = 0
    lo: float = 0
    hi: float = 100
    step: float = 1
    suffix: str = ""


@dataclass
class Choice(Field):
    _: KW_ONLY
    options: Any = ()  # values, or (label, value) pairs


@dataclass
class Text(Field):
    _: KW_ONLY
    default: Any = ""
    placeholder: str = ""


@dataclass
class Slider(Field):
    _: KW_ONLY
    default: Any = 0
    lo: int = 0
    hi: int = 100

@dataclass
class PathField(Field):
    """Filesystem path picker; use ``directory=True`` for folder selection."""
    _: KW_ONLY
    default: Any = ""
    directory: bool = False
    filters: str = "All files (*)"

@dataclass
class Color(Field):
    """Validated colour value with a native colour chooser."""
    _: KW_ONLY
    default: Any = "#6c8cff"

@dataclass
class Keybinding(Field):
    """Keyboard shortcut preference edited with Qt's key sequence control."""
    _: KW_ONLY
    default: Any = ""

@dataclass
class List(Field):
    """A simple string-list preference edited as comma-separated values."""
    _: KW_ONLY
    default: Any = None

@dataclass
class Password(Field):
    """Secret preference; stored in the OS keyring when available, never in profiles."""
    _: KW_ONLY
    default: Any = ""

@dataclass
class Info(Field):
    """Read-only explanatory content; does not register a preference."""
    _: KW_ONLY
    default: Any = None
    hint: str = ""

@dataclass
class Button(Field):
    """An action row; callback is invoked when the button is pressed."""
    _: KW_ONLY
    default: Any = None
