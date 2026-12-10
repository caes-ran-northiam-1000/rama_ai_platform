"""Streaming draft reconciliation and replacement behavior."""
import asyncio
import threading

from rama_server.rag.pipeline import (
    AnswerPipeline,
    AnswerRequest,
    StreamingDraft,
    _META_LINE_RE,
    _clean_generated_answer,
)


def _final_of(text: str, question: str, allowed: set[str]) -> str:
    kept = "\n".join(line for line in text.strip().split("\n") if not _META_LINE_RE.match(line))
    return _clean_generated_answer(kept, question, allowed)


def _stream(text: str, size: int, question: str = "Q?", allowed=frozenset({"K1"})):
    draft = StreamingDraft(question, set(allowed))
    shown = "".join(draft.push(text[i:i + size]) for i in range(0, len(text), size))
    final = _final_of(text, question, set(allowed))
    return shown, draft.finish(final), final, draft


def test_streamed_paragraphs_reconcile_with_final_answer():
    text = "Free will is debated.\n\nCompatibilists accept determinism [K1].\n\nIncompatibilists disagree."
    shown, tail, final, draft = _stream(text, 3)
    assert not draft.diverged
    assert (shown + tail).replace("\n\n\n", "\n\n") == final


def test_stage_directions_prefixes_and_bad_citations_are_not_streamed():
    text = "Answer: The point.\n\n[The response continues...]\n\nSecond paragraph cites [K9] wrongly."
    shown, tail, final, _ = _stream(text, 5)
    visible = shown + tail
    assert "[The response continues" not in visible
    assert "Answer:" not in visible
    assert "[K9]" not in visible
    assert visible == final


def test_markdown_table_and_code_fence_are_held_until_resolved():
    text = ("Intro.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nAfter.\n\n"
            "```python\nprint('a')\n\nprint('b')\n```\n\nDone.")
    shown, tail, final, draft = _stream(text, 4)
    assert not draft.diverged
    assert "| 1 | 2 |" not in shown + tail
    assert (shown + tail).strip() == final.strip()


def test_empty_stream_falls_back_to_final_answer():
    draft = StreamingDraft("q", set())
    assert draft.push("") == ""
    assert draft.finish("hello") == "hello"


def test_divergence_is_flagged_and_sends_nothing_more():
    draft = StreamingDraft("q", set())
    draft.push("Alpha paragraph here.\n\n")
    assert draft.finish("Completely different text") == ""
    assert draft.diverged


class _DraftModel:
    """Streams a fixed draft in small pieces, like a real backend."""

    embedder = None

    def __init__(self, draft: str):
        self.draft = draft

    def status(self):
        return {}

    async def stream(self, messages, params, cancel):
        if messages[-1].content.startswith("Suggest zero to five"):
            yield "NO_SUGGESTIONS"
            return
        for i in range(0, len(self.draft), 9):
            yield self.draft[i:i + 9]

    async def embed(self, texts):
        return None


def _run_pipeline(draft: str, question: str):
    pipeline = AnswerPipeline(index=None, models=_DraftModel(draft), settings_raw={})

    async def retrieve(*args, **kwargs):
        return ([], {"backend": "test", "coverage": {"missing": []}})

    pipeline.retrieve = retrieve

    async def collect():
        return [event async for event in pipeline.run(
            AnswerRequest(question=question, collection_ids=[]), threading.Event())]

    return asyncio.run(collect())


def test_pipeline_sends_replace_when_streamed_draft_is_superseded():
    draft = ("Use Filter rows here to narrow it.\n\n"
             "Then the answer is clear.\nExport CSV now.")
    events = _run_pipeline(draft, "Explain the result.")
    replaces = [event for event in events if event["type"] == "replace"]
    done = next(event for event in events if event["type"] == "done")
    assert len(replaces) == 1
    assert replaces[0]["text"] == done["answer"]
    assert "Export CSV" not in replaces[0]["text"]


def test_pipeline_emits_no_replace_when_stream_matches():
    draft = "The beacon was relit in 2019.\n\nIt was noted in two sources."
    events = _run_pipeline(draft, "What happened to the beacon?")
    assert not [event for event in events if event["type"] == "replace"]
    tokens = "".join(event["text"] for event in events if event["type"] == "token")
    done = next(event for event in events if event["type"] == "done")
    assert tokens == done["answer"]
