"""Canonical OWIS enums for the V4 contracts.

Provenance: ``docs/v4/packages/openweb_owis/04_DATA_CONTRACTS/``
(``CANONICAL_WEB_SOURCE_SCHEMA.json``, ``SEARCH_RESULT_SCHEMA.json``,
``CITATION_AND_CLAIM_LINK_SCHEMA.json``) and
``08_REFERENCE_CODE/typescript/related_sources_types.ts``.

All enums are ``str`` subclasses so they serialize cleanly through
pydantic/JSON boundaries.
"""

from __future__ import annotations

from enum import Enum


class FetchStatus(str, Enum):
    """Fetch lifecycle of a source version.

    Canonical values per OWIS ``CANONICAL_WEB_SOURCE_SCHEMA.json``:
    ``metadata_only | fetched | partial | blocked | failed``.
    """

    METADATA_ONLY = "metadata_only"
    FETCHED = "fetched"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    FAILED = "failed"


class ContentStatus(str, Enum):
    """Content availability of a search result.

    Canonical values per OWIS ``SEARCH_RESULT_SCHEMA.json``:
    ``snippet_only | fetched | partial | blocked | failed``.

    ``snippet_only`` has no ``FetchStatus`` equivalent; it maps to
    ``metadata_only`` via :meth:`to_fetch_status` (and the
    ``CONTENT_TO_FETCH_STATUS`` table).
    """

    SNIPPET_ONLY = "snippet_only"
    FETCHED = "fetched"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    FAILED = "failed"

    def to_fetch_status(self) -> FetchStatus:
        """Return the equivalent :class:`FetchStatus` for this content state."""
        return CONTENT_TO_FETCH_STATUS[self]


CONTENT_TO_FETCH_STATUS: dict[ContentStatus, FetchStatus] = {
    ContentStatus.SNIPPET_ONLY: FetchStatus.METADATA_ONLY,
    ContentStatus.FETCHED: FetchStatus.FETCHED,
    ContentStatus.PARTIAL: FetchStatus.PARTIAL,
    ContentStatus.BLOCKED: FetchStatus.BLOCKED,
    ContentStatus.FAILED: FetchStatus.FAILED,
}


class SupportType(str, Enum):
    """How a piece of evidence relates to a claim.

    Canonical values per OWIS ``CITATION_AND_CLAIM_LINK_SCHEMA.json``:
    ``direct | contextual | contradictory | background``.
    """

    DIRECT = "direct"
    CONTEXTUAL = "contextual"
    CONTRADICTORY = "contradictory"
    BACKGROUND = "background"


class ValidationStatus(str, Enum):
    """Validation verdict for evidence linked to a claim.

    Canonical values per OWIS ``CITATION_AND_CLAIM_LINK_SCHEMA.json``:
    ``unvalidated | supports | partially_supports | contradicts | unsupported``.
    """

    UNVALIDATED = "unvalidated"
    SUPPORTS = "supports"
    PARTIALLY_SUPPORTS = "partially_supports"
    CONTRADICTS = "contradicts"
    UNSUPPORTED = "unsupported"


class SourceType(str, Enum):
    """Kind of source, per OWIS ``CANONICAL_WEB_SOURCE_SCHEMA.json``.

    Canonical values: ``webpage | news | feed | dataset | market_data |
    archive | scholarly | government | other``.
    """

    WEBPAGE = "webpage"
    NEWS = "news"
    FEED = "feed"
    DATASET = "dataset"
    MARKET_DATA = "market_data"
    ARCHIVE = "archive"
    SCHOLARLY = "scholarly"
    GOVERNMENT = "government"
    OTHER = "other"


__all__ = [
    "FetchStatus",
    "ContentStatus",
    "CONTENT_TO_FETCH_STATUS",
    "SupportType",
    "ValidationStatus",
    "SourceType",
]
