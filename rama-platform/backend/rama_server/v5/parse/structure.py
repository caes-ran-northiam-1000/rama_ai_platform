"""Convert ``rag.parsers`` section output into typed V5 blocks.

Input contract (existing ingest output — do NOT change upstream):
    [{"text": str, "page": int?, "heading": str?, "record": bool?,
      "question"/"record_id"/"topic"/"tags"/"source"/"language": str?}]

For markdown-ish text kinds we additionally detect structure *inside* each
section's text (headings, fenced code, lists, pipe tables). For binary kinds
(pdf/docx/epub/xlsx) the section is the locator unit — we keep its ``page``
and ``heading`` and split the text into paragraph blocks, promoting docx
heading sections to HEADING blocks and pipe-joined docx table rows to TABLE.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from .models import Block, BlockType, Locator, SCHEMA_VERSION

_MD_SUFFIXES = {".md", ".markdown"}
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_LIST_RE = re.compile(r"^(\s*)(?:[-*+]|\d{1,3}[.)])\s+(.*)$")
_FENCE_RE = re.compile(r"^```|^~~~")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*$")
_PIPE_RE = re.compile(r"\|")

_META_KEYS = ("record_id", "record_index", "record_fields", "question",
              "topic", "tags", "source", "language")


def _is_markdown(filename: str | None, kind: str | None) -> bool:
    if kind == "text" and filename:
        return Path(filename).suffix.lower() in _MD_SUFFIXES
    return False


def _split_markdown(text: str, locator: Locator) -> list[Block]:
    """Line-oriented markdown -> typed blocks (no external parser needed;
    extraction itself already happened upstream — this is structure labeling).

    ``char_start``/``char_end`` are offsets within the section text.
    """
    blocks: list[Block] = []
    para: list[str] = []
    para_start = 0
    table: list[str] = []
    table_start = 0
    in_code = False
    code: list[str] = []
    code_start = 0
    pos = 0

    def _loc(start: int, end: int) -> Locator:
        return locator.model_copy(update={"char_start": start, "char_end": end})

    def flush_para(end: int):
        nonlocal para
        if para:
            blocks.append(Block(type=BlockType.PARAGRAPH,
                                text="\n".join(para).strip(),
                                locator=_loc(para_start, end)))
            para = []

    def flush_table(end: int):
        nonlocal table
        if len(table) >= 2:  # header + separator + rows
            blocks.append(Block(type=BlockType.TABLE,
                                text="\n".join(table).strip(),
                                locator=_loc(table_start, end)))
        elif table:
            for t in table:
                blocks.append(Block(type=BlockType.PARAGRAPH, text=t,
                                    locator=_loc(table_start, end)))
        table = []

    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        stripped = body.strip()
        line_end = pos + len(line)
        if _FENCE_RE.match(stripped):
            if in_code:
                blocks.append(Block(type=BlockType.CODE,
                                    text="\n".join(code).strip(),
                                    locator=_loc(code_start, line_end)))
                code = []
                in_code = False
            else:
                flush_para(pos); flush_table(pos)
                in_code = True
                code_start = line_end
            pos = line_end
            continue
        if in_code:
            code.append(body)
            pos = line_end
            continue
        m = _HEADING_RE.match(body)
        if m:
            flush_para(pos); flush_table(pos)
            blocks.append(Block(type=BlockType.HEADING,
                                text=m.group(2).strip(),
                                level=len(m.group(1)),
                                locator=_loc(pos, line_end)))
            pos = line_end
            continue
        if stripped and _PIPE_RE.search(stripped) and (
                _TABLE_SEP_RE.match(stripped) or stripped.count("|") >= 2):
            flush_para(pos)
            if not table:
                table_start = pos
            table.append(stripped)
            pos = line_end
            continue
        if table:
            flush_table(pos)
        lm = _LIST_RE.match(body)
        if lm and stripped:
            flush_para(pos)
            indent = len(lm.group(1))
            blocks.append(Block(type=BlockType.LIST_ITEM,
                                text=lm.group(2).strip(),
                                level=max(1, indent // 2 + 1),
                                locator=_loc(pos, line_end)))
            pos = line_end
            continue
        if not stripped:
            flush_para(pos)
        else:
            if not para:
                para_start = pos
            para.append(body)
        pos = line_end
    if in_code and code:
        blocks.append(Block(type=BlockType.CODE,
                            text="\n".join(code).strip(),
                            locator=_loc(code_start, pos)))
    flush_para(pos); flush_table(pos)
    return [b for b in blocks if b.text]


def _split_docx(text: str, locator: Locator) -> list[Block]:
    """Line pass for ``rag.parsers._docx`` output.

    The docx worker flattens a section into ``# heading`` lines, paragraph
    lines and ``a | b | c`` table rows with no blank-line separators, so we
    classify line-by-line: ``#`` -> HEADING, pipe rows -> TABLE groups,
    everything else accumulates into PARAGRAPH blocks (split on blanks).
    """
    blocks: list[Block] = []
    para: list[str] = []
    table: list[str] = []

    def flush_para():
        nonlocal para
        if para:
            blocks.append(Block(type=BlockType.PARAGRAPH,
                                text="\n".join(para).strip(),
                                locator=locator))
            para = []

    def flush_table():
        nonlocal table
        if len(table) >= 2:
            blocks.append(Block(type=BlockType.TABLE,
                                text="\n".join(table).strip(),
                                locator=locator))
        else:
            for t in table:
                blocks.append(Block(type=BlockType.PARAGRAPH, text=t,
                                    locator=locator))
        table = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush_para(); flush_table()
            continue
        hm = re.match(r"^(#{1,6})\s+(.*)$", line)
        if hm:
            flush_para(); flush_table()
            blocks.append(Block(type=BlockType.HEADING,
                                text=hm.group(2).strip(),
                                level=len(hm.group(1)),
                                locator=locator))
            continue
        if "|" in line:
            flush_para()
            table.append(line)
            continue
        if table:
            flush_table()
        para.append(line)
    flush_para(); flush_table()
    return blocks


def _split_plain(text: str, locator: Locator) -> list[Block]:
    """Paragraph splitting for non-markdown, non-docx sections."""
    blocks: list[Block] = []
    for chunk in re.split(r"\n\s*\n", text):
        chunk = chunk.strip()
        if chunk:
            blocks.append(Block(type=BlockType.PARAGRAPH, text=chunk,
                                locator=locator))
    return blocks


def sections_to_blocks(sections: Iterable[Mapping[str, Any]], *,
                       kind: str | None = None,
                       filename: str | None = None) -> list[Block]:
    """Adapter: existing ingest/parser sections -> normalized V5 blocks.

    ``sections`` is the exact list ``rag.parsers.parse_file`` returns — this
    function never re-parses the file, only re-labels structure.
    """
    blocks: list[Block] = []
    md = _is_markdown(filename, kind)
    is_docx = kind == "docx"
    section_index = 0
    for section in sections:
        section_index += 1
        text = str(section.get("text") or "")
        if not text.strip():
            continue
        page = section.get("page")
        heading = section.get("heading")
        section_name = str(heading) if heading else f"section-{section_index}"
        base_locator = Locator(
            page=int(page) if isinstance(page, int) else None,
            section=section_name)
        meta = {k: section[k] for k in _META_KEYS
                if section.get(k) not in (None, "")}
        if section.get("record"):
            meta["record"] = True

        if md or kind == "html":
            # html sections carry markdown-flavoured extractor output
            # (# headings, pipe tables, - lists) — same line pass applies
            produced = _split_markdown(text, base_locator)
        elif is_docx:
            produced = _split_docx(text, base_locator)
        else:
            produced = _split_plain(text, base_locator)

        for b in produced:
            for k, v in meta.items():
                b.meta.setdefault(k, v)
            b.schema_version = SCHEMA_VERSION
            blocks.append(b)
    return blocks
