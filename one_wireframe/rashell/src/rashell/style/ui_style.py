"""UIStyle: owns zoom, theme, filter, font and the stylesheet.

Styling guarantees:

* **Scope.** ``UIStyle(prefs, scope=None)`` can style the whole ``QApplication``.
  Pass a widget as *scope* and the stylesheet, palette and
  font are applied to that widget's subtree only, so a shell can be embedded
  in a host app or two differently themed shells can coexist.
* **System theme.** With the ``follow_system_theme`` pref the effective theme
  is ``theme_light`` / ``theme_dark`` according to the OS colour scheme, and
  it updates live (``colorSchemeChanged``).
* **Reduced motion.** ``ui.tokens.motion`` has every duration at 0 when the
  ``reduce_motion`` pref is on.
* **Batching.** ``with ui.batch(): ...`` collapses many pref changes into one
  restyle.
* **No silent typos.** ``ui.unresolved_tokens()`` lists any ``$token`` that
  survived substitution.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from functools import lru_cache
from importlib import resources
from string import Template
from typing import TYPE_CHECKING, Any, ClassVar
from types import MappingProxyType

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QStyleFactory, QWidget

from ..core.colors import lightness
from ..core.colors import ensure_contrast
from ..core.constants import (
    BACKDROP_CHROME_ALPHA, BACKDROP_DRAWER_ALPHA, BASE_POINT_SIZE, CHROME_ALPHA, DRAWER_ALPHA,
)
from ..core.filters import ColorFilterSettings, apply_color_filter
from ..core.fonts import FontChoice, make_font
from ..core.themes import THEMES
from ..core.tokens import Tokens
from .tokens import build_tokens
from rashell.diagnostics import debug_exception
from rashell.platform.native import capabilities
from .tokens import make_palette

if TYPE_CHECKING:
    from ..core.prefs import Prefs
    from ..core.themes import Theme


# Marker separating the host app's own QSS from the QSS we generate, so a second
# UIStyle (tests, hot reload) never captures our output as "host QSS".
_QSS_MARK = "/* >>> rama-shell generated stylesheet >>> */"
_TOKEN = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*")


@lru_cache(maxsize=1)
def _shell_qss() -> str:
    """The ``$token`` QSS template shipped next to this module (shell.qss)."""
    return resources.files("rashell.style").joinpath("shell.qss").read_text(encoding="utf-8")


def _safe_disconnect(connection: object) -> None:
    """QObject.disconnect that tolerates already-dead senders/receivers."""
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            QObject.disconnect(connection)
    except (RuntimeError, TypeError):
        pass


def repolish(widget: QWidget) -> None:
    """Re-evaluate QSS after a dynamic property changed."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def _max_contrast(foreground: str, backgrounds: tuple[str, ...], minimum: float) -> str:
    for background in backgrounds:
        foreground = ensure_contrast(foreground, background, minimum)
    return foreground


