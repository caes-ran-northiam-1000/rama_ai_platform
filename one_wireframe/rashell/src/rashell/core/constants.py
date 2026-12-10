"""Sizes, limits and chrome metrics (logical, i.e. unzoomed, pixels)."""

from __future__ import annotations

import sys

BASE_POINT_SIZE = 10.0  # Qt points; widget/layout metrics below are Qt logical pixels
ZOOM_MIN, ZOOM_MAX = 0.5, 2.0
DRAWER_MIN, DRAWER_MAX, DRAWER_DEFAULT = 180, 560, 220   # logical (unzoomed) px
SIDE_PANEL_MIN, SIDE_PANEL_MAX, SIDE_PANEL_DEFAULT = 200, 2000, 280
FIELD_WIDTH = 360
SETTINGS_COLUMN_WIDTH = 640
MIN_WINDOW = (720, 480)                                  # logical (unzoomed) px
HOME, SETTINGS = "main", "settings"
UNLIMITED = 16777215  # QWIDGETSIZE_MAX

# Window chrome (pixels at 100% zoom)
TITLEBAR_HEIGHT = 52   # workspace rail row under the native title bar
RAIL_WIDTH = 60        # left icon rail
EDGE = 10              # inset of the framed panel from the window edge
ICON_BUTTON = 40       # rail / title bar icon button
ICON_SIZE = 22         # glyph inside the button
PANEL_RADIUS = 12      # rounded corner of the main panel
MAC_LIGHTS_INSET = 82  # room for the macOS traffic lights (native, so NOT zoomed)

# Translucency (0-255). Only used where TRANSLUCENT_OK is True.
TRANSLUCENT_OK = sys.platform == "darwin"
CHROME_ALPHA = 252     # title bar, rail and edge
DRAWER_ALPHA = 254

# Theme picker
VISIBLE_THEMES = 6
THEME_COLUMNS = 3
GRID_GAP = 12
THEME_CARD_W, THEME_CARD_H = 170, 110

# V4 foundation contracts. Metrics are logical pixels unless noted.
PREFS_SCHEMA = 5
BACKDROP_CHROME_ALPHA = 238
BACKDROP_DRAWER_ALPHA = 246
