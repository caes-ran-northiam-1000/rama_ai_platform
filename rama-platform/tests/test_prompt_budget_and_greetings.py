"""Prompts must fit the server's context window, and greetings must not depend on the model."""
import asyncio
import threading

from rama_server.llm.base import ChatMessage
from rama_server.rag.pipeline import (
    AnswerPipeline,
    AnswerRequest,
    CHARS_PER_TOKEN,
    _canned_reply,
    _est_tokens,
    fit_prompt,
)


class _RecordingModels:
    embedder = None

    def __init__(self, answer="Entropy is a measure of disorder [K1]."):
        self.answer = answer
        self.calls = []

    def status(self):
        return {}

    async def stream(self, messages, params, cancel):
        self.calls.append((messages, params))
        if messages[-1].content.startswith("Suggest zero to five"):
            yield "NO_SUGGESTIONS"
            return
        yield self.answer

    async def embed(self, texts):
        return None


def _big_records(n=8, size=2400):
    return [{"cite_id": f"K{i}", "document_name": f"doc{i}.txt",
             "text": ("evidence sentence about entropy. " * (size // 32)),
             "rrf_score": 0.1} for i in range(1, n + 1)]


def _run(question, models, records=None, history=None, ctx=4096):
    pipeline = AnswerPipeline(index=None, models=models,
                              settings_raw={"generation": {"context_length": ctx, "max_new_tokens": 1024}})

    async def retrieve(*args, **kwargs):
        return (records or [], {"backend": "test", "coverage": {"missing": []}})

    pipeline.retrieve = retrieve

    async def collect():
        return [e async for e in pipeline.run(
            AnswerRequest(question=question, collection_ids=["c"] if records else [],
                          history=history or []),
            threading.Event())]

    return asyncio.run(collect())


def test_plain_greeting_gets_fixed_reply_without_calling_the_model():
    models = _RecordingModels(answer="Some improvised answer about Hindu mythology.")
    events = _run("hi", models)
    tokens = "".join(e["text"] for e in events if e["type"] == "token")
    assert tokens == _canned_reply("hi")
    assert "mythology" not in tokens
    assert models.calls == []


def test_non_greeting_still_reaches_the_model():
    models = _RecordingModels()
    _run("What does the source say about entropy in closed systems?", models, records=_big_records(2, 400))
    answer_calls = [c for c in models.calls if not c[0][-1].content.startswith("Suggest zero to five")]
    assert len(answer_calls) == 1


def test_long_grounded_prompt_fits_the_context_window():
    models = _RecordingModels()
    history = [{"role": "user" if i % 2 == 0 else "assistant",
                "content": "earlier discussion about entropy " * 200} for i in range(20)]
    events = _run("What does the source say about entropy in closed systems?", models,
                  records=_big_records(8, 2400), history=history)
    messages, params = models.calls[0]
    assert _est_tokens(messages) + params.max_new_tokens <= 4096
    assert params.max_new_tokens >= 64
    sources = next(e for e in events if e["type"] == "sources")
    prompt_text = messages[0].content
    shown = [r["cite_id"] for r in sources["records"]]
    assert all(f"[{cid}]" in prompt_text for cid in shown)  # sources list only what the model saw


def test_fit_prompt_drops_history_before_records():
    recs = _big_records(4, 2000)
    req = AnswerRequest(question="q?")

    def build(rs, rq, hist):
        return [ChatMessage("system", ("x" * 2000) + hist + "".join(r["text"] for r in rs)),
                ChatMessage("user", rq.question)]

    budget = _est_tokens(build(recs, req, "h" * 3000)) - 500
    messages, kept, _req, hist, steps = fit_prompt(build, recs, req, "h" * 3000, budget)
    assert steps == ["history"]
    assert hist == ""
    assert len(kept) == 4
    assert _est_tokens(messages) <= budget


def test_fit_prompt_trims_records_when_history_is_not_enough():
    recs = _big_records(6, 2000)
    req = AnswerRequest(question="q?")

    def build(rs, rq, hist):
        return [ChatMessage("system", "".join(r["text"] for r in rs)), ChatMessage("user", rq.question)]

    budget = 2 * 2000 // CHARS_PER_TOKEN + 50
    messages, kept, _req, _hist, steps = fit_prompt(build, recs, req, "", budget)
    assert "records" in steps
    assert len(kept) < 6 and len(kept) >= 1
    assert _est_tokens(messages) <= budget


def test_fit_prompt_can_drop_the_last_record_to_fit():
    recs = _big_records(1, 9000)
    req = AnswerRequest(question="q?")

    def build(rs, rq, hist):
        body = "".join(r["text"] for r in rs) if rs else "No records."
        return [ChatMessage("system", body), ChatMessage("user", rq.question)]

    messages, kept, _req, _hist, steps = fit_prompt(build, recs, req, "", 100)
    assert kept == []
    assert "records" in steps
    assert _est_tokens(messages) <= 100


def test_fit_prompt_removes_personal_context_before_truncating_system():
    req = AnswerRequest(question="q?", memories=["likes concise answers " * 50])

    def build(rs, rq, hist):
        mem = "".join(rq.memories)
        return [ChatMessage("system", mem + "s" * 1000), ChatMessage("user", rq.question)]

    budget = 1100 // CHARS_PER_TOKEN + 40
    messages, _recs, rq, _hist, steps = fit_prompt(build, [], req, "", budget)
    assert "personal_context" in steps
    assert "system_truncated" not in steps
    assert rq.memories == []


def test_overlong_question_returns_an_error_without_calling_the_model():
    models = _RecordingModels()
    events = _run("q" * 2000, models, ctx=512)
    error = next(event for event in events if event["type"] == "error")
    assert "too long" in error["error"]
    assert models.calls == []
