"""V5 resource resolver — `rama://` URN → typed resource + authz.

ADR-04/WP-03: URN is an identifier, never authz. Resolution is three
separate steps: parse → lookup (owning service) → authorize (scope check).
Each resource type registers an adapter; adapters return a normalized
ResourceResolution or None. Unauthorized and missing both surface as 404 —
existence is never leaked.
"""
from __future__ import annotations

from ..data_paths import store_path
import logging
from dataclasses import dataclass
from typing import Any, Callable

from .contracts import (ResourceEnvelope, ResourceRef, ResourceScope,
                        ResourceState, ResourceType, parse_urn)

log = logging.getLogger("rama.v5.resources")


class ResolutionError(Exception):
    """404-safe resolution failure — message must not leak existence."""
    def __init__(self, detail: str = "Resource not found."):
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class ResourceResolution:
    """Stable typed result.

    ``state`` is LIFECYCLE existence (ACTIVE = resource exists), NOT content
    readiness — a document still 'processing' or 'failed' resolves ACTIVE.
    ``source_status`` carries the adapter's raw status verbatim so consumers
    can distinguish ready/processing/failed themselves; they must NOT treat
    ACTIVE as proof the content is usable.
    """
    ref: ResourceRef
    state: ResourceState
    envelope: ResourceEnvelope | None = None
    adapter: str = ""
    source_status: str | None = None


# Adapter signature: (request, resource_id, principal) -> dict|None
# The adapter performs the service-level lookup; authz is applied by the
# resolver via the returned record's owner/visibility fields.
AdapterFn = Callable[[Any, str, Any], dict | None]


@dataclass(frozen=True)
class TypeAdapter:
    type: ResourceType
    resolve: AdapterFn
    supports_version: bool = False   # adapter resolves historical versions
    # fields on the returned record used for scope authz
    owner_field: str = "created_by"
    visibility_field: str = "visibility"
    state_field: str = "status"


_REGISTRY: dict[ResourceType, TypeAdapter] = {}


def register_adapter(adapter: TypeAdapter) -> None:
    if adapter.type in _REGISTRY:
        raise ValueError(f"duplicate adapter for {adapter.type}")
    _REGISTRY[adapter.type] = adapter


def registered_types() -> list[str]:
    return sorted(t.value for t in _REGISTRY)


def _doc_adapter(request: Any, doc_id: str, principal: Any) -> dict | None:
    """Resolve `document` via KnowledgeIndex — collection-scoped authz."""
    index = getattr(request.app.state, "index", None)
    if index is None:
        return None
    doc = index.get_document(doc_id)
    if doc is None:
        return None
    col = index.get_collection(doc["collection_id"])
    if col is None:
        return {"__denied__": True}   # fail closed — no metadata, no access
    # A document is resolvable only while its owning collection is active.
    # V5IndexService.retrieval_scope() excludes archived/deleted collections;
    # direct resource resolution must enforce the same lifecycle boundary.
    # Missing status is the legacy-schema default (active); unknown explicit
    # values fail closed rather than making an inaccessible collection live.
    collection_status = str(col.get("status") or "active").strip().lower()
    if collection_status != "active":
        return {"__denied__": True}
    # REAL schema: collections.owner_id IS NULL means GLOBAL (admin-managed,
    # visible to all); non-NULL means personal to that owner. There is no
    # "scope" column — derive it, never trust a fabricated one.
    owner = col.get("owner_id")
    is_global = owner is None
    uid = getattr(principal, "user_id", None)
    if not is_global and owner != uid:
        return {"__denied__": True}   # exists but not visible → 404 upstream
    return {"document": doc, "collection": col,
            "created_by": doc.get("created_by"),
            "collection_owner": owner,
            "status": doc.get("status"),
            "visibility": "shared" if is_global else "private"}


def _collection_adapter(request: Any, col_id: str, principal: Any) -> dict | None:
    index = getattr(request.app.state, "index", None)
    if index is None:
        return None
    col = index.get_collection(col_id)
    if col is None:
        return {"__denied__": True}   # fail closed
    owner = col.get("owner_id")
    is_global = owner is None       # NULL owner = global collection
    uid = getattr(principal, "user_id", None)
    if not is_global and owner != uid:
        return {"__denied__": True}
    return {"collection": col, "created_by": owner,
            "collection_owner": owner,
            "visibility": "shared" if is_global else "private"}


