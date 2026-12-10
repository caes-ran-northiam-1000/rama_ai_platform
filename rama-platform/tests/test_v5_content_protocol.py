"""RG-00 protocol tests — canonical content model, stream events,
legacy SSE adaptation, incremental block reduction."""
from __future__ import annotations

import pytest

from rama_server.v5.content import (
    BlockReducer, ContentBlock, ContentValidationError, StreamEvent,
    adapt_legacy_event, adapt_legacy_stream, validate_event,
)


# ------------------------------------------------------------- blocks

def test_block_unknown_type_degrades():
    b = ContentBlock(block_id="x", type="hologram", text="hi")
    assert b.type == "unknown"
    assert b.data["_original_type"] == "hologram"


def test_block_text_cap_truncates():
    b = ContentBlock(block_id="x", type="markdown", text="a" * 300_000)
    assert b.truncated is True
    assert len(b.text) == 200_000


def test_block_roundtrip():
    b = ContentBlock(block_id="b1", type="chart",
                     data={"series": [1, 2]}, provenance={"src": "s1"})
    b2 = ContentBlock.from_dict(b.to_dict())
    assert b2 == b


# ------------------------------------------------------------- events

def test_validate_event_unknown_type_becomes_legacy():
    ev = validate_event({"type": "future.thing", "seq": 3, "data": {"x": 1}})
    assert ev.type == "legacy"
    assert ev.data["_original_type"] == "future.thing"
    assert ev.seq == 3


def test_validate_event_rejects_non_mapping():
    with pytest.raises(ContentValidationError):
        validate_event(["not", "a", "dict"])


# ------------------------------------------------- legacy SSE adaptation

def test_legacy_token_maps_to_answer_block_delta():
    ev = adapt_legacy_event({"type": "token", "text": "Hello"}, seq=1)
    assert ev.type == "block.delta"
    assert ev.block_id == "answer"
    assert ev.data["text"] == "Hello"


def test_legacy_plan_sources_done_map():
    assert adapt_legacy_event({"type": "plan", "plan": {}}).type == \
        "stream.meta"
    assert adapt_legacy_event({"type": "sources", "records": []}).type == \
        "sources"
    done = adapt_legacy_event({"type": "done", "answer": "A", "error": None})
    assert done.type == "done" and done.data["answer"] == "A"


def test_legacy_stream_assigns_seq():
    evs = list(adapt_legacy_stream([
        {"type": "token", "text": "a"},
        {"type": "token", "text": "b"},
        {"type": "done", "answer": "ab"},
    ]))
    assert [e.seq for e in evs] == [0, 1, 2]
    assert evs[0].block_id == evs[1].block_id == "answer"


# -------------------------------------------------------- block reducer

def test_reducer_accumulates_deltas_without_duplication():
    r = BlockReducer()
    r.apply(StreamEvent(type="block.delta", block_id="answer",
                        data={"text": "Hel"}))
    r.apply(StreamEvent(type="block.delta", block_id="answer",
                        data={"text": "lo"}))
    blk = r.blocks["answer"]
    assert blk.text == "Hello"
    assert blk.state == "streaming"
    assert len(r.ordered()) == 1


def test_reducer_complete_finalizes_text():
    r = BlockReducer()
    r.apply(StreamEvent(type="block.delta", block_id="answer",
                        data={"text": "Hi"}))
    r.apply(StreamEvent(type="block.complete", block_id="answer",
                        data={"text": "Hi there"}))
    assert r.blocks["answer"].state == "complete"
    assert r.blocks["answer"].text == "Hi there"


def test_reducer_block_start_update_complete():
    r = BlockReducer()
    r.apply(StreamEvent(type="block.start", block_id="c1",
                        data={"type": "chart", "data": {"kind": "bar"}}))
    r.apply(StreamEvent(type="block.update", block_id="c1",
                        data={"type": "chart", "state": "streaming",
                              "data": {"kind": "bar", "points": [1]}}))
    r.apply(StreamEvent(type="block.complete", block_id="c1",
                        data={"type": "chart",
                              "data": {"kind": "bar", "points": [1, 2]}}))
    blk = r.blocks["c1"]
    assert blk.type == "chart" and blk.state == "complete"
    assert blk.data["points"] == [1, 2]


def test_reducer_block_error_preserves_text():
    r = BlockReducer()
    r.apply(StreamEvent(type="block.delta", block_id="answer",
                        data={"text": "partial"}))
    r.apply(StreamEvent(type="block.error", block_id="answer",
                        data={"error": "stream died"}))
    blk = r.blocks["answer"]
    assert blk.state == "error" and blk.text == "partial"
    assert blk.data["error"] == "stream died"


def test_reducer_stable_ordering():
    r = BlockReducer()
    for bid in ("b", "a", "c"):
        r.apply(StreamEvent(type="block.start", block_id=bid,
                            data={"type": "paragraph", "text": bid}))
    assert [b.block_id for b in r.ordered()] == ["b", "a", "c"]


