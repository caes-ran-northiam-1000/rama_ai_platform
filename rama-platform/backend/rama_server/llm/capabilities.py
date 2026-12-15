"""Shared model capability contract for routing and capability discovery."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


MODEL_CAPABILITIES = frozenset({
    "text", "vision", "document-in", "audio-in", "audio-out", "video",
    "image-gen", "embeddings", "tool-use", "structured-output",
})
_CAPABILITY_ALIASES = {
    "chat": "text",
    "image": "vision",
    "document": "document-in",
    "documents": "document-in",
    "embed": "embeddings",
    "embedding": "embeddings",
    "audio_in": "audio-in",
    "audio_out": "audio-out",
    "image_gen": "image-gen",
    "tool_use": "tool-use",
}
_ADAPTER_ALIASES = {
    "gguf": "llamacpp",
    "openai-compatible": "openai",
}
_ADAPTER_CAPABILITIES = {
    "echo": frozenset({"text", "embeddings"}),
    "ollama": frozenset({"text", "vision", "embeddings", "tool-use", "structured-output"}),
    "openai": frozenset({"text", "vision", "audio-in", "audio-out", "image-gen", "embeddings", "tool-use", "structured-output"}),
    "anthropic": frozenset({"text", "vision", "document-in", "tool-use", "structured-output"}),
    "gemini": frozenset({"text", "vision", "document-in", "audio-in", "audio-out", "video", "image-gen", "tool-use", "structured-output"}),
    "llamacpp": frozenset({"text", "vision", "embeddings"}),
    "llamacpp_embedding": frozenset({"embeddings"}),
    "sentence_transformers": frozenset({"embeddings"}),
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
    if config.get("supports_documents") is True:
        capabilities.add("document-in")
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


def adapter_supports(profile: Any, capability: str) -> bool:
    """Whether the configured adapter can encode the requested modality."""
    config = _profile_config(profile)
    profile_backend = profile.get("backend") if isinstance(profile, Mapping) else None
    backend = str(config.get("backend") or profile_backend or "").strip().lower()
    backend = _ADAPTER_ALIASES.get(backend, backend)
    key = str(capability).strip().lower().replace("_", "-")
    key = _CAPABILITY_ALIASES.get(key, key)
    return key in _ADAPTER_CAPABILITIES.get(backend, frozenset())


def model_adapter_supports(profile: Any, capability: str) -> bool:
    """Require model support and adapter encoding support for a modality.

    Anthropic and Gemini profiles inherit native PDF input unless the profile
    explicitly disables it, matching chat routing's backwards-compatible
    default for those adapters.
    """
    key = str(capability).strip().lower().replace("_", "-")
    key = _CAPABILITY_ALIASES.get(key, key)
    if not adapter_supports(profile, key):
        return False
    if key == "document-in":
        config = _profile_config(profile)
        declared = config.get("capabilities")
        explicitly_declined = config.get("supports_documents") is False
        if isinstance(declared, Mapping):
            explicitly_declined |= any(
                _CAPABILITY_ALIASES.get(
                    str(name).strip().lower().replace("_", "-"),
                    str(name).strip().lower().replace("_", "-")) == key
                and enabled is False
                for name, enabled in declared.items())
        return not explicitly_declined
    return model_supports(profile, key)

