"""The 20 built-in themes, as plain data."""

from __future__ import annotations

from .themes import Theme, register_theme

# >>> Add your own themes by calling register_theme() from your app, or ship a
# theme pack that does. The first six are shown by default; the rest appear
# under "View more".
BUILTIN_THEMES: tuple[Theme, ...] = (
    # -- the originals ------------------------------------------------------
    Theme("midnight", "Midnight", "dark", {
        "window": "#0f1117", "sidebar": "#0b0d12", "card": "#171a22", "border": "#262b36",
        "text": "#e6e8ee", "muted": "#8a92a6", "accent": "#6c8cff"}),
    Theme("graphite", "Graphite", "dark", {
        "window": "#1c1c1e", "sidebar": "#151516", "card": "#262629", "border": "#3a3a3e",
        "text": "#f2f2f3", "muted": "#9a9aa0", "accent": "#ff9f43"}),
    Theme("forest", "Forest", "dark", {
        "window": "#0f1714", "sidebar": "#0b110f", "card": "#16211d", "border": "#24352e",
        "text": "#e4efe9", "muted": "#86a094", "accent": "#4cc38a"}),
    Theme("daylight", "Daylight", "light", {
        "window": "#f7f8fa", "sidebar": "#eceef2", "card": "#ffffff", "border": "#d9dce3",
        "text": "#1b1f29", "muted": "#6b7280", "accent": "#3b5bdb"}),
    Theme("paper", "Paper", "light", {
        "window": "#faf7f2", "sidebar": "#f0ebe2", "card": "#fffdf9", "border": "#ded6c8",
        "text": "#2b2620", "muted": "#7a7164", "accent": "#b4531f"}),
    Theme("sky", "Sky", "light", {
        "window": "#f3f8fc", "sidebar": "#e6eff7", "card": "#ffffff", "border": "#cfdeea",
        "text": "#12263a", "muted": "#5f7a92", "accent": "#0b84d8"}),
    # -- more dark ----------------------------------------------------------
    Theme("nord", "Nord", "dark", {
        "window": "#2e3440", "sidebar": "#272c36", "card": "#3b4252", "border": "#4c566a",
        "text": "#eceff4", "muted": "#a3adc0", "accent": "#88c0d0"}),
    Theme("dracula", "Dracula", "dark", {
        "window": "#282a36", "sidebar": "#21222c", "card": "#343746", "border": "#44475a",
        "text": "#f8f8f2", "muted": "#9ea3c0", "accent": "#bd93f9"}),
    Theme("tokyo", "Tokyo Night", "dark", {
        "window": "#1a1b26", "sidebar": "#16161e", "card": "#1f2335", "border": "#2f334d",
        "text": "#c0caf5", "muted": "#7982a9", "accent": "#7aa2f7"}),
    Theme("rose", "Rosé", "dark", {
        "window": "#191724", "sidebar": "#13111d", "card": "#1f1d2e", "border": "#2a2740",
        "text": "#e0def4", "muted": "#908caa", "accent": "#ebbcba"}),
    Theme("ember", "Ember", "dark", {
        "window": "#1a1412", "sidebar": "#130e0c", "card": "#241a17", "border": "#3a2a25",
        "text": "#f3e9e4", "muted": "#a39289", "accent": "#ff6b4a"}),
    Theme("obsidian", "Obsidian", "dark", {
        "window": "#000000", "sidebar": "#0a0a0a", "card": "#121212", "border": "#262626",
        "text": "#ededed", "muted": "#8c8c8c", "accent": "#a78bfa"}),
    # -- more light ---------------------------------------------------------
    Theme("latte", "Latte", "light", {
        "window": "#eff1f5", "sidebar": "#e6e9ef", "card": "#ffffff", "border": "#ccd0da",
        "text": "#4c4f69", "muted": "#7c7f93", "accent": "#8839ef"}),
    Theme("solar", "Solar", "light", {
        "window": "#fdf6e3", "sidebar": "#eee8d5", "card": "#fffbf0", "border": "#d8d0b8",
        "text": "#4a5d64", "muted": "#7b8e91", "accent": "#268bd2"}),
    Theme("mint", "Mint", "light", {
        "window": "#f2f8f5", "sidebar": "#e3efe9", "card": "#ffffff", "border": "#c9ddd3",
        "text": "#15291f", "muted": "#5f7a6c", "accent": "#12a36a"}),
    Theme("blossom", "Blossom", "light", {
        "window": "#fdf5f7", "sidebar": "#f6e8ec", "card": "#ffffff", "border": "#ead3da",
        "text": "#2e1f25", "muted": "#86666f", "accent": "#d6457a"}),
    Theme("lavender", "Lavender", "light", {
        "window": "#f6f4fc", "sidebar": "#ebe7f7", "card": "#ffffff", "border": "#d9d3ee",
        "text": "#231e3a", "muted": "#6f6a8f", "accent": "#6d4aff"}),
    Theme("citrus", "Citrus", "light", {
        "window": "#fffdf4", "sidebar": "#f5f0d8", "card": "#fffff9", "border": "#e4dcb4",
        "text": "#2a2610", "muted": "#7a7344", "accent": "#c26a00"}),
    # -- accessibility ------------------------------------------------------
    Theme("high-contrast-dark", "High Contrast Dark", "dark", {
        "window": "#000000", "sidebar": "#000000", "card": "#050505", "border": "#ffffff",
        "text": "#ffffff", "muted": "#eeeeee", "accent": "#ffff00", "accent_text": "#000000"}),
    Theme("high-contrast-light", "High Contrast Light", "light", {
        "window": "#ffffff", "sidebar": "#ffffff", "card": "#ffffff", "border": "#000000",
        "text": "#000000", "muted": "#222222", "accent": "#0000ff", "accent_text": "#ffffff"}),
)


def register_builtin_themes() -> None:
    """Register the built-in themes (called once by `rashell.core`)."""
    for theme in BUILTIN_THEMES:
        register_theme(theme)
