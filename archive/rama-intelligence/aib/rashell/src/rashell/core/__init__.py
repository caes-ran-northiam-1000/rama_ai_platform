"""Qt-light core foundations."""
from rashell.core.events import EventBus
from rashell.core.themes import THEMES
from rashell.core.builtin_themes import register_builtin_themes

register_builtin_themes()
__all__ = ["EventBus", "THEMES"]
