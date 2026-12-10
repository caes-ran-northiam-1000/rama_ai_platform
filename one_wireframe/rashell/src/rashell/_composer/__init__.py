"""Reusable PySide6 composer for app shells.

    from composer import Composer, SlashCommand, DARK
"""
from .attachments import Attachment, AttachmentStrip
from .changes_bar import ChangesBar
from .composer import Composer, DEFAULT_MODES
from .primitives import Chip, IconButton, SendButton, Spinner
from .prompt_edit import PromptEdit
from .slash import SlashCommand, SlashPopup
from .theme import DARK, LIGHT, Theme, current_theme, set_current_theme

__all__ = [
    "Composer", "DEFAULT_MODES", "ChangesBar", "PromptEdit", "Chip",
    "IconButton", "SendButton", "Spinner", "SlashCommand", "SlashPopup",
    "Attachment", "AttachmentStrip", "Theme", "LIGHT", "DARK",
    "current_theme", "set_current_theme",
]
