"""Design token system for theming and consistency.

Provides a way to define and use design tokens (colors, spacing,
typography, etc.) that can be shared across design systems.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass


class TokenType(Enum):
    """Types of design tokens."""

    COLOR = "color"
    SPACING = "spacing"
    TYPOGRAPHY = "typography"
    RADIUS = "radius"
    SHADOW = "shadow"
    DURATION = "duration"
    EASING = "easing"


@dataclass(frozen=True)
class DesignToken:
    """A single design token with metadata."""

    key: str
    value: str | float | int
    token_type: TokenType
    description: str = ""
    reference: str = ""  # Reference to original design spec


@dataclass
class DesignSystem:
    """A complete design system with tokens and configuration."""

    name: str
    tokens: dict[str, DesignToken] = field(default_factory=dict)
    base_font_size: float = 16.0
    base_spacing: float = 8.0
    border_radius: float = 8.0

    def get_token(self, key: str) -> DesignToken | None:
        """Get a token by key."""
        return self.tokens.get(key)

    def set_token(self, token: DesignToken) -> None:
        """Set a token."""
        self.tokens[token.key] = token

    def get_color(self, key: str, default: str = "#000000") -> str:
        """Get a color token value."""
        token = self.get_token(key)
        if token and isinstance(token.value, str):
            return token.value
        return default

    def get_spacing(self, key: str, default: float = 0.0) -> float:
        """Get a spacing token value."""
        token = self.get_token(key)
        if token and isinstance(token.value, (int, float)):
            return float(token.value)
        return default

    def compute_spacing(self, multiplier: float) -> float:
        """Compute spacing based on base spacing."""
        return self.base_spacing * multiplier


class DesignTokenRegistry:
    """An application-owned registry for design-system token profiles."""

    def __init__(self) -> None:
        self._systems: dict[str, DesignSystem] = {}
        self._active_system: str | None = None

    def register_system(self, system: DesignSystem) -> None:
        """Register a design system."""
        self._systems[system.name] = system

    def get_system(self, name: str) -> DesignSystem | None:
        """Get a design system by name."""
        return self._systems.get(name)

    def set_active(self, name: str) -> None:
        """Set the active design system."""
        if name in self._systems:
            self._active_system = name

    def get_active(self) -> DesignSystem | None:
        """Get the active design system."""
        if self._active_system:
            return self._systems.get(self._active_system)
        return None

    def list_systems(self) -> list[str]:
        """List all registered design systems."""
        return list(self._systems.keys())



def create_material_tokens() -> DesignSystem:
    """Create Material Design 3 design tokens."""
    system = DesignSystem(
        name="material3",
        base_font_size=14.0,
        base_spacing=8.0,
        border_radius=12.0,
    )

    # Color tokens
    colors = [
        DesignToken("primary", "#6750A4", TokenType.COLOR, "Primary color"),
        DesignToken("on_primary", "#FFFFFF", TokenType.COLOR, "Text on primary"),
        DesignToken("primary_container", "#EADDFF", TokenType.COLOR, "Primary container"),
        DesignToken("on_primary_container", "#21005D", TokenType.COLOR, "Text on primary container"),
        DesignToken("secondary", "#625B71", TokenType.COLOR, "Secondary color"),
        DesignToken("tertiary", "#7D5260", TokenType.COLOR, "Tertiary color"),
        DesignToken("error", "#B3261E", TokenType.COLOR, "Error color"),
        DesignToken("surface", "#FFFBFE", TokenType.COLOR, "Surface color"),
        DesignToken("outline", "#79747E", TokenType.COLOR, "Outline color"),
    ]

    # Spacing tokens
    spacing = [
        DesignToken("spacing_xs", 4.0, TokenType.SPACING, "Extra small spacing"),
        DesignToken("spacing_sm", 8.0, TokenType.SPACING, "Small spacing"),
        DesignToken("spacing_md", 16.0, TokenType.SPACING, "Medium spacing"),
        DesignToken("spacing_lg", 24.0, TokenType.SPACING, "Large spacing"),
        DesignToken("spacing_xl", 32.0, TokenType.SPACING, "Extra large spacing"),
    ]

    # Typography tokens
    typography = [
        DesignToken("font_display", 57.0, TokenType.TYPOGRAPHY, "Display font size"),
        DesignToken("font_headline", 32.0, TokenType.TYPOGRAPHY, "Headline font size"),
        DesignToken("font_title", 22.0, TokenType.TYPOGRAPHY, "Title font size"),
        DesignToken("font_body", 16.0, TokenType.TYPOGRAPHY, "Body font size"),
        DesignToken("font_label", 14.0, TokenType.TYPOGRAPHY, "Label font size"),
    ]

    for token in colors + spacing + typography:
        system.set_token(token)

    return system


def create_fluent_tokens() -> DesignSystem:
    """Create Fluent Design tokens."""
    system = DesignSystem(
        name="fluent",
        base_font_size=14.0,
        base_spacing=4.0,
        border_radius=4.0,
    )

    # Color tokens
    colors = [
        DesignToken("primary", "#0078D4", TokenType.COLOR, "Primary blue"),
        DesignToken("primary_light", "#60CDFF", TokenType.COLOR, "Light primary"),
        DesignToken("primary_dark", "#004578", TokenType.COLOR, "Dark primary"),
        DesignToken("accent", "#8E8CD8", TokenType.COLOR, "Accent purple"),
        DesignToken("neutral", "#737373", TokenType.COLOR, "Neutral gray"),
        DesignToken("background", "#FFFFFF", TokenType.COLOR, "Background"),
        DesignToken("surface", "#F3F3F3", TokenType.COLOR, "Surface"),
        DesignToken("card", "#FFFFFF", TokenType.COLOR, "Card background"),
    ]

    # Spacing tokens (4px base grid)
    spacing = [
        DesignToken("spacing_xs", 4.0, TokenType.SPACING, "4px spacing"),
        DesignToken("spacing_sm", 8.0, TokenType.SPACING, "8px spacing"),
        DesignToken("spacing_md", 12.0, TokenType.SPACING, "12px spacing"),
        DesignToken("spacing_lg", 16.0, TokenType.SPACING, "16px spacing"),
        DesignToken("spacing_xl", 20.0, TokenType.SPACING, "20px spacing"),
        DesignToken("spacing_xxl", 24.0, TokenType.SPACING, "24px spacing"),
    ]

    # Shadow tokens (elevation)
    shadows = [
        DesignToken("shadow_xs", "0 1px 2px rgba(0,0,0,0.1)", TokenType.SHADOW, "Extra small shadow"),
        DesignToken("shadow_sm", "0 2px 4px rgba(0,0,0,0.1)", TokenType.SHADOW, "Small shadow"),
        DesignToken("shadow_md", "0 4px 8px rgba(0,0,0,0.12)", TokenType.SHADOW, "Medium shadow"),
        DesignToken("shadow_lg", "0 8px 16px rgba(0,0,0,0.14)", TokenType.SHADOW, "Large shadow"),
        DesignToken("shadow_xl", "0 12px 24px rgba(0,0,0,0.16)", TokenType.SHADOW, "Extra large shadow"),
    ]

    for token in colors + spacing + shadows:
        system.set_token(token)

    return system
