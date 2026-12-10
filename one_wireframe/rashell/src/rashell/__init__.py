"""Rashell: a themed desktop shell for PySide6 apps.

V5 is the new chrome: `rashell.py` in this package is the canonical
frameless 3-pane shell. Everything below is the feature library it is built on.

Import everything from here; the submodules are internal and may be
reorganised without a breaking release.

    from rashell import Toggle, Number, Choice, SettingsPage
"""

from __future__ import annotations

from ._version import __version__

from .core.colors import (blend, css_color, contrast_ratio, ensure_contrast, best_text_on, is_valid_color)
from .core.constants import HOME, SETTINGS
from .core.filters import (
    FILTERS,
    ColorFilter,
    ColorFilterSettings,
    apply_color_filter,
    register_filter,
)
from .core.fonts import FontChoice, make_font
from .core.prefs import Pref, Prefs, ScopedPrefs
from .core.themes import THEMES, Theme, register_theme, export_theme_pack, import_theme_pack, save_theme_pack, load_theme_directory
from .core.utils import shortcut_text
from .shell import AppContext, AppShell
from .chrome.drawer import Drawer
from .shell.tfcc_shell import TFCCShell
from .widgets.tfcc_cards import CardList, RecentBar, RecentsPanel, SquircleCombo
from .app import get_prefs, get_ui, make_shell, run, run_widget
from rashell.core.compat import adopt_main_window
from .testing import make_test_shell, reset_runtime, settle
from .settings.fields import (Button, Choice, Color, Field, Info, Keybinding, List, Number, Password, PathField, Slider, Text, Toggle)
from .settings.page import SettingsPage
from .style.tokens import make_palette
from .style.ui_style import UIStyle
from rashell.theming.motion import Motion, SmoothHoverMixin
from .widgets.delegates import WrapDelegate
from rashell.widgets.vrie import (VRIEViewer, VRIESidePanel, VRIEWorkspace,
    markdown_to_html)
from .widgets.font_picker import FontPickerDialog
from .widgets.flow import FlowLayout
from .widgets.hover_button import HoverButton
from .widgets.icons import IconButton, register_icon
from .widgets.nav import SectionedNav
from .widgets.select import DropDown, OptionPopup, OptionRow, SelectTrigger
from .widgets.stepper import Stepper

# Design systems are first-party modules and import errors are intentionally visible.
from .design_systems import (
    MaterialCard, CardVariant, MaterialChip, ChipVariant,
    MaterialBottomSheet, SheetType, MaterialNavigationRail, NavigationItem,
    MaterialButton, ButtonVariant, ButtonSize, MaterialTextField, TextFieldVariant,
    MaterialSwitch, MaterialBadge, MaterialProgressRing, MaterialSegmentedControl,
    MaterialEmptyState, MaterialDataTable, MaterialInfoBar, MaterialCheckbox, MaterialListItem, MaterialDialog,
    FluentCard, FluentAcrylicEffect, AcrylicWidget, AcrylicType,
    FluentDepthEffect, DepthCard, DepthLevel, FluentButton,
    FluentRevealFocus, RevealFocusWrapper, AnimationManager,
    FluentSwitch, FluentBadge, FluentProgressRing, FluentSegmentedControl,
    FluentEmptyState, FluentDataTable, FluentInfoBar, FluentCheckbox, FluentListItem, FluentDialog,
    FluentTextField, FluentNavigationView, FluentCommandBar,
    Easing, Transition, DesignSystem,
)
from .design_systems.shared import (
    DesignToken, DesignTokenRegistry, create_fluent_tokens, create_material_tokens,
    BadgeTone, DataTable, EmptyState, InfoBar, ProgressRing, SegmentedControl,
    StatusBadge, SwitchControl, ThemeReactive, CheckboxControl, ListItem, ThemedDialog,
)
from rashell.platform.native import Capabilities, capabilities, override_capabilities, apply_backdrop
from .accessibility import set_accessible, set_focus_ring
from .i18n import install_catalog, set_locale_direction, tr
from .core.prefs import PrefError, PrefValidationError
from .core.events import EventBus
from .services import (
    ActionInfo, ActionRegistry, ShortcutManager, CommandPalette, LogEntry, LogModel,
    LogViewer, QtLogHandler, Notification, NotificationCenter, Toast, PluginManager,
    PluginResult, ConfigProfileManager, ProfileError, ThemeEditorDialog, TrayService,
)
from .core.tokens import Tokens


