"""Optional application-level services; none are started implicitly."""
from .actions import ActionInfo, ActionRegistry, ShortcutManager
from .command_palette import CommandPalette
from .log_viewer import LogEntry, LogModel, LogViewer, QtLogHandler
from .notifications import Notification, NotificationCenter, Toast
from .plugins import PluginManager, PluginResult
from .profiles import ConfigProfileManager, ProfileError
from .theme_editor import ThemeEditorDialog
from .tray import TrayService

__all__ = [
    "ActionInfo", "ActionRegistry", "ShortcutManager", "CommandPalette",
    "LogEntry", "LogModel", "LogViewer", "QtLogHandler",
    "Notification", "NotificationCenter", "Toast",
    "PluginManager", "PluginResult", "ConfigProfileManager", "ProfileError",
    "ThemeEditorDialog", "TrayService",
]
