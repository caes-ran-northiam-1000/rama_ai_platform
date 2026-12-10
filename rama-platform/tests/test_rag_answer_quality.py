import asyncio
import threading

from rama_server.rag.pipeline import (
    AnswerPipeline,
    AnswerRequest,
    _clean_generated_answer,
    _passes_ranked_relevance_gate,
    _strip_think_blocks,
    build_messages,
)
from rama_server.llm.backends import _disable_embedded_thinking


def test_vector_store_hits_are_not_rejected_for_missing_rrf_scores():
    assert _passes_ranked_relevance_gate([{"vector_score": 0.61}]) == (True, None)
    assert _passes_ranked_relevance_gate([{"rrf_score": 0.003}]) == (False, 0.003)
    assert _passes_ranked_relevance_gate([{"score": 0.02}]) == (True, 0.02)


def test_nonvisual_prompt_omits_artifact_ui_rules_and_requires_grounding():
    request = AnswerRequest(
        question="What does the source say?",
        collection_ids=["collection"],
        ui_capabilities=["table", "chart"],
    )
    record = {
        "cite_id": "K1",
        "document_name": "source.txt",
        "text": "The beacon was relit in 2019.",
    }

    messages = build_messages("You are Rama.", "Answer directly.", [record], request)
    prompt = messages[0].content

    assert "Filter rows" not in prompt
    assert "Interactive artifacts" not in prompt
    assert "Only create a chart" not in prompt
    assert "Do not add unsupported specifics" in prompt
    assert "Cite every material record-supported claim" in prompt


def test_explicit_visual_request_gets_format_rules():
    request = AnswerRequest(
        question="Create a table of the source's dates.",
        ui_capabilities=["table"],
    )

    prompt = build_messages("You are Rama.", "", [], request)[0].content

    assert "Only create a chart" in prompt
    assert "GFM table" in prompt

    informational = AnswerRequest(
        question="What is an interactive table?",
        ui_capabilities=["table"],
    )
    info_prompt = build_messages("You are Rama.", "", [], informational)[0].content
    assert "Only create a chart" not in info_prompt
    assert "GFM table" not in info_prompt


def test_answer_cleanup_removes_drafting_ui_and_invalid_citations():
    raw = (
        "The beacon was relit in 2019 [K1]. [K9]\n"
        "```table\n{\"columns\":[\"Date\"],\"rows\":[[\"2019\"]]}\n```\n"
        "Date | Event\n--- | ---\n2019 | Relit\n"
        "Filter rows\nExport CSV\nExport TSV"
    )

    answer = _clean_generated_answer(raw, "What happened?", {"K1"})

    assert answer == "The beacon was relit in 2019 [K1]."
    assert "The user asks" not in answer
    assert "Export CSV" not in answer
    assert "[K9]" not in answer


def test_answer_cleanup_preserves_legitimate_prose_that_looks_like_drafting():
    prose = "We need to answer this by comparing scheduled and reactive scaling."
    assert _clean_generated_answer(prose, "How does scaling work?", set()) == prose


def test_in_process_gguf_disables_embedded_template_thinking():
    observed = {}

    def embedded_template_handler(**kwargs):
        observed.update(kwargs)
        return "formatted"

    class FakeLlama:
        metadata = {"tokenizer.chat_template": "enable_thinking"}
        chat_format = "chat_template.default"
        chat_handler = None
        _chat_handlers = {"chat_template.default": embedded_template_handler}

    llm = FakeLlama()
    _disable_embedded_thinking(llm)

    assert llm.chat_handler(messages=[]) == "formatted"
    assert observed["enable_thinking"] is False
    assert observed["preserve_thinking"] is False


