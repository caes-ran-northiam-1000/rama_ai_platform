"""V5 document parsing — typed normalized representation + provenance.

WP-14 (Phase 2 blueprint §7): wraps the existing ``rama_server.rag.parsers``
extraction pipeline (which already sandboxes PDF/DOCX/EPUB/XLSX parsing in a
child process) and converts its section output into a versioned, typed
normalized document: structured blocks with locators plus a provenance
record (source id, content/output hashes, parser identity/version, extraction
status, warnings).

The V4 ingest path is untouched — this is an additive adapter layer.
"""
from __future__ import annotations

from .models import (
    SCHEMA_VERSION,
    Block,
    BlockType,
    ExtractionStatus,
    Locator,
    NormalizedDocument,
    ParserInfo,
    ProvenanceRecord,
)
from .normalize import (
    PARSER_NAME,
    PARSER_VERSION,
    normalize_file,
    normalize_sections,
    try_normalize_file,
)
from .store import ProvenanceStore
from .structure import sections_to_blocks

__all__ = [
    "SCHEMA_VERSION",
    "Block",
    "BlockType",
    "ExtractionStatus",
    "Locator",
    "NormalizedDocument",
    "ParserInfo",
    "ProvenanceRecord",
    "ProvenanceStore",
    "PARSER_NAME",
    "PARSER_VERSION",
    "normalize_file",
    "normalize_sections",
    "try_normalize_file",
    "sections_to_blocks",
]
