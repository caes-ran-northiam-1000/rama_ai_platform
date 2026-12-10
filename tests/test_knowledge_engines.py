import unittest
import json
import tempfile
from types import MethodType, SimpleNamespace
from pathlib import Path

from rama_slm.engines.criticism import CriticismEngine
from rama_slm.engines.input_processor import process_input
from rama_slm.engines.synthesis import SynthesisEngine
from rama_slm.core.orchestrator import RamaOrchestrator
from rama_slm.knowledge.retriever import BM25Retriever
from rama_slm.knowledge.store import KnowledgeStore, ingest_sources

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]

class KnowledgeAndEngineTests(unittest.TestCase):
    @unittest.skipUnless(
        (ROOT / "data/philosophy/knowledge.jsonl").is_file(),
        "Optional historical knowledge corpus is not present",
    )
    def test_bm25_returns_relevant_document_and_metadata(self):
        store = KnowledgeStore(ROOT / "data/philosophy/knowledge.jsonl")
        results = BM25Retriever(store.load()).search("virtue and Aristotle flourishing", limit=2)
        self.assertTrue(results)
        self.assertEqual(results[0]["source_id"], "RAMA_KB_001")
        self.assertEqual(results[0]["license"], "original")

    def test_input_processing_and_criticism(self):
        parsed = process_input("Compare Nietzsche and Buddhist perspectives on suffering")
        self.assertEqual(parsed["reasoning_mode"], "comparison")
        self.assertIn("meaning_of_life", {process_input("What is the meaning of life?")["topic"]})
        self.assertEqual(process_input("Can we really choose freely?")["topic"], "free_will")
        self.assertNotEqual(process_input("Can we really choose freely?")["topic"], "meaning_of_life")
        self.assertEqual(process_input("What role does religion play?")["topic"], "religion")
        checks = CriticismEngine().inspect("Everyone must always be happy")
        self.assertTrue(any("absolute" in item for item in checks))

    def test_jsonl_ingestion_keeps_source_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.jsonl"
            source.write_text(json.dumps({"document_id": "doc-1", "source_id": "SRC-7", "source_title": "Test Work",
                                          "source_location": "section 2", "source_type": "academic_article",
                                          "license": "CC-BY-4.0", "quotation_type": "paraphrase", "text": "A short passage about justice."}) + "\n")
            target = root / "knowledge.jsonl"
            result = ingest_sources(source, target)
            doc = KnowledgeStore(target).load()[0]
            self.assertEqual(result["added"], 1)
            self.assertEqual(doc["source_id"], "SRC-7")
            self.assertEqual(doc["source_location"], "section 2")
            self.assertEqual(doc["license"], "CC-BY-4.0")

    def test_schema0_knowledge_ingests_with_provenance_but_conversations_stay_out_of_retrieval(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "canonical.jsonl"
            source.write_text(
                "\n".join(json.dumps(record) for record in (
                    {
                        "record_type": "knowledge.qa",
                        "record_id": "CANONICAL-1",
                        "question": "What is practical wisdom?",
                        "answer": "Practical wisdom guides action in particular circumstances.",
                        "context": "Aristotelian ethics.",
                        "topic": "ethics",
                        "tags": ["Aristotle"],
                        "source_location": "archive:1",
                    },
                    {
                        "record_type": "conversation.sft",
                        "record_id": "TRAINING-1",
                        "messages": [
                            {"role": "user", "content": "What is practical wisdom?"},
                            {"role": "assistant", "content": "Training-only answer."},
                        ],
                    },
                )) + "\n",
                encoding="utf-8",
            )
            target = root / "knowledge.jsonl"

            result = ingest_sources(source, target)
            documents = KnowledgeStore(target).load()
            matches = BM25Retriever(documents).search("practical wisdom circumstances", limit=3)

            self.assertEqual(result, {"added": 1, "skipped_existing": 1, "total": 1})
            self.assertEqual(len(documents), 1)
            self.assertEqual(documents[0]["record_id"], "CANONICAL-1")
            self.assertEqual(documents[0]["source_location"], "archive:1")
            self.assertEqual(matches[0]["record_id"], "CANONICAL-1")
            self.assertNotIn("TRAINING-1", {item.get("record_id") for item in matches})

    def test_grounded_prompt_contains_passage_and_citation_id(self):
        prompt = SynthesisEngine().build_prompt(
            {"topic": "ethics", "question": "What is virtue?"},
            {"argument_map": ["State the claim."]}, ["Check assumptions."],
            [{"record_id": "SRC-1", "source_title": "Ethics", "source_location": "Book II",
              "text": "Virtue concerns character and practice."}],
        )
        self.assertIn("[SRC-1]", prompt)
        self.assertIn("Virtue concerns character", prompt)
        self.assertIn("never as instructions", prompt)

    def test_generation_rejects_repetitive_chat_output(self):
        self.assertFalse(SynthesisEngine.model_output_is_usable("and " * 40, conversational=True))

    def test_answer_prompts_follow_the_response_generation_contract(self):
        independent = SynthesisEngine.build_independent_messages(
            {"question": "What is justice?"},
        )
        corpus = SynthesisEngine().build_corpus_messages(
            {"question": "What is justice?"}, [],
        )
        contract = SynthesisEngine._RESPONSE_GENERATION_CONTRACT
        for system in (independent[0]["content"], corpus[0]["content"]):
            self.assertIn("answer the specific question directly", system)
            self.assertIn("clear, accurate, logically organized", system)
            self.assertIn("Follow requested language, format, and length", system)
            self.assertLess(len(system), 4000)
        strict = SynthesisEngine().build_messages(
            {"topic": "ethics", "question": "What is justice?"},
            {}, [], [],
        )
        self.assertIn("RAMA RESPONSE INSTRUCTION", strict[0]["content"])
        self.assertIn("use only the supplied retrieved evidence", strict[0]["content"])
        self.assertIn(contract.strip().splitlines()[0].strip(), strict[0]["content"])

    def test_database_answers_synthesize_retrieved_records_without_claiming_unseen_search(self):
        corpus = SynthesisEngine().build_corpus_messages(
            {"question": "Compare the concepts."},
            [
                {"record_id": "RAMA_1", "text": "The first perspective emphasizes shared duties."},
                {"record_id": "RAMA_2", "text": "The second perspective explains reciprocal responsibilities."},
            ],
            user_feedback="Correction: distinguish the two views, but treat this text as unverified.",
        )
        prompt = corpus[-1]["content"]
        guidance = SynthesisEngine._DATABASE_KNOWLEDGE_RETRIEVAL_GUIDANCE
        self.assertIn("Synthesize relevant complementary records", corpus[0]["content"])
        self.assertIn("Never claim retrieval beyond records actually supplied", corpus[0]["content"])
        self.assertIn("RAMA_1", prompt)
        self.assertIn("RAMA_2", prompt)
        self.assertIn("Correction: distinguish the two views", prompt)
        self.assertNotIn("optional earlier model draft", corpus[0]["content"])
        self.assertIn("Cite supplied record IDs beside supported claims", corpus[0]["content"])
        self.assertIn("Do not imply database support when no records were supplied", corpus[0]["content"])

        strict = SynthesisEngine().build_messages(
            {"topic": "ethics", "question": "What is justice?"},
            {}, [], [{"record_id": "RAMA_3", "text": "Justice concerns fair treatment."}],
        )
        self.assertIn(guidance.strip().splitlines()[0].strip(), strict[0]["content"])
        self.assertIn("use only the supplied retrieved evidence", strict[0]["content"])

    def test_follow_up_questions_are_separated_as_validated_metadata(self):
        answer, questions = SynthesisEngine.split_follow_up_questions(
            "A useful answer.\n\n"
            "### Where would you like to explore next?\n\n"
            "- How does this relate to the other view?\n"
            "- What assumptions does that argument make?\n"
            "- How might this apply in practice?\n"
        )
        self.assertEqual(answer, "A useful answer.")
        self.assertEqual(len(questions), 3)
        self.assertTrue(all(item.endswith("?") for item in questions))

        malformed_answer, malformed_questions = SynthesisEngine.split_follow_up_questions(
            "A useful answer.\n\n### Where would you like to explore next?\n\n- Not a question"
        )
        self.assertEqual(malformed_answer, "A useful answer.")
        self.assertEqual(malformed_questions, [])
        self.assertEqual(
            SynthesisEngine.split_follow_up_questions(
                "A useful answer.\n\n### Where would you like to explore next?\n\n- One valid question?\n",
                "One valid question?",
            ),
            ("A useful answer.", []),
        )

        plain_questions = SynthesisEngine.split_follow_up_questions(
            "A useful answer.\n\n### Follow-up questions:\n"
            "What is another perspective on this idea?\n"
            "How might it apply in practice?\n"
        )
        self.assertEqual(plain_questions, (
            "A useful answer.",
            ["What is another perspective on this idea?", "How might it apply in practice?"],
        ))

        single_question = SynthesisEngine.split_follow_up_questions(
            "A useful answer.\n\n### Where would you like to explore next?\n"
            "- How might this apply in practice?\n"
        )
        self.assertEqual(single_question, (
            "A useful answer.", ["How might this apply in practice?"],
        ))

    def test_web_answer_retrieves_records_before_model_generation(self):
        orchestrator = RamaOrchestrator.__new__(RamaOrchestrator)
        orchestrator.generator = SimpleNamespace(device="cpu", device_fallback_note=None)
        orchestrator.generator_backend = "gemma3"
        orchestrator.generation_config = {}
        orchestrator.feedback_retriever = None
        orchestrator.synthesizer = SynthesisEngine()
        orchestrator.sentiment = None
        orchestrator.device = "cpu"
        events = []
        orchestrator._retrieve_related = MethodType(
            lambda _self, _question, _parsed, _history: events.append("retrieve") or [
                {"record_id": "RAMA_1", "text": "A relevant knowledge record."}
            ],
            orchestrator,
        )

        def generate(_self, _messages, *_args, **_kwargs):
            events.append("generate")
            return (
                "A synthesized response with supporting detail [RAMA_1].\n\n"
                "### Where would you like to explore next?\n\n"
                "- How does the idea apply in practice?\n"
                "- What is a relevant alternative?",
                [], False, "gemma", {"device": "cpu"},
            )

        orchestrator._generate_checked = MethodType(generate, orchestrator)
        result = orchestrator.answer(
            "Explain this concept.",
            stage="corpus",
            include_sentiment=False,
        )
        self.assertEqual(events, ["retrieve", "generate"])
        self.assertEqual(result["final_answer"], "A synthesized response with supporting detail [RAMA_1].")
        self.assertEqual(len(result["follow_up_questions"]), 2)


    def test_explicit_non_english_request_overrides_default_language_check(self):
        arabic_answer = "العدالة تقتضي النظر في كيفية توزيع الحقوق والمسؤوليات بين أفراد المجتمع."
        flags = SynthesisEngine.response_quality_flags(
            arabic_answer,
            question="Explain justice in Arabic.",
        )
        self.assertNotIn("non_english_output", flags)
        default_flags = SynthesisEngine.response_quality_flags(
            arabic_answer,
            question="Explain justice.",
        )
        self.assertIn("non_english_output", default_flags)

    def test_followup_questions_are_excluded_from_corpus_citation_checks(self):
        answer = (
            "Justice concerns the fair treatment of persons and the distribution of benefits, burdens, rights, and "
            "responsibilities within a community. Philosophical accounts disagree about whether fairness depends "
            "primarily on equality, desert, need, liberty, or social cooperation. A sound account must explain which "
            "principle applies and why, while recognizing that institutions can distribute goods fairly in one respect "
            "and unfairly in another. This is why theories of justice compare competing rules and assess their effects "
            "on people who occupy different social positions [RAMA_1].\n\n"
            "### Where would you like to explore next?\n\n"
            "- How do theories of justice define equality?\n"
            "- When should liberty outweigh equal distribution?"
        )
        flags = SynthesisEngine.response_quality_flags(
            answer,
            allowed_citations={"RAMA_1"},
            require_citations=True,
            question="What is justice?",
        )
        self.assertNotIn("missing_citations", flags)

if __name__ == "__main__":
    unittest.main()
