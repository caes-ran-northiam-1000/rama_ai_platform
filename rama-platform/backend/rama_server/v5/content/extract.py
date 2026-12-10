"""RG-G — extraction → canonical content mapping (Plan 11).

Converts a ``v5.parse.NormalizedDocument`` (the existing intake/extraction
output: typed blocks + locators + ProvenanceRecord) into canonical
``ContentBlock`` objects for ``v5.content.documents``.

Contract rules honored here:
- Provenance is carried on EVERY block via ``ContentBlock.provenance`` —
  source identity, content/output hashes, parser identity/version,
  extraction status, snapshot version and the per-block locator
  (page/section/char offsets). Nothing is invented: absent fields stay
  absent.
- ``block_id`` is deterministic (``ext-<output_hash>-<index>``) so the
  same extraction reproduces identical block identities.
- Extraction quality is never upgraded: a PARTIAL/TEXT_ONLY/FAILED
  report produces a leading ``warning`` block stating the real status,
  and per-block provenance carries the real ``ExtractionStatus``.
- LIST_ITEM runs collapse into markdown ``list`` blocks (the shared
  renderer's MD family) preserving level via indentation; TABLE text
  (pipe-joined lines from the parser) becomes structured ``table``
  blocks with columns/rows — never flattened to prose.
"""
from __future__ import annotations

import re
from typing import Any
from collections.abc import Mapping

from ..parse.models import (
    BlockType, ExtractionStatus, NormalizedDocument)
from .protocol import ContentBlock

_PIPE_ROW = re.compile(r"^\s*\|?(.*?)\|?\s*$")


def _pipe_cells(line: str) -> list[str]:
    m = _PIPE_ROW.match(line.strip())
    if not m:
        return [line.strip()]
    return [c.strip() for c in m.group(1).split("|")]


def _is_table_sep(cells: list[str]) -> bool:
    return bool(cells) and all(
        re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells)


def _table_data(text: str) -> dict[str, Any] | None:
    """Pipe-joined table text -> {columns, rows}. Returns None when the
    text isn't a recognizable pipe table (caller falls back to code)."""
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 2:
        return None
    rows = [_pipe_cells(l) for l in lines]
    # drop a separator row (|---|---|) wherever it appears
    rows = [r for r in rows if not _is_table_sep(r)]
    if len(rows) < 2:
        return None
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    return {"columns": rows[0], "rows": rows[1:]}


def _base_provenance(nd: NormalizedDocument,
                     prov: Mapping[str, Any]) -> dict[str, Any]:
    p = dict(prov)
    out: dict[str, Any] = {
        "origin": "extraction",
        "source_id": nd.source_id,
        "extraction": {
            "method": p.get("parser_name"),
            "version": p.get("parser_version"),
            "status": str(p.get("status") or ""),
            "kind": p.get("kind"),
        },
    }
    for k in ("document_id", "content_hash", "sections_hash",
              "output_hash", "snapshot_version", "filename",
              "media_type", "relation"):
        if p.get(k) is not None:
            out[k] = p[k]
    return out


def _block_provenance(nd: NormalizedDocument, block: Any,
                      base: dict[str, Any]) -> dict[str, Any]:
    prov = dict(base)
    loc = block.locator
    locator: dict[str, Any] = {}
    for k in ("page", "section", "char_start", "char_end"):
        v = getattr(loc, k, None)
        if v is not None:
            locator[k] = v
    if locator:
        prov["locator"] = locator
    if block.meta:
        prov["source_meta"] = dict(block.meta)
    return prov


