"""Public preference and configuration-profile persistence interfaces."""
from rashell.core.prefs import Pref, Prefs, ScopedPrefs
from rashell.services.profiles import ConfigProfileManager, ProfileError

__all__ = ["ConfigProfileManager", "Pref", "Prefs", "ProfileError", "ScopedPrefs"]
