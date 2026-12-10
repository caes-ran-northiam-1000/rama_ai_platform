"""V4 core domain contracts.

Port of ``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/
contracts.py`` into production-quality pydantic v2 models, plus the
canonical OWIS enums from ``docs/v4/packages/openweb_owis``.

Provenance: V4 master package (``docs/v4/packages/master_v4``),
OWIS data contracts (``docs/v4/packages/openweb_owis/04_DATA_CONTRACTS``).
"""

from .enums import (
    CONTENT_TO_FETCH_STATUS,
    ContentStatus,
    FetchStatus,
    SourceType,
    SupportType,
    ValidationStatus,
)
from .models import (
    Actor,
    ActorType,
    AgentManifest,
    Claim,
    ClaimStatus,
    DomainEvent,
    DomainObject,
    EventScope,
    EvidenceLink,
    EvidenceRelation,
    EvidenceReviewStatus,
    SourceVersion,
)

__all__ = [
    # OWIS canonical enums
    "FetchStatus",
    "ContentStatus",
    "CONTENT_TO_FETCH_STATUS",
    "SupportType",
    "ValidationStatus",
    "SourceType",
    # V4 contracts
    "Actor",
    "ActorType",
    "DomainEvent",
    "DomainObject",
    "EventScope",
    "EvidenceLink",
    "EvidenceRelation",
    "EvidenceReviewStatus",
    "AgentManifest",
    "Claim",
    "ClaimStatus",
    "SourceVersion",
]