def normalized_to_blocks(nd: NormalizedDocument) -> list[ContentBlock]:
    """NormalizedDocument -> ordered canonical ContentBlocks.

    Deterministic: same input -> same block_ids, types, text, data and
    provenance. Unsupported/failed extractions yield an empty list plus
    (via :func:`extraction_warning_block`) an honest warning block.
    """
    prov = nd.provenance.model_dump(mode="json") \
        if hasattr(nd.provenance, "model_dump") else dict(nd.provenance)
    base = _base_provenance(nd, prov)
    out_hash = str(prov.get("output_hash") or "nohash")[:12]

    blocks: list[ContentBlock] = []
    list_buf: list[tuple[int, str]] = []  # (level, text) pending list items

    def flush_list() -> None:
        nonlocal list_buf
        if not list_buf:
            return
        lines = []
        for level, text in list_buf:
            indent = "  " * max(0, (level or 1) - 1)
            lines.append(f"{indent}- {text}")
        blocks.append(ContentBlock(
            block_id=f"ext-{out_hash}-{len(blocks):04d}",
            type="list", text="\n".join(lines),
            provenance={**base, "locator_kind": "list_run"}))
        list_buf = []

    for i, b in enumerate(nd.blocks):
        btype = b.type
        if btype == BlockType.LIST_ITEM:
            list_buf.append((b.level or 1, b.text))
            continue
        flush_list()
        bid = f"ext-{out_hash}-{len(blocks):04d}"
        prov_b = _block_provenance(nd, b, base)
        ctype, text, data = "paragraph", b.text, {}
        if btype == BlockType.HEADING:
            ctype = "heading"
            data = {"level": b.level or 1}
        elif btype == BlockType.TABLE:
            td = _table_data(b.text)
            if td is not None:
                ctype, data = "table", td
            else:
                ctype = "code"  # pipe text we can't structure — keep raw
        elif btype == BlockType.CODE:
            ctype = "code"
            lang = (b.meta or {}).get("language")
            if lang:
                data = {"lang": str(lang)}
        blocks.append(ContentBlock(
            block_id=bid, type=ctype, text=text, data=data,
            provenance=prov_b))
    flush_list()
    return blocks


def extraction_warning_block(nd: NormalizedDocument) -> ContentBlock | None:
    """Honest degraded-extraction notice — only when the report status is
    not COMPLETE. Returns None for clean extractions."""
    status = nd.report.status
    sval = getattr(status, "value", status)
    if status == ExtractionStatus.COMPLETE:
        return None
    prov = nd.provenance.model_dump(mode="json") \
        if hasattr(nd.provenance, "model_dump") else dict(nd.provenance)
    warns = list(nd.report.warnings or [])
    detail = "; ".join(warns[:3]) if warns else "no detail reported"
    text = (f"Extraction status: {sval}. This document may be "
            f"incomplete or lack structure ({detail}).")
    return ContentBlock(
        block_id="ext-warning-0000", type="warning", text=text,
        data={"kind": "extraction", "status": str(sval)},
        provenance={"origin": "extraction",
                    "extraction": {"method": prov.get("parser_name"),
                                   "version": prov.get("parser_version"),
                                   "status": str(sval)},
                    "source_id": nd.source_id})


def normalized_document_meta(nd: NormalizedDocument) -> dict[str, Any]:
    """Document-level metadata for ContentDocumentService.create meta —
    extraction summary + source identity, no filesystem paths."""
    prov = nd.provenance.model_dump(mode="json") \
        if hasattr(nd.provenance, "model_dump") else dict(nd.provenance)
    meta = nd.meta.model_dump(mode="json") \
        if hasattr(nd.meta, "model_dump") else dict(nd.meta)
    return {
        "origin": "extraction",
        "source_id": nd.source_id,
        "extraction": {
            "status": str(getattr(nd.report.status, "value",
                                  nd.report.status)),
            "method": prov.get("parser_name"),
            "version": prov.get("parser_version"),
            "kind": prov.get("kind"),
            "content_hash": prov.get("content_hash"),
            "output_hash": prov.get("output_hash"),
            "snapshot_version": prov.get("snapshot_version"),
            "warnings": list(nd.report.warnings or []),
        },
        "source": {k: meta.get(k) for k in
                   ("title", "author", "language", "filename",
                    "media_type", "source_url") if meta.get(k)},
    }