class UIStyle(QObject):
    """Single owner of theme, filter, zoom, transparency, motion and interface font.

    Listens to Prefs, coalesces bursts of changes into one restyle, and emits
    ``changed`` after the stylesheet/font were re-applied so custom-painted
    widgets can refresh (``ui.watch(widget, fn)`` is the usual way).
    """

    changed = Signal()
    _KEYS: ClassVar[set[str]] = {
        "theme", "theme_light", "theme_dark", "follow_system_theme", "ui_zoom",
        "ui_font_family", "ui_font_style", "reduce_transparency", "reduce_motion",
        "high_contrast", "skin", "backdrop", "filter_preset", "filter_amount", "filter_brightness",
        "filter_contrast", "filter_saturation",
    }

    def __init__(self, prefs: Prefs, scope: QWidget | None = None, *, force_fusion: bool = False):
        super().__init__()
        self.prefs = prefs
        self.scope = scope
        self.force_fusion = force_fusion
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self.apply)
        self._extra_qss: list[str] = []
        self._base_qss: str | None = None
        self._colors_cache: tuple[Any, Mapping[str, str]] | None = None
        self._tokens_cache: tuple[Any, Tokens] | None = None
        self._styled = False
        self._style_ref: Any = None
        self._scheme_mode: str | None = None
        self._scheme_override = False
        self._palette_key: Any = None
        self._font_key: Any = None
        self._batch_depth = 0
        self._batch_dirty = False
        self._system_dark = True
        self.refresh_system_scheme()
        prefs.changed.connect(self._on_pref)
        hints = QGuiApplication.styleHints()
        signal = getattr(hints, "colorSchemeChanged", None)
        if signal is not None:
            signal.connect(self._on_system_scheme)

    def set_scope(self, scope: QWidget | None) -> None:
        """Bind styling to one widget subtree; ``None`` explicitly means app-wide."""
        if self.scope is scope:
            return
        self.scope = scope
        self._base_qss = None
        self._palette_key = None
        self._font_key = None
        self._styled = False

    # -- theme resolution --------------------------------------------------
    @property
    def system_dark(self) -> bool:
        """True when the OS currently uses a dark colour scheme."""
        return self._system_dark

    @property
    def theme_key(self) -> str:
        p = self.prefs
        if p["follow_system_theme"]:
            return str(p["theme_dark"] if self._system_dark else p["theme_light"])
        return str(p["theme"])

    @property
    def theme(self) -> Theme:
        return THEMES.get(self.theme_key) or next(iter(THEMES.values()))

    @property
    def filter_settings(self) -> ColorFilterSettings:
        p = self.prefs
        return ColorFilterSettings(
            p["filter_preset"], p["filter_amount"], p["filter_brightness"],
            p["filter_contrast"], p["filter_saturation"],
        )

    def filtered(self, colors: Mapping[str, str]) -> dict[str, str]:
        """Any palette, run through the active colour filter (and contrast clamp)."""
        return apply_color_filter(colors, self.filter_settings)

    @property
    def colors(self) -> Mapping[str, str]:
        """The active theme's colours after the colour filter. Paint with these.

        Cached per (theme, filter); treat the returned dict as read-only.
        """
        theme = self.theme
        key = (theme.key, id(theme), self.filter_settings, self.prefs["high_contrast"])
        cached = self._colors_cache
        if cached is None or cached[0] != key:
            colors = self.filtered(theme.colors)
            if self.prefs["high_contrast"]:
                backgrounds = (colors["window"], colors["card"], colors["sidebar"])
                colors["text"] = _max_contrast(colors["text"], backgrounds, 7.0)
                colors["muted"] = _max_contrast(colors["muted"], backgrounds, 4.5)
                colors["border"] = _max_contrast(colors["border"], backgrounds, 3.0)
                colors["accent"] = _max_contrast(
                    colors["accent"], (colors["window"], colors["card"]), 4.5
                )
                colors["accent_text"] = ensure_contrast(
                    colors["accent_text"], colors["accent"], 4.5
                )
            cached = (key, MappingProxyType(colors))
            self._colors_cache = cached
        return cached[1]

    # -- flags ---------------------------------------------------------------
    @property
    def translucent(self) -> bool:
        caps = capabilities()
        return (
            (caps.translucency or caps.backdrop)
            and not self.prefs["reduce_transparency"]
            and not self.prefs["high_contrast"]
        )

    @property
    def reduce_motion(self) -> bool:
        return bool(self.prefs["reduce_motion"])

    @property
    def backdrop_active(self) -> bool:
        """Windows 11 Mica/Acrylic is on (supported, enabled, not reduced)."""
        return bool(capabilities().backdrop and self.translucent and self.prefs["backdrop"] != "none")

    @property
    def chrome_alpha(self) -> int:
        if not self.translucent:
            return 255
        if self.backdrop_active:
            return BACKDROP_CHROME_ALPHA
        return CHROME_ALPHA if capabilities().translucency else 255

    @property
    def drawer_alpha(self) -> int:
        if not self.translucent:
            return 255
        if self.backdrop_active:
            return BACKDROP_DRAWER_ALPHA
        return DRAWER_ALPHA if capabilities().translucency else 255

    @property
    def zoom(self) -> float:
        return float(self.prefs["ui_zoom"])

    @property
    def skin_name(self) -> str:
        return str(self.prefs["skin"])

    @property
    def font_choice(self) -> FontChoice:
        return FontChoice(self.prefs["ui_font_family"], self.prefs["ui_font_style"])

    def s(self, value: float) -> int:
        """Scale a logical pixel size by the interface zoom."""
        return max(1, round(value * self.zoom))

    @property
    def tokens(self) -> Tokens:
        """The unified token set for the current theme/zoom/flags."""
        key = (self.theme_key, id(self.theme), self.filter_settings, self.zoom,
               self.chrome_alpha, self.drawer_alpha, self.reduce_motion,
               self.prefs["high_contrast"])
        cached = self._tokens_cache
        if cached is None or cached[0] != key:
            cached = (key, build_tokens(
                self.colors, self.zoom, self.chrome_alpha, self.drawer_alpha, self.reduce_motion))
            self._tokens_cache = cached
        return cached[1]

    def ms(self, name: str) -> int:
        """Motion duration by token name (``"hover_ms"``...), 0 when motion is reduced."""
        return int(getattr(self.tokens.motion, name))

    # -- reacting to changes ---------------------------------------------------
    def _on_pref(self, key: str, _value: object) -> None:
        if key not in self._KEYS:
            return
        if key == "follow_system_theme":
            self.refresh_system_scheme()
        if self._batch_depth:
            self._batch_dirty = True
        else:
            self._timer.start()

    def _on_system_scheme(self, *_args: object) -> None:
        if not self.prefs["follow_system_theme"]:
            return
        before = self._system_dark
        self.refresh_system_scheme()
        if before != self._system_dark:
            self._timer.start()

    def refresh_system_scheme(self) -> bool:
        """Re-read the OS colour scheme. Returns True if it is dark.

        While we follow the system we never override the native scheme (Qt
        would then report *our* choice instead of the OS's).
        """
        hints = QGuiApplication.styleHints()
        if self._scheme_override and hasattr(hints, "unsetColorScheme"):
            hints.unsetColorScheme()
            self._scheme_override = False
            self._scheme_mode = None
        reader = getattr(hints, "colorScheme", None)
        if reader is not None:
            scheme = reader()
            enum = getattr(Qt, "ColorScheme", None)
            if enum is not None and scheme == enum.Dark:
                self._system_dark = True
            elif enum is not None and scheme == enum.Light:
                self._system_dark = False
        return self._system_dark

    @contextmanager
    def batch(self) -> Iterator[None]:
        """Group several pref changes into a single restyle::

            with ui.batch():
                prefs.set("theme", "nord"); prefs.set("ui_zoom", 1.2)
        """
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth -= 1
            if not self._batch_depth and self._batch_dirty:
                self._batch_dirty = False
                self._timer.start()

    # -- QSS -------------------------------------------------------------------
    def add_qss(self, template: str) -> None:
        """App-specific QSS that may use the same $tokens, e.g. ``$accent``, ``$p_m``."""
        self._extra_qss.append(template)
        self._timer.start()

    def _parts(self) -> list[str]:
        return [self._base_qss or "", _QSS_MARK, _shell_qss(), *self._extra_qss]

    def qss(self) -> str:
        """host QSS (captured on first apply) + marker + shell QSS + app extras."""
        values = self.tokens.qss()
        return "\n".join(Template(p).safe_substitute(values) for p in self._parts() if p)

    def unresolved_tokens(self) -> list[str]:
        """``$names`` left in the generated QSS (typos). Empty list = healthy.

        The host's own QSS is skipped, it may legitimately contain ``$``.
        """
        values = self.tokens.qss()
        found: set[str] = set()
        for part in self._parts()[2:]:
            text = Template(part).safe_substitute(values)
            found.update(_TOKEN.findall(text))
        return sorted(found)

    def watch(self, owner: QObject, fn: Callable[[], None]) -> None:
        """Call ``fn`` now and after every restyle; disconnects when *owner* is destroyed."""

        def call() -> None:
            try:
                fn()
            except RuntimeError:  # owner's C++ object is already gone
                pass

        connection = self.changed.connect(call)
        owner.destroyed.connect(lambda *_: _safe_disconnect(connection))
        call()

    # -- applying ---------------------------------------------------------------
    def _sync_color_scheme(self) -> None:
        """Match native title bars/dialogs to the *effective* window colour (Qt 6.8+).

        Skipped while following the system (the OS already decides).
        """
        if self.scope is not None or self.prefs["follow_system_theme"]:
            return
        mode = "dark" if lightness(self.colors["window"]) < 0.5 else "light"
        if mode == self._scheme_mode:
            return
        hints = QGuiApplication.styleHints()
        enum = getattr(Qt, "ColorScheme", None)
        if enum is None or not hasattr(hints, "setColorScheme"):
            self._scheme_mode = mode
            return
        try:
            hints.setColorScheme(enum.Dark if mode == "dark" else enum.Light)
            self._scheme_override = True
            self._scheme_mode = mode
        except (AttributeError, RuntimeError) as exc:  # platform without support
            debug_exception("setting the system color scheme", exc)
            self._scheme_mode = mode

    def apply(self) -> None:
        app = QApplication.instance()
        if app is None:
            return
        target: Any = self.scope if self.scope is not None else app
        if self._base_qss is None:
            self._base_qss = target.styleSheet().split(_QSS_MARK)[0].strip()
        self._colors_cache = None
        if not self._styled and self.force_fusion:
            if self.scope is None:
                app.setStyle("Fusion")
            else:
                self._style_ref = QStyleFactory.create("Fusion")
                if self._style_ref is not None:
                    self.scope.setStyle(self._style_ref)
            self._styled = True
        self._sync_color_scheme()

        theme = self.theme
        palette_key = (theme.key, id(theme), self.filter_settings)
        if palette_key != self._palette_key:
            target.setPalette(make_palette(self.colors))
            self._palette_key = palette_key
        font_key = (self.font_choice, self.zoom)
        if font_key != self._font_key:
            target.setFont(make_font(self.font_choice, BASE_POINT_SIZE * self.zoom))
            self._font_key = font_key

        target.setStyleSheet(self.qss())
        self.changed.emit()
