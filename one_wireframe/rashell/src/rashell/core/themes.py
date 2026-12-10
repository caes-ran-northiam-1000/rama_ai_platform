"""Theme dataclass (validated) and the theme registry."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
import re

from .color_math import best_text_on, blend, contrast_ratio, ensure_contrast, is_valid_color
from rashell.diagnostics import debug_exception

REQUIRED_THEME_COLORS = ("window", "sidebar", "card", "border", "text", "muted")


@dataclass(frozen=True)
class Theme:
    """A colour theme.

    Required colours: window, sidebar, card, border, text, muted.
    Optional (derived when omitted): accent, accent_text, hover, input,
    success, warning, danger, info. Extra keys are allowed and pass through
    the colour filter like the others.

    `sidebar` is also the colour of the window frame (title bar, rail, edge).
    """

    key: str
    name: str
    mode: str  # "dark" | "light"
    colors: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        c = dict(self.colors)
        # readable errors instead of a bare KeyError further down.
        missing = [k for k in REQUIRED_THEME_COLORS if k not in c]
        if missing:
            raise ValueError(
                f"Theme {self.key!r} is missing required colour(s): {', '.join(missing)}"
            )
        invalid = [k for k, v in c.items() if not is_valid_color(v)]
        if invalid:
            raise ValueError(
                f"Theme {self.key!r} has invalid colour value(s) for: {', '.join(invalid)}"
            )
        if not isinstance(self.key, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", self.key):
            raise ValueError("Theme key must be 1–64 safe letters, numbers, dots, underscores or hyphens")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Theme name must be a non-empty string")
        if self.mode not in ("dark", "light"):
            raise ValueError(f"Theme {self.key!r}: mode must be 'dark' or 'light', got {self.mode!r}")
        c.setdefault("accent", "#6c8cff")
        c["accent_text"] = ensure_contrast(c.get("accent_text", best_text_on(c["accent"])), c["accent"], 4.5)
        c["text"] = ensure_contrast(c["text"], c["window"], 4.5)
        c["muted"] = ensure_contrast(c["muted"], c["window"], 3.0)
        c.setdefault("hover", blend(c["card"], c["text"], 0.07))
        c.setdefault(
            "input",
            blend(c["window"], c["text"], 0.04) if self.mode == "dark" else c["card"],
        )
        # Semantic colours: always present so apps never hardcode "#e5484d".
        semantic = (
            {"success": "#4cc38a", "warning": "#f5a524", "danger": "#e5484d", "info": "#6cb4ff"}
            if self.mode == "dark"
            else {"success": "#1a9a5b", "warning": "#b86e00", "danger": "#cf2a2f", "info": "#0b75c9"}
        )
        for name, value in semantic.items():
            c.setdefault(name, value)
        object.__setattr__(self, "colors", MappingProxyType(c))


    def __hash__(self) -> int:
        return hash((self.key, self.name, self.mode, tuple(sorted(self.colors.items()))))

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serialisable theme definition."""
        return {"key": self.key, "name": self.name, "mode": self.mode, "colors": dict(self.colors)}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> "Theme":
        """Create a validated theme from a JSON-compatible mapping."""
        colors = data.get("colors", {})
        if not isinstance(colors, Mapping):
            raise ValueError("Theme colors must be a mapping")
        return cls(str(data.get("key", "")), str(data.get("name", "")),
                   str(data.get("mode", "")), dict(colors))

    def contrast_report(self) -> dict[str, float]:
        """WCAG contrast ratios for the primary text roles."""
        c = self.colors
        return {
            "text_on_window": contrast_ratio(c["text"], c["window"]),
            "muted_on_window": contrast_ratio(c["muted"], c["window"]),
            "accent_text_on_accent": contrast_ratio(c["accent_text"], c["accent"]),
        }

    def contrast_issues(self) -> list[str]:
        report = self.contrast_report()
        issues = []
        if report["text_on_window"] < 4.5: issues.append("text/window is below WCAG AA 4.5:1")
        if report["muted_on_window"] < 3.0: issues.append("muted/window is below 3:1")
        if report["accent_text_on_accent"] < 4.5: issues.append("accent text/accent is below WCAG AA 4.5:1")
        return issues


