"""Canonical structured-content protocol — RG-00 foundation.

Versioned, typed content blocks + stream events, independent of any
frontend. The backend expresses content; the renderer maps validated
types to components. Unknown/malformed types degrade gracefully — a bad
block never crashes the stream.

Compatibility: :func:`adapt_legacy_event` maps the existing SSE events
(``plan``/``sources``/``token``/``error``/``done``/``saved``) onto this
protocol so legacy clients keep working during migration.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Iterable, Mapping

SCHEMA_VERSION = "v5.content/1"

# ------------------------------------------------------------- block types

#: Canonical block types the renderer must support (unknown types are
#: preserved as ``unknown`` blocks with raw payload for forward-compat).
BLOCK_TYPES = frozenset({
    # text & typography
    "markdown", "heading", "paragraph", "callout", "divider",
    "footnote",
    # structure
    "list", "definition_list", "details",
    # data
    "table", "property_card", "data_grid",
    # technical
    "code", "diff", "mermaid", "ascii",
    # visualization
    "chart", "image", "gallery", "audio", "video", "document",
    # math & notation
    "math", "chem", "music",
    # interactive (GenUI)
    "button", "input", "textarea", "checkbox", "radio", "select",
    "slider", "date", "form", "calculator", "quiz", "flashcards",
    "widget", "map",
    # provenance & meta
    "citation", "sources", "artifact", "task_status", "warning",
    "unknown",
})

BLOCK_STATES = ("streaming", "complete", "error")

#: hard caps — a block can never exceed these; oversized payloads are
#: truncated with ``truncated=True`` rather than dropped silently.
MAX_BLOCK_TEXT = 200_000
MAX_BLOCKS = 500
MAX_ASSET_BYTES = 25 * 1024 * 1024


class ContentValidationError(ValueError):
    """A block/event failed schema validation."""


@dataclass(frozen=True)
class ContentBlock:
    """One stable, ordered content block.

    ``block_id`` is stable across updates — a streaming renderer keys on
    it so partial updates never duplicate or reorder content.
    """
    block_id: str
    type: str
    schema_version: str = SCHEMA_VERSION
    state: str = "complete"
    text: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)
    provenance: Mapping[str, Any] = field(default_factory=dict)
    truncated: bool = False

    def __post_init__(self) -> None:
        if self.type not in BLOCK_TYPES:
            original = self.type
            object.__setattr__(self, "type", "unknown")
            object.__setattr__(
                self, "data",
                {**dict(self.data), "_original_type": original})
        if self.state not in BLOCK_STATES:
            object.__setattr__(self, "state", "complete")
        if len(self.text) > MAX_BLOCK_TEXT:
            object.__setattr__(self, "text", self.text[:MAX_BLOCK_TEXT])
            object.__setattr__(self, "truncated", True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "type": self.type,
            "schema_version": self.schema_version,
            "state": self.state,
            "text": self.text,
            "data": dict(self.data),
            "provenance": dict(self.provenance),
            "truncated": self.truncated,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> ContentBlock:
        return cls(
            block_id=str(d.get("block_id") or uuid.uuid4().hex[:12]),
            type=str(d.get("type") or "unknown"),
            schema_version=str(d.get("schema_version") or SCHEMA_VERSION),
            state=str(d.get("state") or "complete"),
            text=str(d.get("text") or ""),
            data=dict(d.get("data") or {}),
            provenance=dict(d.get("provenance") or {}),
            truncated=bool(d.get("truncated")),
        )


# ------------------------------------------------------------ stream events

#: event types in the canonical protocol. ``legacy_*`` variants carry
#: the original SSE payload verbatim for compatibility.
EVENT_TYPES = frozenset({
    "stream.start", "stream.meta",
    "block.start", "block.delta", "block.update", "block.complete",
    "block.error",
    "sources", "citation",
    "asset",
    "task.status",
    "warning", "error",
    "cancel", "done",
    "legacy",
})


@dataclass(frozen=True)
class StreamEvent:
    """One ordered protocol event."""
    type: str
    seq: int = 0
    block_id: str | None = None
    data: Mapping[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "seq": self.seq,
                "block_id": self.block_id, "data": dict(self.data),
                "ts": self.ts}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> StreamEvent:
        return cls(
            type=str(d.get("type") or "legacy"),
            seq=int(d.get("seq") or 0),
            block_id=d.get("block_id"),
            data=dict(d.get("data") or {}),
            ts=float(d.get("ts") or time.time()))


def validate_event(d: Mapping[str, Any]) -> StreamEvent:
    """Validate a raw event dict; unknown types become ``legacy`` so a
    newer producer never breaks an older consumer."""
    if not isinstance(d, Mapping):
        raise ContentValidationError("event must be a mapping")
    t = str(d.get("type") or "")
    ev = StreamEvent.from_dict(d)
    if t not in EVENT_TYPES:
        # forward-compat: preserve as legacy rather than drop
        return StreamEvent(type="legacy", seq=ev.seq,
                           block_id=ev.block_id,
                           data={"_original_type": t, **ev.data},
                           ts=ev.ts)
    return ev


# ------------------------------------------------------- legacy SSE adapter

_LEGACY_MAP = {
    "plan": "stream.meta",
    "sources": "sources",
    "token": "block.delta",
    "error": "error",
    "done": "done",
    "saved": "stream.meta",
}


def adapt_legacy_event(raw: Mapping[str, Any],
                       seq: int = 0) -> StreamEvent:
    """Map one existing SSE event onto the canonical protocol.

    ``token`` deltas target a stable ``answer`` block so the renderer can
    accumulate text incrementally without reparsing the whole message.
    """
    if not isinstance(raw, Mapping):
        return StreamEvent(type="legacy", seq=seq,
                           data={"_raw": str(raw)[:1000]})
    legacy_type = str(raw.get("type") or "")
    canonical = _LEGACY_MAP.get(legacy_type, "legacy")
    data = {k: v for k, v in raw.items() if k != "type"}
    block_id = "answer" if legacy_type == "token" else None
    if legacy_type == "done":
        # carry the final answer as a block-complete signal
        data = {**data, "answer": raw.get("answer")}
    return StreamEvent(type=canonical, seq=seq, block_id=block_id,
                       data=data)


def adapt_legacy_stream(events: Iterable[Mapping[str, Any]]
                        ) -> Iterable[StreamEvent]:
    """Adapt a whole legacy SSE stream, assigning monotonic seq."""
    for i, raw in enumerate(events):
        yield adapt_legacy_event(raw, seq=i)


# --------------------------------------------------------- block reduction


class BlockReducer:
    """Incremental stream-state reducer.

    Applies protocol events to a stable block map keyed by ``block_id``.
    Deltas append; updates replace; completion finalizes. Repeated or
    out-of-order block_ids never duplicate content — the reducer is the
    single source of truth for 'what the user sees so far'.
    """

    def __init__(self, max_blocks: int = MAX_BLOCKS,
                 max_text: int = MAX_BLOCK_TEXT) -> None:
        self.blocks: dict[str, ContentBlock] = {}
        self._order: list[str] = []
        self._text_buf: dict[str, str] = {}
        self._max_blocks = int(max_blocks)
        self._max_text = int(max_text)
        self._overflowed: set[str] = set()
        self.finalized = False

    def _cap_text(self, bid: str, text: str) -> tuple[str, bool]:
        """Bound accumulation at the buffer level — a runaway delta can
        never grow _text_buf past the block limit."""
        if len(text) > self._max_text:
            self._overflowed.add(bid)
            return text[:self._max_text], True
        return text, bid in self._overflowed

    def _room_for(self, bid: str) -> bool:
        """Block budget: existing blocks always allowed; a NEW block is
        rejected once MAX_BLOCKS distinct ids have been seen."""
        return bid in self.blocks or len(self._order) < self._max_blocks

    def apply(self, ev: StreamEvent) -> ContentBlock | None:
        bid = ev.block_id
        if self.finalized and ev.type != "done":
            # terminal state reached — late deltas are dropped, not
            # appended to a completed answer.
            return None
        if ev.type == "done":
            return self._finalize(ev)
        if ev.type == "block.delta" and bid:
            if not self._room_for(bid):
                return None
            raw = (self._text_buf.get(bid, "")
                   + str(ev.data.get("text", "")))
            text, trunc = self._cap_text(bid, raw)
            self._text_buf[bid] = text
            blk = self._upsert(bid, state="streaming", text=text,
                               truncated=trunc or bid in self._overflowed)
            return blk
        if ev.type in ("block.start", "block.update") and bid:
            if not self._room_for(bid):
                return None
            raw_text = str(ev.data.get("text") or "")
            trunc = len(raw_text) > self._max_text \
                or bid in self._overflowed
            if len(raw_text) > self._max_text:
                self._overflowed.add(bid)
            blk = ContentBlock(
                block_id=bid,
                type=str(ev.data.get("type") or "markdown"),
                state="streaming" if ev.type == "block.start"
                else str(ev.data.get("state") or "streaming"),
                text=raw_text[:self._max_text], truncated=trunc,
                data=dict(ev.data.get("data") or {}),
                provenance=dict(ev.data.get("provenance") or {}))
            self.blocks[bid] = blk
            if bid not in self._order:
                self._order.append(bid)
            return blk
        if ev.type == "block.complete" and bid:
            if not self._room_for(bid):
                return None
            prev = self.blocks.get(bid)
            raw_text = str(ev.data.get("text")
                           or (prev.text if prev else "")
                           or self._text_buf.get(bid, ""))
            trunc = len(raw_text) > self._max_text \
                or bid in self._overflowed
            if len(raw_text) > self._max_text:
                self._overflowed.add(bid)
            blk = ContentBlock(
                block_id=bid,
                type=str((prev.type if prev else None)
                         or ev.data.get("type") or "markdown"),
                state="complete", text=raw_text[:self._max_text],
                truncated=trunc,
                data=dict(ev.data.get("data")
                          or (prev.data if prev else {}) or {}),
                provenance=dict(ev.data.get("provenance")
                                or (prev.provenance if prev else {}) or {}))
            self.blocks[bid] = blk
            if bid not in self._order:
                self._order.append(bid)
            self._text_buf.pop(bid, None)
            return blk
        if ev.type == "block.error" and bid:
            if not self._room_for(bid):
                return None
            prev = self.blocks.get(bid)
            blk = ContentBlock(
                block_id=bid,
                type=str((prev.type if prev else None)
                         or "markdown"),
                state="error",
                text=str(prev.text if prev else "")[:self._max_text],
                truncated=bid in self._overflowed,
                data={**dict((prev.data if prev else {}) or {}),
                      "error": str(ev.data.get("error") or "")})
            self.blocks[bid] = blk
            if bid not in self._order:
                self._order.append(bid)
            self._text_buf.pop(bid, None)
            return blk
        return None

    def _finalize(self, ev: StreamEvent) -> ContentBlock | None:
        """Terminal reconciliation: the legacy ``done`` event carries the
        authoritative final answer. Reconcile it against accumulated
        deltas — if they differ, the DONE answer wins (it is the server's
        finalized text); an interrupted/errored stream never reaches
        here as done. Idempotent: a second done is a no-op."""
        if self.finalized:
            return None
        self.finalized = True
        answer = str(ev.data.get("answer") or "")
        bid = "answer"
        prev = self.blocks.get(bid)
        if answer:
            # done's answer is authoritative; keep accumulated text only
            # when done carried none.
            text = answer[:self._max_text]
            trunc = len(answer) > self._max_text or bid in self._overflowed
            blk = ContentBlock(
                block_id=bid, type="markdown", state="complete",
                text=text, truncated=trunc,
                data=dict((prev.data if prev else {}) or {}),
                provenance=dict((prev.provenance if prev else {}) or {}))
            self.blocks[bid] = blk
            if bid not in self._order:
                self._order.append(bid)
            self._text_buf.pop(bid, None)
            return blk
        # empty done: finalize whatever accumulated, honestly
        if prev is not None and prev.state == "streaming":
            blk = ContentBlock(
                block_id=bid, type=prev.type, state="complete",
                text=prev.text, truncated=prev.truncated,
                data=dict(prev.data), provenance=dict(prev.provenance))
            self.blocks[bid] = blk
            return blk
        return None

    def _upsert(self, bid: str, *, state: str, text: str,
                truncated: bool = False) -> ContentBlock:
        prev = self.blocks.get(bid)
        blk = ContentBlock(
            block_id=bid,
            type=str((prev.type if prev else None) or "markdown"),
            state=state, text=text, truncated=truncated,
            data=dict((prev.data if prev else {}) or {}),
            provenance=dict((prev.provenance if prev else {}) or {}))
        self.blocks[bid] = blk
        if bid not in self._order:
            self._order.append(bid)
        return blk

    def ordered(self) -> list[ContentBlock]:
        return [self.blocks[b] for b in self._order if b in self.blocks]


__all__ = [
    "BLOCK_STATES", "BLOCK_TYPES", "BlockReducer", "ContentBlock",
    "ContentValidationError", "EVENT_TYPES", "MAX_BLOCKS",
    "MAX_BLOCK_TEXT", "SCHEMA_VERSION", "StreamEvent",
    "adapt_legacy_event", "adapt_legacy_stream", "validate_event",
]
