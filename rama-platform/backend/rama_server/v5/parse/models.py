"""V5 normalized document model (Phase 2 blueprint §7.1/§7.2).

Versioned boundary contracts — pydantic models, JSON-serializable via
``model_dump(mode="json")``. ``schema_version`` is stamped on every document
so downstream consumers (Phase 3 evidence/claim verification) can tolerate
evolution.

Design rules honored here:
- Never flatten everything into one string when structural locators exist —
  ``Block.locator`` carries page/section/offset provenance per block.
- Extraction quality is explicit — ``ExtractionStatus`` + ``warnings`` +
  ``unsupported`` on the report; we never claim "full document analyzed".
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = "v5.parse/1"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def canonical_json(data: Any) -> str:
    """Deterministic JSON for hashing (sorted keys, tight separators)."""
    import json
    return json.dumps(data, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class BlockType(str, Enum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    CODE = "code"


class ExtractionStatus(str, Enum):
    """§7.2 quality states. Names are ours; semantics follow the blueprint."""
    COMPLETE = "complete"
    PARTIAL = "partial"                # some pages/sections skipped or truncated
    TEXT_ONLY = "text_only"            # structure lost (e.g. flattened records)
    METADATA_ONLY = "metadata_only"
    UNSUPPORTED = "unsupported"        # format not handled by any parser
    ENCRYPTED = "encrypted"            # password-protected
    CORRUPTED = "corrupted"
    REJECTED_BY_POLICY = "rejected_by_policy"
    FAILED = "failed"
    AWAITING_USER_ACTION = "awaiting_user_action"


class Locator(BaseModel):
    """Source-to-output locator for one block (blueprint §7.1/§7.2)."""
    page: int | None = None            # 1-based page (pdf/epub)
    section: str | None = None         # heading path / sheet name / section title
    char_start: int | None = None      # offset within the section text
    char_end: int | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class Block(BaseModel):
    type: BlockType
    text: str
    level: int | None = None           # heading depth 1-6, list nesting, etc.
    locator: Locator = Field(default_factory=Locator)
    meta: dict[str, Any] = Field(default_factory=dict)  # record ids, questions, …
    schema_version: str = SCHEMA_VERSION


class DocumentMeta(BaseModel):
    """Document-level metadata preserved where the parser can see it."""
    title: str | None = None
    author: str | None = None
    subject: str | None = None
    creator: str | None = None
    page_count: int | None = None
    language: str | None = None
    published_at: str | None = None
    updated_at: str | None = None
    source_url: str | None = None      # origin descriptor for URL intake
    source_id: str | None = None
    filename: str | None = None
    media_type: str | None = None      # file extension / declared MIME hint


class ParserInfo(BaseModel):
    name: str                          # e.g. "rama_server.rag.parsers"
    version: str                       # PARSER_VERSION from normalize.py


class ExtractionReport(BaseModel):
    """§7.2 per-extraction record: status, warnings, coverage, limits."""
    status: ExtractionStatus
    parser: ParserInfo
    warnings: list[str] = Field(default_factory=list)
    unsupported_features: list[str] = Field(default_factory=list)
    page_count: int | None = None
    section_count: int | None = None   # parser sections consumed
    block_count: int | None = None
    limits_hit: list[str] = Field(default_factory=list)  # e.g. MAX_TEXT_CHARS
    extracted_at: datetime = Field(default_factory=_utcnow)


class ProvenanceRecord(BaseModel):
    """Persistable provenance for one normalized document (§7.2 + Phase 3
    provenance chain: source identity -> content hash -> parser -> output)."""
    source_id: str
    document_id: str | None = None     # owning store's id (sydney doc, kdoc…)
    content_hash: str | None = None    # sha256 of the RAW INPUT BYTES — None when
                                       # only parser sections are available
                                       # (normalize_sections adapter path)
    sections_hash: str | None = None   # sha256 of canonical JSON of the parser
                                       # sections — a DIFFERENT hash domain from
                                       # content_hash (parser-output fingerprint,
                                       # not a raw-content identity)
    output_hash: str                   # sha256 of canonical normalized blocks
    parser_name: str
    parser_version: str
    status: ExtractionStatus
    snapshot_version: int | None = None  # intake snapshot version, when known
    filename: str | None = None
    kind: str | None = None            # parser kind: text/pdf/docx/…
    media_type: str | None = None
    page_count: int | None = None
    block_count: int | None = None
    warnings: list[str] = Field(default_factory=list)
    extracted_at: datetime = Field(default_factory=_utcnow)
    relation: Literal["parsed_from", "normalized_from", "reprocessed_from"] = "parsed_from"
    schema_version: str = SCHEMA_VERSION


class NormalizedDocument(BaseModel):
    schema_version: str = SCHEMA_VERSION
    source_id: str
    meta: DocumentMeta = Field(default_factory=DocumentMeta)
    blocks: list[Block] = Field(default_factory=list)
    report: ExtractionReport
    provenance: ProvenanceRecord

    def plain_text(self, separator: str = "\n\n") -> str:
        return separator.join(b.text for b in self.blocks if b.text.strip())
