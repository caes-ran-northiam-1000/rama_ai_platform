"""Shared model capability contract for routing and capability discovery."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


MODEL_CAPABILITIES = frozenset({"chat", "embed", "image"})


def model_supports(profile: Any, capability: str) -> bool:
    """Read an explicitly declared model capability from a profile/config.

    Text chat is the only implicit capability: all registered chat backends
    implement it. Embedding and image input require affirmative configuration.
    """
    key = str(capability).strip().lower()
    if key not in MODEL_CAPABILITIES:
        return False
    if key == "chat":
        return True
    if not isinstance(profile, Mapping):
        return False
    config = profile.get("config")
    config = config if isinstance(config, Mapping) else profile
    if key == "embed":
        return bool(config.get("embedding_model"))
    return config.get("supports_images") is True

