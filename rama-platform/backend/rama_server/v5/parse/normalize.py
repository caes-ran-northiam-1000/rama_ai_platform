"""V5 normalization entry points — wrap ``rag.parsers.parse_file`` output.

``normalize_file`` runs the REAL existing parser pipeline (text kinds
in-process, pdf/docx/epub/xlsx in the isolated worker) and converts the
sections into a :class:`NormalizedDocument` with blocks + provenance.
``try_normalize_file`` is the non-raising variant that records an honest
FAILED/ENCRYPTED extraction status instead of propagating the error.

The V4 ingest path (``rag.ingest``, ``sydney.workspace_runtime``) is not
modified — callers opt in by calling these functions.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from ...rag.index import sha256_file
from ...rag.parsers import ParseError, parse_file
from .models import (
    DocumentMeta,
    ExtractionReport,
    ExtractionStatus,
    NormalizedDocument,
    ParserInfo,
    ProvenanceRecord,
    canonical_json,
    sha256_text,
    SCHEMA_VERSION,
)
from .structure import sections_to_blocks

PARSER_NAME = "rama_server.rag.parsers"
# Bump when the *parser* output contract or our block mapping changes in a
# way that should invalidate prior provenance records.
PARSER_VERSION = "3"

_ENCRYPTED_MARKERS = ("password", "encrypted", "decrypt")


def _status_for_error(exc: BaseException) -> ExtractionStatus:
    msg = str(exc).casefold()
    if any(m in msg for m in _ENCRYPTED_MARKERS):
        return ExtractionStatus.ENCRYPTED
    return ExtractionStatus.FAILED


def _new_source_id(filename: str) -> str:
    import uuid
    stem = Path(filename).stem or "document"
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in stem)[:60]
    return f"{safe}-{uuid.uuid4().hex[:12]}"


def normalize_sections(
    sections: Iterable[Mapping[str, Any]],
    *,
    filename: str,
    kind: str,
    source_id: str | None = None,
    document_id: str | None = None,
    content_hash: str | None = None,
    snapshot_version: int | None = None,
    meta: DocumentMeta | None = None,
    status: ExtractionStatus = ExtractionStatus.COMPLETE,
    warnings: list[str] | None = None,
    extracted_at=None,
) -> NormalizedDocument:
    """Adapter core: existing ingest/parser ``sections`` -> NormalizedDocument.

    This is the WP-14 adapter — it consumes exactly what ``parse_file`` (or an
    already-persisted ingest result) produced and never re-reads the file.
    """
    sid = source_id or _new_source_id(filename)
    warn = list(warnings or [])
    secs = list(sections)
    blocks = sections_to_blocks(secs, kind=kind, filename=filename)

    page_numbers = [s.get("page") for s in secs
                    if isinstance(s.get("page"), int)]
    parsed_meta = next((s.get("document_meta") for s in secs
                        if isinstance(s.get("document_meta"), Mapping)), {})
    page_count = (parsed_meta.get("page_count") if isinstance(parsed_meta.get("page_count"), int)
                  else max(page_numbers) if page_numbers else None)

    if status == ExtractionStatus.COMPLETE and not blocks:
        status = ExtractionStatus.TEXT_ONLY
        warn.append("parser produced sections but no typed blocks")

    block_payload = [b.model_dump(mode="json") for b in blocks]
    output_hash = sha256_text(canonical_json(block_payload))
    # Parser-output fingerprint — DISTINCT hash domain from content_hash
    # (raw input bytes). Never conflate the two: content_hash identifies the
    # source bytes, sections_hash identifies what the parser emitted.
    sections_hash = sha256_text(canonical_json([dict(s) for s in secs]))

    report = ExtractionReport(
        status=status,
        parser=ParserInfo(name=PARSER_NAME, version=PARSER_VERSION),
        warnings=warn,
        page_count=page_count,
        section_count=len(secs),
        block_count=len(blocks),
    )
    if extracted_at is not None:
        report.extracted_at = extracted_at

    provenance = ProvenanceRecord(
        source_id=sid,
        document_id=document_id,
        content_hash=content_hash,
        sections_hash=sections_hash,
        output_hash=output_hash,
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        status=status,
        snapshot_version=snapshot_version,
        filename=filename,
        kind=kind,
        media_type=Path(filename).suffix.lower() or None,
        page_count=page_count,
        block_count=len(blocks),
        warnings=warn,
    )
    if extracted_at is not None:
        provenance.extracted_at = extracted_at

    doc_meta = meta or DocumentMeta()
    doc_meta = doc_meta.model_copy(update={
        "source_id": sid,
        "filename": filename,
        "media_type": doc_meta.media_type or provenance.media_type,
    })

    return NormalizedDocument(
        schema_version=SCHEMA_VERSION,
        source_id=sid,
        meta=doc_meta,
        blocks=blocks,
        report=report,
        provenance=provenance,
    )


def normalize_file(path: str | Path, filename: str | None = None, *,
                   source_id: str | None = None,
                   document_id: str | None = None,
                   snapshot_version: int | None = None,
                   meta: DocumentMeta | None = None) -> NormalizedDocument:
    """Parse ``path`` via ``rag.parsers.parse_file`` and normalize.

    Raises ``ParseError`` on unsupported/corrupt/encrypted input — use
    :func:`try_normalize_file` for a non-raising variant.
    """
    p = Path(path)
    name = filename or p.name
    content_hash = sha256_file(p)
    kind, sections = parse_file(p, name)
    if meta is None:
        parsed_meta = next((s.get("document_meta") for s in sections
                            if isinstance(s.get("document_meta"), Mapping)), {})
        if parsed_meta:
            meta_fields = {k: str(parsed_meta[k])[:500]
                           for k in ("title", "author", "subject", "creator",
                                     "published_at", "source_url", "language")
                           if parsed_meta.get(k)}
            if isinstance(parsed_meta.get("page_count"), int):
                meta_fields["page_count"] = parsed_meta["page_count"]
            meta = DocumentMeta(**meta_fields)
    return normalize_sections(
        sections, filename=name, kind=kind, source_id=source_id,
        document_id=document_id, content_hash=content_hash,
        snapshot_version=snapshot_version, meta=meta)


def try_normalize_file(path: str | Path, filename: str | None = None, *,
                       source_id: str | None = None,
                       document_id: str | None = None,
                       snapshot_version: int | None = None,
                       meta: DocumentMeta | None = None) -> NormalizedDocument:
    """Non-raising variant: failures become an honest FAILED/ENCRYPTED
    :class:`NormalizedDocument` (empty blocks, warning recorded) so callers
    can persist provenance for rejected intake too (blueprint §7.2)."""
    p = Path(path)
    name = filename or p.name
    try:
        content_hash = sha256_file(p)
    except OSError:
        # unreadable input: content_hash stays None — hashing the path string
        # would be a different hash domain masquerading as a content hash
        content_hash = None
    try:
        return normalize_file(p, name, source_id=source_id,
                              document_id=document_id,
                              snapshot_version=snapshot_version, meta=meta)
    except ParseError as exc:
        status = _status_for_error(exc)
        return normalize_sections(
            [], filename=name, kind="unknown", source_id=source_id,
            document_id=document_id, content_hash=content_hash,
            snapshot_version=snapshot_version, meta=meta,
            status=status, warnings=[str(exc)])
    except Exception as exc:  # parser worker crash etc. — still record it
        return normalize_sections(
            [], filename=name, kind="unknown", source_id=source_id,
            document_id=document_id, content_hash=content_hash,
            snapshot_version=snapshot_version, meta=meta,
            status=ExtractionStatus.FAILED,
            warnings=[f"{type(exc).__name__}: {exc}"])
