"""Canonical rich-content protocol — RG-00."""
from .extract import (
    extraction_warning_block, normalized_document_meta,
    normalized_to_blocks)
from .producer import BlockProducer
from .transform import (
    TransformError, TransformRequest, TransformResult,
    apply_transform, blocks_from_dicts, supported_operations)
from .protocol import (
    BLOCK_STATES, BLOCK_TYPES, BlockReducer, ContentBlock,
    ContentValidationError, EVENT_TYPES, MAX_BLOCK_TEXT, SCHEMA_VERSION,
    StreamEvent, adapt_legacy_event, adapt_legacy_stream, validate_event,
)

__all__ = [
    "BLOCK_STATES", "BLOCK_TYPES", "BlockProducer", "BlockReducer",
    "ContentBlock",
    "ContentValidationError", "EVENT_TYPES", "MAX_BLOCK_TEXT",
    "SCHEMA_VERSION", "StreamEvent", "adapt_legacy_event",
    "adapt_legacy_stream", "validate_event",
    "extraction_warning_block", "normalized_document_meta",
    "normalized_to_blocks",
    "TransformError", "TransformRequest", "TransformResult",
    "apply_transform", "blocks_from_dicts", "supported_operations",
]
