"""V5 capability registry — aggregated, honest declaration of what the
platform can actually do right now (Lane-4 / Part-4).

This module does NOT re-declare capabilities: it *aggregates* live state
from the subsystems that own them —

- ``v5.gateway`` adapters / ``ModelManager`` (chat + embed; locality from
  the backend's ``is_local`` transport truth — never the provider name),
- the V4 ``ProviderRegistry`` search/fetch provider categories,
- ``v5.compute.ops.OPS`` (allowlisted tabular ops),
- ``knowledge.connectors.CATALOG`` + ``v5.intake`` source kinds,

plus a small set of DECLARED-ONLY entries for capabilities that are
specified but not implemented (rerank, transcribe, browser session).

Honesty rules:
- a capability is ``available`` only when the owning subsystem exists in
  this process;
- locality is resolved through ``backend.is_local`` / adapter ``locality``
  — transport truth, not naming heuristics;
- ``data_class_ceiling`` is derived from locality: local providers may
  see RESTRICTED data, remote/unknown providers cap at INTERNAL
  (RESTRICTED can never egress);
- per-capability ``flags`` record which V5 flag gates the owning
  surface; ``enabled`` is resolved against live settings at request time.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from collections.abc import Iterable

from ..contracts import DataClass, ProviderCapability
from ..flags import flag_enabled

SCHEMA_VERSION = "v5.capabilities/3"
log = logging.getLogger("rama.v5.capabilities")


class CapabilityKind(StrEnum):
    CHAT = "chat"
    EMBED = "embed"
    IMAGE = "image"
    DOCUMENT_IN = "document-in"
    AUDIO_IN = "audio-in"
    AUDIO_OUT = "audio-out"
    IMAGE_GEN = "image-gen"
    TOOL_USE = "tool-use"
    VIDEO = "video"
    FETCH = "fetch"
    SEARCH = "search"
    COMPUTE = "compute"
    INGEST = "ingest"
    TRANSCRIBE = "transcribe"
    RERANK = "rerank"
    SESSION = "session"


class CapabilityStatus(StrEnum):
    AVAILABLE = "available"          # implementation + runtime are ready
    UNAVAILABLE = "unavailable"      # implementation exists; dependency absent
    DECLARED_ONLY = "declared-only"  # specified, no runtime behind it


_LOCALITY = ("local", "remote", "unknown")


def _ceiling(locality: str) -> DataClass:
    """Max data class a capability may receive, derived from transport
    locality. Only provably-local execution may touch RESTRICTED data;
    remote AND unknown providers cap at INTERNAL (fail-safe)."""
    return DataClass.RESTRICTED if locality == "local" else DataClass.INTERNAL


@dataclass(frozen=True)
class CapabilitySpec:
    """One declared capability. Carries NO authority — authz/scope checks
    happen at the owning surface; ``scopes`` documents the minimum."""
    id: str
    kind: CapabilityKind
    provider: str
    version: str
    inputs: tuple[dict[str, Any], ...]
    outputs: tuple[dict[str, Any], ...]
    locality: str                     # "local" | "remote" | "unknown"
    data_class_ceiling: DataClass
    streaming: bool
    failure_modes: tuple[str, ...]
    status: CapabilityStatus
    source: str                       # owning subsystem (provenance)
    scopes: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()       # V5 flags gating the owning surface
    description: str = ""

    def __post_init__(self) -> None:
        if self.locality not in _LOCALITY:
            raise ValueError(f"bad locality {self.locality!r}")
        # ceiling must agree with locality — a remote spec can never
        # declare a RESTRICTED ceiling (that would be a lie).
        if self.locality != "local" and \
                self.data_class_ceiling is DataClass.RESTRICTED:
            raise ValueError(
                f"{self.id}: non-local capability cannot ceiling RESTRICTED")

    def to_dict(self, enabled: bool | None = None) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "provider": self.provider,
            "version": self.version,
            "status": self.status.value,
            "locality": self.locality,
            "data_class_ceiling": self.data_class_ceiling.value,
            "streaming": self.streaming,
            "inputs": [dict(i) for i in self.inputs],
            "outputs": [dict(o) for o in self.outputs],
            "failure_modes": list(self.failure_modes),
            "scopes": list(self.scopes),
            "flags": list(self.flags),
            "enabled": enabled,
            "source": self.source,
            "description": self.description,
        }


@dataclass(frozen=True)
class ProviderRegistration:
    """A runtime provider instance known to the registry (provenance for
    the capability specs it backs)."""
    name: str
    source: str
    locality: str
    capabilities: tuple[str, ...]     # spec ids this provider serves
    version: str = "1"
    meta: dict[str, Any] = field(default_factory=dict)
    health: str = "unknown"  # ready | not-probed | degraded | unavailable

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "source": self.source,
                "locality": self.locality, "version": self.version,
                "capabilities": list(self.capabilities),
                "meta": dict(self.meta), "health": self.health}


class CapabilityRegistry:
    """Aggregated capability catalog. Specs are keyed by stable id;
    re-registering an identical spec is a no-op, a conflicting one raises
    (the registry must never silently duplicate or overwrite truth)."""

    def __init__(self) -> None:
        self._specs: dict[str, CapabilitySpec] = {}
        self._providers: dict[str, ProviderRegistration] = {}

    def register_spec(self, spec: CapabilitySpec) -> CapabilitySpec:
        existing = self._specs.get(spec.id)
        if existing is not None:
            if existing == spec:
                return existing
            raise ValueError(
                f"conflicting capability registration for {spec.id!r}")
        self._specs[spec.id] = spec
        return spec

    def register_provider(self, reg: ProviderRegistration) -> ProviderRegistration:
        existing = self._providers.get(reg.name)
        if existing is not None and existing != reg:
            raise ValueError(
                f"conflicting provider registration for {reg.name!r}")
        self._providers[reg.name] = reg
        return reg

    def get(self, cap_id: str) -> CapabilitySpec:
        spec = self._specs.get(cap_id)
        if spec is None:
            raise KeyError(f"unknown capability: {cap_id}")
        return spec

    def specs(self, *, kind: CapabilityKind | None = None,
              status: CapabilityStatus | None = None,
              locality: str | None = None) -> list[CapabilitySpec]:
        out = []
        for spec in self._specs.values():
            if kind is not None and spec.kind is not kind:
                continue
            if status is not None and spec.status is not status:
                continue
            if locality is not None and spec.locality != locality:
                continue
            out.append(spec)
        return sorted(out, key=lambda s: s.id)

    def providers(self) -> list[ProviderRegistration]:
        return [self._providers[n] for n in sorted(self._providers)]

    def _enabled(self, spec: CapabilitySpec, settings: Any) -> bool | None:
        """None = no flag gate (always-on surface); else all flags on."""
        if not spec.flags:
            return None
        if settings is None:
            return None
        return all(flag_enabled(settings, f) for f in spec.flags)

    def to_dict(self, settings: Any = None) -> dict[str, Any]:
        caps = [s.to_dict(self._enabled(s, settings))
                for s in self.specs()]
        return {
            "schema_version": SCHEMA_VERSION,
            "capabilities": caps,
            "providers": [p.to_dict() for p in self.providers()],
            "counts": {
                "total": len(caps),
                "available": sum(1 for c in caps if c["status"] == "available"),
                "unavailable": sum(1 for c in caps
                                    if c["status"] == "unavailable"),
                "declared_only": sum(
                    1 for c in caps if c["status"] == "declared-only"),
            },
        }


# ------------------------------------------------------------------ helpers

def _locality_of(obj: Any) -> str:
    """Transport-truth locality for a provider-ish object.

    Order mirrors ``ProviderGateway._adapter_locality``: an explicit
    ``locality`` attribute (str or callable) wins, then ``is_local``
    (bool or callable), else "unknown" — never inferred from the name.
    """
    loc = getattr(obj, "locality", None)
    if callable(loc):
        try:
            loc = loc()
        except Exception:
            loc = None
    if loc in ("local", "remote"):
        return loc
    il = getattr(obj, "is_local", None)
    if callable(il):
        try:
            il = il()
        except Exception:
            il = None
    if il is True:
        return "local"
    if il is False:
        return "remote"
    return "unknown"


_MODEL_IO = {
    CapabilityKind.CHAT: (
        ({"name": "messages", "type": "chat-message[]", "required": True},),
        ({"name": "text", "type": "string"},)),
    CapabilityKind.EMBED: (
        ({"name": "texts", "type": "string[]", "required": True},),
        ({"name": "embeddings", "type": "float[][]"},)),
    CapabilityKind.RERANK: (
        ({"name": "query", "type": "string", "required": True},
         {"name": "documents", "type": "document[]", "required": True}),
        ({"name": "ranked", "type": "document[]"},)),
    CapabilityKind.FETCH: (
        ({"name": "uri", "type": "uri", "required": True},),
        ({"name": "content", "type": "object"},)),
    CapabilityKind.TRANSCRIBE: (
        ({"name": "audio", "type": "audio-bytes", "required": True},),
        ({"name": "transcript", "type": "string"},)),
}
_MODEL_FAILURES = {
    CapabilityKind.CHAT: ("provider_unavailable", "policy_denied",
                          "timeout", "cancelled"),
    CapabilityKind.EMBED: ("provider_unavailable", "policy_denied",
                           "timeout"),
}
_PROFILE_CAPABILITY_IO = {
    "document-in": (
        ({"name": "document", "type": "document"},),
        ({"name": "text", "type": "text"},),
    ),
    "audio-in": (
        ({"name": "audio", "type": "audio"},),
        ({"name": "transcript", "type": "text"},),
    ),
    "audio-out": (
        ({"name": "text", "type": "text"},),
        ({"name": "audio", "type": "audio"},),
    ),
    "video": (
        ({"name": "video", "type": "video"},),
        ({"name": "text", "type": "text"},),
    ),
    "image-gen": (
        ({"name": "prompt", "type": "text"},),
        ({"name": "image", "type": "image"},),
    ),
    "tool-use": (
        ({"name": "tools", "type": "tool[]"},),
        ({"name": "tool_calls", "type": "tool_call[]"},),
    ),
}
_PROVIDER_CAP_KINDS = {
    ProviderCapability.CHAT: CapabilityKind.CHAT,
    ProviderCapability.EMBED: CapabilityKind.EMBED,
    ProviderCapability.FETCH: CapabilityKind.FETCH,
    ProviderCapability.RERANK: CapabilityKind.RERANK,
    ProviderCapability.TRANSCRIBE: CapabilityKind.TRANSCRIBE,
}
# ProviderGateway supports every contract capability through typed adapters.
_GATEWAY_SERVED = {kind for kind in CapabilityKind}


def _model_capabilities(obj: Any) -> set[ProviderCapability]:
    """Honest capability set for a model provider-ish object.

    Adapters declare ``.capabilities``; a bare ``ModelManager`` does not —
    CHAT is inherent (``stream``/``complete`` exist on every backend) and
    EMBED exists only when ``manager.embedder`` is set. An adapter that
    wraps a manager (``ModelManagerGatewayAdapter``) gets the same embedder
    check — a declared EMBED with no embedder is a lie we refuse to repeat.
    """
    caps = getattr(obj, "capabilities", None)
    if caps is None:
        caps = {ProviderCapability.CHAT}
        if getattr(obj, "embedder", None) is not None:
            caps.add(ProviderCapability.EMBED)
    else:
        caps = set(caps)
    mgr = getattr(obj, "manager", None)
    if ProviderCapability.EMBED in caps and mgr is not None and \
            getattr(mgr, "embedder", None) is None:
        caps.discard(ProviderCapability.EMBED)
    return caps


def _model_profile(obj: Any) -> dict[str, Any]:
    manager = getattr(obj, "manager", obj)
    profile = getattr(manager, "profile", {})
    return profile if isinstance(profile, dict) else {}


def _model_health(obj: Any) -> str:
    """Expose cached readiness only; catalog reads never probe providers."""
    manager = getattr(obj, "manager", obj)
    status = getattr(manager, "status", None)
    if not callable(status):
        return "not-probed"
    try:
        snapshot = status()
    except Exception:
        return "unknown"
    if not isinstance(snapshot, dict):
        return "unknown"
    readiness = snapshot.get("readiness")
    if readiness == "ready" or snapshot.get("loaded") is True:
        return "ready"
    if snapshot.get("last_error"):
        return "degraded"
    return "not-probed"


# ------------------------------------------------------------- aggregators

def aggregate_model_providers(reg: CapabilityRegistry, *,
                              manager: Any = None,
                              gateway: Any = None) -> list[str]:
    """Chat/embed capabilities from the live model path.

    The gateway (when present) is the authoritative routing layer — its
    adapters carry transport-truth locality. Without a gateway the
    ``ModelManager`` itself is the provider (echo/ollama/daemon/remote
    backends all expose ``is_local``).
    """
    providers: dict[str, Any] = {}
    via_gateway = gateway is not None and getattr(gateway, "adapters", None)
    if via_gateway:
        providers.update(gateway.adapters)
        source, flags = "v5.gateway", ("v5.provider_gateway",)
    elif manager is not None:
        providers["local-daemon"] = manager
        source, flags = "v5.models", ()
    else:
        return []

    made: list[str] = []
    for name, obj in providers.items():
        locality = _locality_of(obj)
        spec_ids: list[str] = []
        for cap in sorted(_model_capabilities(obj), key=lambda c: c.value):
            kind = _PROVIDER_CAP_KINDS.get(cap)
            if kind is None:
                continue
            gateway_supports = getattr(gateway, "supports", None)
            served = (kind in _GATEWAY_SERVED and
                      (gateway_supports(name, cap)
                       if via_gateway and callable(gateway_supports)
                       else cap in {ProviderCapability.CHAT,
                                    ProviderCapability.EMBED}))
            inputs, outputs = _MODEL_IO.get(
                kind, (({"name": "input", "type": "any"},),
                       ({"name": "output", "type": "any"},)))
            spec = CapabilitySpec(
                id=f"model.{name}.{kind.value}",
                kind=kind, provider=name, version="1",
                inputs=inputs, outputs=outputs,
                locality=locality,
                data_class_ceiling=_ceiling(locality),
                streaming=(kind is CapabilityKind.CHAT),
                failure_modes=_MODEL_FAILURES.get(
                    kind, ("provider_unavailable",)),
                status=(CapabilityStatus.AVAILABLE if served
                        else CapabilityStatus.DECLARED_ONLY),
                source=source, scopes=("chat:write",),
                flags=flags,
                description=("policy-enforced model provider"
                             if via_gateway else
                             "active model backend (no gateway policy layer)"))
            reg.register_spec(spec)
            spec_ids.append(spec.id)
            made.append(spec.id)
        # Image input is advertised only from the exact profile declaration
        # used by chat routing. It never follows a provider-name heuristic.
        from ...llm.capabilities import model_adapter_supports
        if model_adapter_supports(_model_profile(obj), "vision"):
            spec = CapabilitySpec(
                id=f"model.{name}.image", kind=CapabilityKind.IMAGE,
                provider=name, version="1",
                inputs=({"name": "images", "type": "image[]",
                         "required": True},),
                outputs=({"name": "text", "type": "string"},),
                locality=locality,
                data_class_ceiling=_ceiling(locality), streaming=False,
                failure_modes=("unsupported_media", "provider_unavailable",
                               "policy_denied", "timeout"),
                status=CapabilityStatus.AVAILABLE,
                source=source, scopes=("chat:write",), flags=flags,
                description="image input explicitly declared by the model profile")
            reg.register_spec(spec)
            spec_ids.append(spec.id)
            made.append(spec.id)
        from ...llm.capabilities import (
            declared_model_capabilities, model_adapter_supports,
        )
        profile = _model_profile(obj)
        declared = declared_model_capabilities(profile)
        kind_by_capability = {
            "document-in": CapabilityKind.DOCUMENT_IN,
            "audio-in": CapabilityKind.AUDIO_IN,
            "audio-out": CapabilityKind.AUDIO_OUT,
            "video": CapabilityKind.VIDEO,
            "image-gen": CapabilityKind.IMAGE_GEN,
            "tool-use": CapabilityKind.TOOL_USE,
        }
        for capability, kind in kind_by_capability.items():
            adapter_supported = model_adapter_supports(profile, capability)
            if capability not in declared and not adapter_supported:
                continue
            available = capability == "document-in" and adapter_supported
            inputs, outputs = _PROFILE_CAPABILITY_IO[capability]
            spec = CapabilitySpec(
                id=f"model.{name}.{kind.value}", kind=kind,
                provider=name, version="1", inputs=inputs, outputs=outputs,
                locality=locality, data_class_ceiling=_ceiling(locality),
                streaming=False,
                failure_modes=(
                    ("unsupported_media", "provider_unavailable")
                    if available else ("adapter_not_integrated",)),
                status=(CapabilityStatus.AVAILABLE if available
                        else CapabilityStatus.DECLARED_ONLY),
                source=source,
                scopes=("chat:write",), flags=flags,
                description=(
                    "native PDF input routed through the selected adapter"
                    if available else
                    f"{capability} declared in the model profile; "
                    "no end-to-end route is currently registered"))
            reg.register_spec(spec)
            spec_ids.append(spec.id)
            made.append(spec.id)
        # one registration per provider, listing ALL its spec ids
        reg.register_provider(ProviderRegistration(
            name=name, source=source, locality=locality,
            capabilities=tuple(spec_ids), version="1",
            meta={"via": "gateway" if via_gateway else "manager"},
            health=_model_health(obj)))
    return made


# V4 ProviderRegistry categories → capability kinds. All V4 providers are
# network adapters (RSS/JSON-API fetchers) → remote, INTERNAL ceiling.
_V4_CATEGORY_KINDS = {
    "web_search": CapabilityKind.SEARCH,
    "news": CapabilityKind.SEARCH,
    "market_data": CapabilityKind.SEARCH,
    "fetch": CapabilityKind.FETCH,
    "archive": CapabilityKind.FETCH,
}
_V4_FAILURES = ("rate_limited", "auth_failed", "unavailable", "timeout",
                "network", "invalid_request")


def aggregate_v4_providers(reg: CapabilityRegistry, provider_registry: Any,
                           ) -> list[str]:
    """Search/fetch capabilities from a live V4 ``ProviderRegistry``.

    ``provider_registry=None`` (OWIS bundle not yet built) contributes
    nothing — the registry never invents providers that aren't registered.
    """
    if provider_registry is None:
        return []
    made: list[str] = []
    names = provider_registry.names()
    for name in names:
        try:
            prov = provider_registry.get(name)
        except Exception:
            log.exception("Skipping unavailable V4 provider registration: %s",
                          name)
            continue
        category = getattr(prov, "category", "") or "fetch"
        kind = _V4_CATEGORY_KINDS.get(category, CapabilityKind.FETCH)
        spec = CapabilitySpec(
            id=f"v4.provider.{name}",
            kind=kind, provider=name, version="1",
            inputs=({"name": "query", "type": "string", "required": True},),
            outputs=({"name": "hits", "type": "SearchHit[]"},),
            locality="remote",
            data_class_ceiling=DataClass.INTERNAL,
            streaming=False,
            failure_modes=_V4_FAILURES,
            status=CapabilityStatus.AVAILABLE,
            source="v4.providers", scopes=("knowledge:read",),
            flags=(),
            description=f"V4 {category} provider (OWIS search/fetch path)")
        reg.register_spec(spec)
        reg.register_provider(ProviderRegistration(
            name=name, source="v4.providers", locality="remote",
            capabilities=(spec.id,), version="1",
            meta={"category": category}))
        made.append(spec.id)
    return made


_COMPUTE_FAILURES = ("invalid_args", "unknown_column", "unsupported_input",
                     "unsupported_op", "limit_exceeded", "input_not_found",
                     "input_unsafe")


def aggregate_compute_ops(reg: CapabilityRegistry, ops: Any = None,
                          ) -> list[str]:
    """One COMPUTE capability per allowlisted ``v5.compute`` op.

    Ops are pure functions over confined local inputs — fully local,
    RESTRICTED-capable, synchronous (no streaming).
    """
    if ops is None:
        from ..compute.ops import OPS as ops  # lazy: keeps numpy optional
    made: list[str] = []
    for opname in sorted(ops):
        spec = CapabilitySpec(
            id=f"compute.{opname}",
            kind=CapabilityKind.COMPUTE, provider="v5.compute",
            version="1",
            inputs=({"name": "inputs", "type": "table-file[]",
                     "required": True},),
            outputs=({"name": "result", "type": "ComputeResult"},
                     {"name": "manifest", "type": "provenance-manifest"}),
            locality="local",
            data_class_ceiling=DataClass.RESTRICTED,
            streaming=False,
            failure_modes=_COMPUTE_FAILURES,
            status=CapabilityStatus.AVAILABLE,
            source="v5.compute", scopes=("knowledge:read", "knowledge:write"),
            flags=("v5.data_compute",),
            description=f"allowlisted compute op '{opname}'")
        reg.register_spec(spec)
        made.append(spec.id)
    reg.register_provider(ProviderRegistration(
        name="v5.compute", source="v5.compute", locality="local",
        capabilities=tuple(made), version="1", health="ready"))
    return made


_CONNECTOR_KINDS = {
    "filesystem": CapabilityKind.INGEST,
    "url": CapabilityKind.INGEST,
    "api": CapabilityKind.FETCH,
}
_CONNECTOR_LOCALITY = {
    "local_folder": "local",
    "http_url": "remote",
    "webhook_out": "unknown",
}
_CONNECTOR_FAILURES = ("validation_error", "fetch_failed", "disabled",
                       "unsupported")


def aggregate_intake_connectors(reg: CapabilityRegistry,
                                catalog: Iterable[dict] | None = None,
                                ) -> list[str]:
    """Intake connector descriptors from ``knowledge.connectors.CATALOG``.

    ``status: disabled`` catalog entries (e.g. webhook_out placeholder) are
    registered as DECLARED_ONLY — visible but honestly not runnable.
    Connectors sync through the V3 ``sydney.connector_sync`` job surface,
    so they carry no V5 flag gate.
    """
    if catalog is None:
        from ...knowledge.connectors import CATALOG as catalog
    made: list[str] = []
    for entry in catalog:
        key = entry.get("key")
        if not key:
            continue
        ctype = entry.get("type") or "api"
        kind = _CONNECTOR_KINDS.get(ctype, CapabilityKind.INGEST)
        locality = _CONNECTOR_LOCALITY.get(key, "unknown")
        available = entry.get("status") == "available"
        spec = CapabilitySpec(
            id=f"connector.{key}",
            kind=kind, provider="knowledge.connectors",
            version="1",
            inputs=({"name": "config", "type": "object", "required": True},),
            outputs=({"name": "documents", "type": "document[]"},),
            locality=locality,
            data_class_ceiling=_ceiling(locality),
            streaming=False,
            failure_modes=_CONNECTOR_FAILURES,
            status=(CapabilityStatus.AVAILABLE if available
                    else CapabilityStatus.DECLARED_ONLY),
            source="v5.intake", scopes=("knowledge:read", "knowledge:write"),
            flags=(),
            description=(entry.get("description") or "")[:300])
        reg.register_spec(spec)
        made.append(spec.id)
    reg.register_provider(ProviderRegistration(
        name="knowledge.connectors", source="v5.intake",
        locality="mixed", capabilities=tuple(made), version="1"))
    return made


_INTAKE_SOURCES = (
    # (kind, CapabilityKind, locality, status, description)
    ("url", CapabilityKind.FETCH, "remote", CapabilityStatus.AVAILABLE,
     "register + browse/inspect/capture/import/index a public http(s) source"),
    ("local_doc", CapabilityKind.FETCH, "local", CapabilityStatus.AVAILABLE,
     "register + browse/inspect/capture/import/index a confined local file"),
    ("api", CapabilityKind.FETCH, "unknown", CapabilityStatus.DECLARED_ONLY,
     "api sources register but have no fetch contract — content ops "
     "return 'unsupported'"),
)
_INTAKE_FAILURES = ("validation_error", "fetch_failed", "unsupported",
                    "source_not_found", "unsupported_kind")


def aggregate_intake_sources(reg: CapabilityRegistry) -> list[str]:
    """V5 source-intake kinds (``v5.intake`` service): url / local_doc /
    api. The ``api`` kind is honestly DECLARED_ONLY — it registers but has
    no fetch contract."""
    made: list[str] = []
    for kind_name, kind, locality, status, desc in _INTAKE_SOURCES:
        spec = CapabilitySpec(
            id=f"intake.source.{kind_name}",
            kind=kind, provider="v5.intake", version="1",
            inputs=({"name": "uri", "type": "string", "required": True},),
            outputs=({"name": "source", "type": "intake-source"},
                     {"name": "snapshot", "type": "snapshot", "required": False}),
            locality=locality,
            data_class_ceiling=_ceiling(locality),
            streaming=False,
            failure_modes=_INTAKE_FAILURES,
            status=status,
            source="v5.intake", scopes=("knowledge:read", "knowledge:write"),
            flags=("v5.source_intake",),
            description=desc)
        reg.register_spec(spec)
        made.append(spec.id)
    reg.register_provider(ProviderRegistration(
        name="v5.intake", source="v5.intake", locality="mixed",
        capabilities=tuple(made), version="1"))
    return made


def aggregate_media_providers(reg: CapabilityRegistry) -> list[str]:
    """Report local OCR, transcription, and video decoding from live engines."""
    from ..media import (MAX_AUDIO_SECONDS, MAX_UPLOAD_BYTES,
                         MAX_VIDEO_SECONDS, VIDEO_FRAME_COUNT,
                         _EXT_AUDIO, _EXT_OCR, _EXT_VIDEO, _engine_status)

    engines = _engine_status()
    definitions = (
        ("media.local.ocr", CapabilityKind.IMAGE, "local-tesseract",
         "ocr", {"name": "image", "type": "image", "required": True,
                 "max_bytes": MAX_UPLOAD_BYTES,
                 "formats": sorted(_EXT_OCR)},
         {"name": "text", "type": "string"}, "tesseract"),
        ("provider.transcribe", CapabilityKind.TRANSCRIBE,
         "local-whisper", "stt",
         {"name": "audio", "type": "audio", "required": True,
          "max_bytes": MAX_UPLOAD_BYTES,
          "max_duration_seconds": MAX_AUDIO_SECONDS,
          "formats": sorted(_EXT_AUDIO)},
         {"name": "transcript", "type": "string"}, "whisper.cpp"),
        ("media.local.video-frames", CapabilityKind.VIDEO,
         "local-ffmpeg", "video_frames",
         {"name": "video", "type": "video", "required": True,
          "max_bytes": MAX_UPLOAD_BYTES,
          "max_duration_seconds": MAX_VIDEO_SECONDS,
          "max_frames": VIDEO_FRAME_COUNT,
          "formats": sorted(_EXT_VIDEO)},
         {"name": "frames", "type": "image[]"},
         "ffmpeg + ffprobe"),
    )
    made: list[str] = []
    for cap_id, kind, provider, engine_key, input_spec, output_spec, engine in definitions:
        ready = bool(engines.get(engine_key))
        if engine_key == "ocr":
            source_name = "tesseract"
        elif engine_key == "stt":
            source_name = "whisper.cpp + ffmpeg + configured model"
        else:
            source_name = "ffmpeg + ffprobe"
        spec = CapabilitySpec(
            id=cap_id, kind=kind, provider=provider, version="1",
            inputs=(input_spec,), outputs=(output_spec,),
            locality="local", data_class_ceiling=DataClass.RESTRICTED,
            streaming=False,
            failure_modes=("unsupported_media", "provider_unavailable",
                           "timeout", "invalid_request"),
            status=(CapabilityStatus.AVAILABLE if ready
                    else CapabilityStatus.UNAVAILABLE),
            source="v5.media", scopes=("chat:write",),
            description=f"local {source_name} media processing")
        reg.register_spec(spec)
        reg.register_provider(ProviderRegistration(
            name=provider, source="v5.media", locality="local",
            capabilities=(cap_id,), health="ready" if ready else "unavailable",
            meta={"engine": engine}))
        made.append(cap_id)
    return made


# ------------------------------------------------------- declared-only set
# Capabilities that exist in contracts/flags but have NO runtime behind
# them. Runtime media capabilities are aggregated separately above.

def register_declared_only(reg: CapabilityRegistry) -> list[str]:
    specs = [
        CapabilitySpec(
            id="provider.rerank", kind=CapabilityKind.RERANK,
            provider="unassigned", version="1",
            inputs=({"name": "query", "type": "string", "required": True},
                    {"name": "documents", "type": "document[]",
                     "required": True}),
            outputs=({"name": "ranked", "type": "document[]"},),
            locality="unknown", data_class_ceiling=DataClass.INTERNAL,
            streaming=False, failure_modes=("not_implemented",),
            status=CapabilityStatus.DECLARED_ONLY, source="v5.contracts",
            description="ProviderCapability.RERANK exists in the contract "
                        "enum; no rerank provider is registered with the "
                        "V5 gateway (v4 sydney_reranker is a separate "
                        "Sydney-path component, not a gateway capability)."),
        CapabilitySpec(
            id="session.browser", kind=CapabilityKind.SESSION,
            provider="unassigned", version="1",
            inputs=({"name": "url", "type": "string", "required": True},),
            outputs=({"name": "session", "type": "browser-session"},),
            locality="unknown", data_class_ceiling=DataClass.INTERNAL,
            streaming=False,
            failure_modes=("not_implemented", "flag_off"),
            status=CapabilityStatus.DECLARED_ONLY, source="v5.flags",
            flags=("v5.browser_session",),
            description="v5.browser_session flag exists (Phase-2 spike); "
                        "no browser-session service is implemented."),
    ]
    for spec in specs:
        reg.register_spec(spec)
    return [s.id for s in specs]


# ------------------------------------------------------------------ build

def build_capability_registry(*, manager: Any = None, gateway: Any = None,
                              v4_provider_registry: Any = None,
                              ) -> CapabilityRegistry:
    """Aggregate every live capability source into one registry.

    Never raises for a missing subsystem — absent inputs contribute
    nothing (the catalog stays honest about what exists).
    """
    reg = CapabilityRegistry()
    aggregate_model_providers(reg, manager=manager, gateway=gateway)
    aggregate_v4_providers(reg, v4_provider_registry)
    aggregate_compute_ops(reg)
    aggregate_intake_connectors(reg)
    aggregate_intake_sources(reg)
    aggregate_media_providers(reg)
    register_declared_only(reg)
    return reg