THEMES: dict[str, Theme] = {}


def register_theme(theme: Theme) -> Theme:
    """Add (or replace) a theme. Call before building the window."""
    THEMES[theme.key] = theme
    return theme


def export_theme_pack(themes: list[Theme] | None = None, *, indent: int = 2) -> str:
    """Serialize selected themes (or all registered themes) to a portable JSON pack."""
    import json
    selected = themes if themes is not None else list(THEMES.values())
    return json.dumps({"format": "rama-shell-theme-pack", "version": 1,
                       "themes": [theme.to_dict() for theme in selected]}, indent=indent)

def import_theme_pack(payload: str | Mapping[str, object], *, replace_existing: bool = False) -> list[Theme]:
    """Validate a complete theme pack before registering any of its themes."""
    import json
    data = json.loads(payload) if isinstance(payload, str) else dict(payload)
    if not isinstance(data, Mapping):
        raise ValueError("Theme pack root must be an object")
    if data.get("format") != "rama-shell-theme-pack" or data.get("version") != 1:
        raise ValueError("Unsupported Rama Shell theme pack")
    raw_themes = data.get("themes")
    if not isinstance(raw_themes, list):
        raise ValueError("Theme pack must contain a themes list")
    themes = [Theme.from_dict(item) for item in raw_themes if isinstance(item, Mapping)]
    if len(themes) != len(raw_themes):
        raise ValueError("Every theme pack entry must be an object")
    keys = [theme.key for theme in themes]
    if len(keys) != len(set(keys)):
        raise ValueError("Theme pack contains duplicate keys")
    conflicts = [key for key in keys if key in THEMES]
    if conflicts and not replace_existing:
        raise ValueError(f"Theme key(s) already registered: {', '.join(conflicts)}")
    for theme in themes:
        register_theme(theme)
    return themes


def save_theme_pack(path: str, themes: list[Theme]) -> str:
    """Atomically save a portable theme pack and return its absolute path."""
    import os
    import tempfile
    from pathlib import Path
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(export_theme_pack(themes))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        except OSError as exc:
            debug_exception(f"cleaning up temporary theme pack {target.name}", exc)
    return str(target)


def load_theme_directory(path: str) -> list[str]:
    """Load all valid ``*.json`` theme packs from a directory; return readable errors."""
    from pathlib import Path
    directory = Path(path).expanduser()
    if not directory.exists():
        return []
    errors: list[str] = []
    for source in sorted(directory.glob("*.json")):
        try:
            payload = source.read_text(encoding="utf-8")
            data = __import__("json").loads(payload)
            if not isinstance(data, Mapping) or data.get("format") != "rama-shell-theme-pack" or data.get("version") != 1:
                raise ValueError("Unsupported Rama Shell theme pack")
            raw = data.get("themes")
            if not isinstance(raw, list):
                raise ValueError("Theme pack must contain a themes list")
            candidates = [Theme.from_dict(item) for item in raw if isinstance(item, Mapping)]
            if len(candidates) != len(raw):
                raise ValueError("Every theme pack entry must be an object")
            keys = [theme.key for theme in candidates]
            if len(keys) != len(set(keys)):
                raise ValueError("Theme pack contains duplicate keys")
            conflicts = [theme for theme in candidates if theme.key in THEMES and THEMES[theme.key] != theme]
            if conflicts:
                raise ValueError("Theme key conflicts with an already registered theme: "
                                 + ", ".join(theme.key for theme in conflicts))
            for theme in candidates:
                if theme.key not in THEMES:
                    register_theme(theme)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            debug_exception(f"loading theme pack {source.name}", exc)
            errors.append(f"{source.name}: {type(exc).__name__}: {exc}")
    return errors
