"""Shared model capability contract for routing and capability discovery."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


MODEL_CAPABILITIES = frozenset({
    "text", "vision", "audio-in", "audio-out", "video",
    "image-gen", "embeddings", "tool-use",
})
_CAPABILITY_ALIASES = {
    "chat": "text",
    "image": "vision",
    "embed": "embeddings",
    "embedding": "embeddings",
    "audio_in": "audio-in",
    "audio_out": "audio-out",
    "image_gen": "image-gen",
    "tool_use": "tool-use",
}


def _profile_config(profile: Any) -> Mapping[str, Any]:
    if not isinstance(profile, Mapping):
        return {}
    config = profile.get("config")
    return config if isinstance(config, Mapping) else profile


def declared_model_capabilities(profile: Any) -> frozenset[str]:
    """Return canonical capabilities explicitly declared by a model profile.

    Text is inherent in the current chat backend contract. Legacy
    ``supports_images`` and ``embedding_model`` declarations are normalized
    so existing profiles remain compatible with the richer capability schema.
    """
    config = _profile_config(profile)
    declared = config.get("capabilities")
    values = declared.keys() if isinstance(declared, Mapping) else declared
    capabilities = {"text"}
    if isinstance(values, (list, tuple, set, frozenset)):
        for value in values:
            key = str(value).strip().lower().replace("_", "-")
            key = _CAPABILITY_ALIASES.get(key, key)
            if (key in MODEL_CAPABILITIES
                    and (not isinstance(declared, Mapping)
                         or declared.get(value) is True)):
                capabilities.add(key)
    if config.get("supports_images") is True:
        capabilities.add("vision")
    if config.get("embedding_model"):
        capabilities.add("embeddings")
    return frozenset(capabilities)


def model_context_length(profile: Any) -> int | None:
    """Return a positive configured context length, if present."""
    value = _profile_config(profile).get("context_length")
    try:
        length = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return length if length > 0 else None


def model_supports(profile: Any, capability: str) -> bool:
    """Check a canonical or legacy capability name against a model profile.

    Text is inherent in every current chat backend; other modalities must be
    advertised in ``capabilities`` or by a supported legacy config field.
    """
    key = str(capability).strip().lower().replace("_", "-")
    key = _CAPABILITY_ALIASES.get(key, key)
    if key not in MODEL_CAPABILITIES:
        return False
    return key in declared_model_capabilities(profile)