# ------------------------------------------- RG-00.2 bounded + finalize


def test_reducer_enforces_block_count():
    r = BlockReducer(max_blocks=2)
    for bid in ("a", "b", "c"):
        r.apply(StreamEvent(type="block.start", block_id=bid,
                            data={"type": "paragraph", "text": bid}))
    assert set(r.blocks) == {"a", "b"}   # 'c' rejected at budget
    # existing blocks still updatable
    r.apply(StreamEvent(type="block.update", block_id="a",
                        data={"type": "paragraph", "text": "a2"}))
    assert r.blocks["a"].text == "a2"


def test_reducer_caps_delta_accumulation():
    r = BlockReducer(max_text=10)
    r.apply(StreamEvent(type="block.delta", block_id="x",
                        data={"text": "a" * 8}))
    r.apply(StreamEvent(type="block.delta", block_id="x",
                        data={"text": "b" * 8}))
    blk = r.blocks["x"]
    assert len(blk.text) == 10 and blk.truncated is True


def test_reducer_oversized_block_does_not_lose_completed():
    r = BlockReducer(max_text=5)
    r.apply(StreamEvent(type="block.complete", block_id="good",
                        data={"type": "paragraph", "text": "fine"}))
    r.apply(StreamEvent(type="block.delta", block_id="big",
                        data={"text": "x" * 100}))
    assert r.blocks["good"].state == "complete"
    assert r.blocks["big"].truncated is True


def test_done_finalizes_answer_from_deltas():
    r = BlockReducer()
    r.apply(StreamEvent(type="block.delta", block_id="answer",
                        data={"text": "streamed "}))
    r.apply(StreamEvent(type="block.delta", block_id="answer",
                        data={"text": "text"}))
    blk = r.apply(StreamEvent(type="done", data={"answer": ""}))
    assert blk.state == "complete"
    assert blk.text == "streamed text"
    assert r.finalized is True


def test_done_answer_overrides_deltas():
    """Server's finalized answer is authoritative when it differs."""
    r = BlockReducer()
    r.apply(StreamEvent(type="block.delta", block_id="answer",
                        data={"text": "partial tok"}))
    blk = r.apply(StreamEvent(type="done",
                              data={"answer": "final clean answer"}))
    assert blk.text == "final clean answer"
    assert blk.state == "complete"


def test_duplicate_done_is_noop():
    r = BlockReducer()
    r.apply(StreamEvent(type="done", data={"answer": "A"}))
    blk2 = r.apply(StreamEvent(type="done", data={"answer": "B"}))
    assert blk2 is None
    assert r.blocks["answer"].text == "A"


def test_events_after_done_are_dropped():
    r = BlockReducer()
    r.apply(StreamEvent(type="done", data={"answer": "A"}))
    r.apply(StreamEvent(type="block.delta", block_id="answer",
                        data={"text": "LATE"}))
    assert r.blocks["answer"].text == "A"


def test_error_does_not_finalize_as_complete():
    r = BlockReducer()
    r.apply(StreamEvent(type="block.delta", block_id="answer",
                        data={"text": "half"}))
    r.apply(StreamEvent(type="error", data={"error": "boom"}))
    # error is not 'done' — answer stays streaming, honestly incomplete
    assert r.blocks["answer"].state == "streaming"
    assert r.finalized is False


# ------------------------------------------- RG-00.3 reducer hardening


def test_complete_new_block_respects_budget_and_orders():
    r = BlockReducer(max_blocks=1)
    r.apply(StreamEvent(type="block.start", block_id="a",
                        data={"type": "markdown"}))
    # standalone complete for a NEW id beyond budget -> dropped
    r.apply(StreamEvent(type="block.complete", block_id="b",
                        data={"type": "markdown", "text": "x"}))
    assert "b" not in r.blocks
    # error for new id also dropped
    r.apply(StreamEvent(type="block.error", block_id="c",
                        data={"error": "e"}))
    assert "c" not in r.blocks


def test_standalone_complete_appears_in_ordered():
    r = BlockReducer()
    blk = r.apply(StreamEvent(type="block.complete", block_id="solo",
                              data={"type": "paragraph", "text": "hi"}))
    assert blk is not None and blk.state == "complete"
    assert [b.block_id for b in r.ordered()] == ["solo"]


def test_start_update_truncation_marked():
    r = BlockReducer(max_text=5)
    r.apply(StreamEvent(type="block.start", block_id="x",
                        data={"type": "markdown", "text": "a" * 10}))
    assert r.blocks["x"].truncated is True
    r2 = BlockReducer(max_text=5)
    r2.apply(StreamEvent(type="block.update", block_id="y",
                         data={"type": "markdown", "text": "b" * 10}))
    assert r2.blocks["y"].truncated is True
