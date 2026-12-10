"""Backward-compatible import path; the implementation lives in ``window.py``."""
from rama_launchpad_core.ui.window import *  # noqa: F401,F403
from rama_launchpad_core.ui.window import APPS, Launchpad, main, build_registry  # noqa: F401
from rama_launchpad_core.ui.environment import ROOT  # noqa: F401