# Optional component widgets (drop-in PySide6 components)
from rashell.shell.traffic_lights import TrafficLights
from rashell.shell.widget_shell import WidgetShell
from rashell.widgets.tool_tips import install_hover_tips, tip, set_tip_mode
from rashell.widgets.rounded_list import (
    CardItemDelegate,
    RoundedListView,
    RoundedItemDelegate,
)
from rashell.widgets.squircle_select import SquircleSelect, SquirclePopup, ThemeManager as SquircleThemeManager
from rashell.widgets.faucet import CodeBlock
from rashell.widgets.triad import CodeBlock as TriadCodeBlock
from rashell.widgets.pill_scrollbar import PillScrollBar

__all__ = [
    "FILTERS",
    "Button", "Color", "Info", "Keybinding", "List", "Password", "PathField",
    # app + entry points
    "HOME",
    "SETTINGS",
    "THEMES",
    "AppContext",
    "Capabilities",
    "AppShell",
    "TFCCShell",
    "CardList",
    "CardItemDelegate",
    "RecentBar",
    "RecentsPanel",
    "SquircleCombo",
    "EventBus",
    "Choice",
    "ColorFilter",
    "ColorFilterSettings",
    "Drawer",
    "DropDown",
    # settings fields
    "Field",
    "FontChoice",
    "FontPickerDialog",
    "FlowLayout",
    "HoverButton",
    "IconButton",
    "Number",
    "OptionPopup",
    "OptionRow",
    "Pref",
    # prefs + style
    "Prefs",
    "PrefError",
    "PrefValidationError",
    "Tokens",
    "ScopedPrefs",
    "SelectTrigger",
    "SettingsPage",
    "Slider",
    # widgets
    "Stepper",
    "Text",
    # themes, filters, fonts
    "Theme",
    "Toggle",
    "UIStyle",
    "Motion",
    "SmoothHoverMixin",
    "WrapDelegate",
    "SectionedNav",
    "__version__",
    # Design systems
    "MaterialCard", "CardVariant",
    "MaterialChip", "ChipVariant",
    "MaterialBottomSheet", "SheetType",
    "MaterialNavigationRail", "NavigationItem",
    "MaterialButton", "ButtonVariant", "ButtonSize",
    "MaterialTextField", "TextFieldVariant",
    "MaterialSwitch", "MaterialBadge", "MaterialProgressRing", "MaterialSegmentedControl",
    "MaterialEmptyState", "MaterialDataTable", "MaterialInfoBar", "MaterialCheckbox", "MaterialListItem", "MaterialDialog",
    "FluentCard", "FluentAcrylicEffect", "AcrylicWidget", "AcrylicType",
    "FluentDepthEffect", "DepthCard", "DepthLevel",
    "FluentButton",
    "FluentRevealFocus", "RevealFocusWrapper",
    "FluentSwitch", "FluentBadge", "FluentProgressRing", "FluentSegmentedControl",
    "FluentEmptyState", "FluentDataTable", "FluentInfoBar", "FluentCheckbox", "FluentListItem", "FluentDialog",
    "FluentTextField", "FluentNavigationView", "FluentCommandBar",
    "AnimationManager",
    "Easing",
    "Transition",
    "DesignSystem",
    "DesignToken",
    "DesignTokenRegistry",
    "create_fluent_tokens",
    "create_material_tokens",
    "BadgeTone", "DataTable", "EmptyState", "InfoBar", "ProgressRing",
    "SegmentedControl", "StatusBadge", "SwitchControl", "ThemeReactive", "CheckboxControl", "ListItem", "ThemedDialog",
    "ActionInfo", "ActionRegistry", "ShortcutManager", "CommandPalette",
    "LogEntry", "LogModel", "LogViewer", "QtLogHandler",
    "Notification", "NotificationCenter", "Toast", "PluginManager", "PluginResult",
    "ConfigProfileManager", "ProfileError", "ThemeEditorDialog", "TrayService",
    "adopt_main_window",
    "apply_backdrop",
    "best_text_on",
    "contrast_ratio",
    "ensure_contrast",
    "is_valid_color",
    "set_accessible",
    "set_focus_ring",
    "tr",
    "install_catalog",
    "set_locale_direction",
    "capabilities",
    "override_capabilities",
    "apply_color_filter",
    # helpers
    "blend",
    "css_color",
    "get_prefs",
    "get_ui",
    "make_font",
    "make_palette",
    "make_shell",
    "register_filter",
    "register_icon",
    "register_theme",
    "export_theme_pack",
    "import_theme_pack",
    "save_theme_pack",
    "load_theme_directory",
    "run",
    "run_widget",
    "shortcut_text",
    "TrafficLights",
    "WidgetShell", "install_hover_tips", "tip", "set_tip_mode",
    "VRIEViewer", "VRIESidePanel", "VRIEWorkspace",
    "markdown_to_html",
    "PillScrollBar",
]