def _shelf_note_adapter(request: Any, note_id: str, principal: Any) -> dict | None:
    """Resolve `shelf_note` via the WP-19 ShelfNoteService.

    owner_id NULL = GLOBAL note (shared); non-NULL = personal to that
    owner. Read scope mirrors the service: owner, admin, or global.
    """
    svc = getattr(request.app.state, "v5_shelf_note_service", None)
    if svc is None:
        from pathlib import Path
        from .shelf_notes import ShelfNoteService
        svc = ShelfNoteService(
            store_path(request.app.state.settings.data_root, "v5", "v5_shelf_notes.sqlite3"))
        request.app.state.v5_shelf_note_service = svc
    actor = {"user_id": getattr(principal, "user_id", "") or "anonymous",
             "is_admin": bool(getattr(principal, "is_admin", False))}
    try:
        note = svc.get(actor, note_id)
    except Exception:
        return {"__denied__": True}   # missing or out-of-scope → 404 upstream
    owner = note.get("owner_id")
    return {"note_id": note_id,
            "created_by": owner or "system",
            "collection_owner": owner,          # None → global/shared scope
            "visibility": "shared" if owner is None else "private",
            "status": note.get("status")}


# Registered adapters — only types with a real backing service today.
# Other ResourceTypes parse fine but resolve to 404 (unregistered) until
# their owning service lands in a later WP — honest, not fabricated.
register_adapter(TypeAdapter(ResourceType.DOCUMENT, _doc_adapter))
register_adapter(TypeAdapter(ResourceType.SHELF_NOTE, _shelf_note_adapter,
                             supports_version=False))
# NOTE: ResourceType.PROJECT intentionally NOT registered — no real
# ProjectService adapter exists yet; it resolves to 404 until WP lands one.


_KNOWN_STATES = {"active": ResourceState.ACTIVE, "ready": ResourceState.ACTIVE,
                "processing": ResourceState.ACTIVE, "failed": ResourceState.ACTIVE,
                # shelf-note lifecycle: draft/published are live content
                # (ACTIVE existence); archived maps to ARCHIVED below.
                "draft": ResourceState.ACTIVE, "published": ResourceState.ACTIVE,
                "deleted": ResourceState.DELETED, "archived": ResourceState.ARCHIVED,
                "purged": ResourceState.PURGED}


def _state_of(record: dict, adapter: TypeAdapter) -> ResourceState | None:
    """Map raw status → ResourceState. Unknown/missing status → None
    (fail closed upstream — never silently ACTIVE)."""
    raw = str(record.get(adapter.state_field) or "").lower()
    if not raw:
        return None  # missing status → fail closed (WP-03R2)
    return _KNOWN_STATES.get(raw)


def resolve(request: Any, urn: str, principal: Any,
            version: int | None = None) -> ResourceResolution:
    """Parse + lookup + authorize a rama:// URN.

    - Malformed/unknown-type URN → ResolutionError (422 upstream).
    - Unregistered type, missing resource, denied scope → ResolutionError
      (404) — indistinguishable to the caller.
    - ``version`` is accepted for forward-compat; adapters that support
      versioning honor it, others resolve current (documented per-adapter).
    """
    try:
        rtype, rid = parse_urn(urn)
    except ValueError as exc:
        raise ResolutionError(f"Invalid resource identifier: {exc}") from None

    adapter = _REGISTRY.get(rtype)
    if adapter is None:
        raise ResolutionError()  # type not yet resolvable — same 404

    try:
        record = adapter.resolve(request, rid, principal)
    except Exception:
        log.exception("resource adapter failure for %s", rtype.value)
        raise ResolutionError() from None  # adapter failure → 404-safe

    if record is None or record.get("__denied__"):
        raise ResolutionError()

    state = _state_of(record, adapter)
    if state is None:
        raise ResolutionError()  # unknown lifecycle state — fail closed
    if state in (ResourceState.DELETED, ResourceState.PURGED):
        raise ResolutionError()

    uid = getattr(principal, "user_id", "anonymous")
    # Truthful version semantics: only surface a version the adapter
    # actually resolved; otherwise report None (current identity).
    resolved_version = version if (version is not None and adapter.supports_version) else None
    # owner_id = collection owner (authority), not document creator —
    # creator is attribution, owner is authorization scope.
    ref = ResourceRef(
        type=rtype, id=rid, version=resolved_version,
        scope=ResourceScope(owner_id=(None if record.get("collection_owner") is None
                                     else str(record.get("collection_owner")
                                              or record.get("created_by") or "")),
                            visibility=(record.get("visibility")
                                        if record.get("visibility") in
                                        ("private", "workspace", "shared")
                                        else "private")))
    return ResourceResolution(ref=ref, state=state,
                              adapter=adapter.resolve.__name__,
                              source_status=record.get(adapter.state_field))