def test_answer_prompt_forbids_untagged_drafting_and_reports_exact_source_count():
    records = [
        {"cite_id": f"K{i}", "document_name": f"source-{i}.txt",
         "text": f"Evidence record {i}."}
        for i in range(1, 4)
    ]
    request = AnswerRequest(
        question="How might autoscaling change over the next few decades?",
        collection_ids=["collection"],
    )
    pipeline = AnswerPipeline(index=None, models=object(), settings_raw={})
    prompt = build_messages(pipeline.system_prompt, "", records, request)[0].content

    assert "Return only the user-facing answer" in prompt
    assert "We need to answer..." in prompt
    assert "Let's craft..." in prompt
    assert "Now format..." in prompt
    assert "Retrieved knowledge-base record count: exactly 3." in prompt
    assert "same set shown to the user as sources" in prompt
    assert "Do not claim that no records were retrieved." in prompt
    assert "do not present invented labels or speculative technologies as established trends" in prompt


def test_answer_cleanup_preserves_requested_table_and_relevant_ui_labels():
    table = "Date | Event\n--- | ---\n2019 | Relit"
    assert _clean_generated_answer(table, "Create a table of dates.", set()) == table

    ui_answer = "Use Filter rows to search, then Export CSV or Export TSV."
    ui_question = "What do Filter rows, Export CSV, and Export TSV do?"
    assert _clean_generated_answer(ui_answer, ui_question, set()) == ui_answer


def test_think_blocks_are_removed_with_nested_and_unterminated_tags():
    assert _strip_think_blocks(
        "Before <think>private <think>nested</think> thoughts</think> after"
    ) == "Before  after"
    assert _strip_think_blocks("Public </think> answer") == "Public  answer"
    assert _strip_think_blocks("Public <think>private thoughts") == "Public "
    assert _strip_think_blocks("Public <think partial") == "Public "
    assert _strip_think_blocks(
        "<think>We need to write an essay about this.&lt;/think&gt;The answer."
    ) == "The answer."
    assert _strip_think_blocks(
        "&lt;think&gt;private thoughts&lt;/think&gt;Visible answer."
    ) == "Visible answer."
    assert _strip_think_blocks("Public &lt;/think&gt; answer") == "Public  answer"
    assert _strip_think_blocks("Public &lt;think partial") == "Public "
    assert _strip_think_blocks("I think this is useful.") == "I think this is useful."


def test_pipeline_emits_only_cleaned_answer_tokens():
    class FakeModels:
        embedder = None

        def status(self):
            return {"model": "test-model", "backend": "test"}

        async def stream(self, messages, params, cancel):
            if messages[-1].content.startswith("Suggest zero to five"):
                yield "NO_SUGGESTIONS"
            else:
                yield (
                    "<think>Private reasoning must not be emitted.</think>"
                    "The beacon was relit in 2019 [K1].\n"
                    "```table\n{\"columns\":[\"Date\"],\"rows\":[[\"2019\"]]}\n```"
                )

    async def collect():
        pipeline = AnswerPipeline(index=None, models=FakeModels(), settings_raw={})

        async def retrieve(*args, **kwargs):
            return ([{
                "cite_id": "K1",
                "document_name": "source.txt",
                "text": "The beacon was relit in 2019.",
                "rrf_score": 0.1,
            }], {"backend": "test", "coverage": {"missing": []}})

        pipeline.retrieve = retrieve
        events = []
        async for event in pipeline.run(
            AnswerRequest(
                question="What does the source say about the beacon?",
                collection_ids=["collection"],
                history=[
                    {"role": "user", "content": "Earlier beacon context " + ("old " * 1200)}
                    if index % 2 == 0 else
                    {"role": "assistant", "content": "Earlier beacon answer " + ("old " * 1200)}
                    for index in range(20)
                ],
            ),
            threading.Event(),
        ):
            events.append(event)
        return events

    events = asyncio.run(collect())
    answer = next(event["answer"] for event in events if event["type"] == "done")
    tokens = [event["text"] for event in events if event["type"] == "token"]
    done = next(event for event in events if event["type"] == "done")

    # Tokens may now arrive in several pieces; only their concatenation must equal the cleaned answer.
    assert "".join(tokens) == answer
    assert answer == "The beacon was relit in 2019 [K1]."
    assert done["timings"]["planning_ms"] < 1000
    assert done["telemetry"]["stage_ms"]["planning"] < 1000
    assert done["telemetry"]["history_context_chars"] <= 1800
    assert done["telemetry"]["prompt_chars"] < 10_000
