"""Typed rich-content producer — RG-00.3.

Incremental Markdown→canonical-block parser fed by generation token
deltas. Deterministic syntax recognition only — no LLM reinterpretation.

States: ``prose`` (markdown text block), ``fence`` (typed code/diagram/
chart/math block), ``table`` handled inside prose completion. Every
recognized rich segment becomes its own typed ``ContentBlock`` with a
stable id; prose between rich segments becomes ``markdown`` blocks.
The canonical block sequence represents the answer exactly once —
rich segments are REMOVED from the prose stream, never duplicated.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Callable

from .protocol import ContentBlock, StreamEvent

#: fence language -> canonical block type (unknown langs -> "code")
_FENCE_TYPES = {
    "mermaid": "mermaid", "mmd": "mermaid",
    "chart": "chart", "graph": "chart",
    "math": "math", "latex": "math",
    "ascii": "ascii", "diagram": "ascii",
    "diff": "diff", "patch": "diff",
    "smiles": "chem", "chem": "chem", "chemical": "chem",
}

_FENCE_RE = re.compile(r"^```(\w*)\s*$")
_TABLE_SEP_RE = re.compile(r"^\|?[\s:|-]+\|[\s:|-]*$")


@dataclass
class _Open:
    """A currently-open canonical block being streamed."""
    block_id: str
    type: str
    buf: list[str] = field(default_factory=list)
    started: bool = False


class BlockProducer:
    """Feed token deltas; get canonical StreamEvents + final blocks.

    ``on_event`` is invoked synchronously per emitted event so the SSE
    layer can yield them in order. ``blocks()`` returns the finalized
    ordered ContentBlock list for persistence.
    """

    def __init__(self, on_event: Callable[[StreamEvent], None] | None = None
                 ) -> None:
        self._emit = on_event or (lambda ev: None)
        self._seq = 0
        self._prose_parts: list[str] = []
        self._prose_open: _Open | None = None
        self._fence: _Open | None = None
        self._fence_lang = ""
        self._blocks: list[ContentBlock] = []
        self._pending_line = ""
        self._in_table = False
        self._table_rows: list[list[str]] = []
        self._table_header: list[str] = []
        self._counter = 0
        self._done = False

    # ------------------------------------------------------------ helpers

    def _next_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}{self._counter}"

    def _ev(self, type_: str, *, block_id: str | None = None,
            data: dict[str, Any] | None = None) -> StreamEvent:
        ev = StreamEvent(type=type_, seq=self._seq, block_id=block_id,
                         data=data or {})
        self._seq += 1
        self._emit(ev)
        return ev

    def _flush_prose(self, *, final: bool = False) -> None:
        """Close the current prose markdown block if it has content."""
        text = "".join(self._prose_parts).strip("\n")
        self._prose_parts.clear()
        if not text.strip():
            return
        if self._prose_open is None:
            self._prose_open = _Open(
                block_id=self._next_id("p"), type="markdown")
            self._ev("block.start", block_id=self._prose_open.block_id,
                     data={"type": "markdown", "state": "streaming"})
        blk = ContentBlock(
            block_id=self._prose_open.block_id, type="markdown",
            state="complete", text=text)
        self._blocks.append(blk)
        self._ev("block.complete", block_id=self._prose_open.block_id,
                 data={"type": "markdown", "text": text})
        self._prose_open = None

    def _start_fence(self, lang: str) -> None:
        self._flush_prose()
        btype = _FENCE_TYPES.get(lang.lower(), "code")
        self._fence = _Open(block_id=self._next_id("b"), type=btype)
        self._fence_lang = lang
        self._in_table = False
        self._ev("block.start", block_id=self._fence.block_id,
                 data={"type": btype, "state": "streaming",
                       "data": {"lang": lang} if lang else {}})

    def _close_fence(self) -> None:
        if self._fence is None:
            return
        text = "".join(self._fence.buf)
        btype = self._fence.type
        data: dict[str, Any] = {}
        if btype == "chart":
            data = self._chart_data(text)
        elif btype == "table":
            pass
        blk = ContentBlock(
            block_id=self._fence.block_id, type=btype, state="complete",
            text=text,  # source preserved for every fence type —
            # chart/table carry structured data too, never lose source
            data={**data, **({"lang": self._fence_lang}
                             if self._fence_lang else {})})
        self._blocks.append(blk)
        self._ev("block.complete", block_id=self._fence.block_id,
                 data={"type": btype, "text": text, "data": blk.data})
        self._fence = None
        self._fence_lang = ""

    @staticmethod
    def _chart_data(text: str) -> dict[str, Any]:
        """Best-effort chart spec extraction; invalid JSON stays as
        readable code text, never a fabricated chart."""
        import json
        try:
            obj = json.loads(text.strip())
            if isinstance(obj, dict):
                return {"spec": obj}
        except Exception:  # noqa: BLE001
            pass
        return {}

    # ------------------------------------------------------------- feed

    def feed(self, text: str) -> None:
        """Consume a token delta. Line-buffered: fences and tables are
        recognized only at line boundaries so partial lines never
        misclassify."""
        if self._done or not text:
            return
        self._pending_line += text
        while "\n" in self._pending_line:
            line, self._pending_line = self._pending_line.split("\n", 1)
            self._line(line + "\n")

    def _line(self, line: str) -> None:
        stripped = line.strip()
        # fence open/close — only at line start, ``` or ~~~
        m = re.match(r"^(```+|~~~+)(\w*)\s*$", stripped)
        if m:
            if self._fence is not None:
                self._close_fence()
            else:
                self._start_fence(m.group(2) or "")
            return
        if self._fence is not None:
            self._fence.buf.append(line)
            # stream inner content as deltas for live preview
            self._ev("block.delta", block_id=self._fence.block_id,
                     data={"text": line})
            return
        # GFM table: only lines that actually start with '|' — anything
        # else stays prose (a '|' inside prose is not a table).
        if stripped.startswith("|") and "|" in stripped[1:]:
            self._table_line(line)
            return
        self._table_flush()
        # live prose delta — the block opens on first prose line and
        # streams incrementally; flush only happens at boundaries.
        if self._prose_open is None:
            self._prose_open = _Open(
                block_id=self._next_id("p"), type="markdown")
            self._ev("block.start", block_id=self._prose_open.block_id,
                     data={"type": "markdown", "state": "streaming"})
        self._prose_parts.append(line)
        self._ev("block.delta", block_id=self._prose_open.block_id,
                 data={"text": line})

    def _looks_table(self, line: str) -> bool:
        return bool(re.match(r"^\s*\|?.*\|.*\|?\s*$", line))

    def _table_line(self, line: str) -> None:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if _TABLE_SEP_RE.match(line.strip()):
            self._in_table = True
            return
        if not self._in_table:
            # possible header — hold until separator confirms
            self._table_header = cells
            self._table_rows = []
            return
        self._table_rows.append(cells)

    def _table_flush(self) -> None:
        if not self._in_table and not self._table_header:
            return
        # A held header WITHOUT a following separator was never a table —
        # return it to prose rather than dropping content.
        if self._table_header and not self._in_table:
            self._prose_parts.append(
                "|" + "|".join(self._table_header) + "|\n")
            self._table_header = []
            return
        cols = self._table_header or (self._table_rows[0]
                                      if self._table_rows else [])
        rows = self._table_rows if self._table_header else \
            self._table_rows[1:]
        self._table_header, self._table_rows, self._in_table = [], [], False
        if not cols:
            return
        self._flush_prose()
        bid = self._next_id("t")
        self._ev("block.start", block_id=bid,
                 data={"type": "table", "state": "streaming"})
        blk = ContentBlock(
            block_id=bid, type="table", state="complete",
            data={"columns": cols, "rows": rows})
        self._blocks.append(blk)
        self._ev("block.complete", block_id=bid,
                 data={"type": "table",
                       "data": {"columns": cols, "rows": rows}})

    # --------------------------------------------------------- finalize

    def finish(self) -> list[ContentBlock]:
        """Flush buffers: pending partial line -> prose; open fence ->
        honest error block (unclosed fence is malformed, not complete);
        table -> structured block; prose -> complete. Idempotent."""
        if self._done:
            return list(self._blocks)
        self._done = True
        if self._pending_line:
            self._line(self._pending_line + "\n")
            self._pending_line = ""
        if self._fence is not None:
            # unclosed fence: preserve content as an error block — the
            # renderer shows source + failure honestly.
            text = "".join(self._fence.buf)
            blk = ContentBlock(
                block_id=self._fence.block_id, type=self._fence.type,
                state="error", text=text,
                data={"error": "unclosed fence", "lang": self._fence_lang})
            self._blocks.append(blk)
            self._ev("block.error", block_id=self._fence.block_id,
                     data={"error": "unclosed fence"})
            self._fence = None
        self._table_flush()
        self._flush_prose(final=True)
        # ensure every emitted block is in the persisted list
        emitted = {b.block_id for b in self._blocks}
        return list(self._blocks)

    def blocks(self) -> list[ContentBlock]:
        return list(self._blocks)


__all__ = ["BlockProducer"]
