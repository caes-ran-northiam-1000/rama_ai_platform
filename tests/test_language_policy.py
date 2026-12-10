import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.engines.language_policy import (
    check_english_output,
    extract_document_language,
    is_english_document,
)
from rama_slm.engines.synthesis import SynthesisEngine
from rama_slm.knowledge.retriever import BM25Retriever, SQLiteFTSRetriever, build_search_index
from rama_slm.knowledge.store import KnowledgeStore, ingest_sources


class EnglishOnlyPolicyTests(unittest.TestCase):
    def test_reads_legacy_context_language(self):
        document = {"context": "language: en\ntopic: daoism", "text": "English text"}
        self.assertEqual(extract_document_language(document), "en")
        self.assertTrue(is_english_document(document))

    def test_explicit_non_english_record_is_excluded(self):
        document = {"context": "language: bn\ntopic: philosophy", "text": "বাংলা লেখা"}
        self.assertFalse(is_english_document(document))

    def test_unknown_language_is_preserved(self):
        self.assertTrue(is_english_document({"text": "Older record without language metadata"}))

    def test_nil_language_is_treated_as_unknown(self):
        self.assertTrue(is_english_document({"language": "Nil", "text": "Legacy record"}))

    def test_non_latin_output_is_rejected(self):
        accepted, reason = check_english_output("This is an English answer. বাংলা লেখা আছে.")
        self.assertFalse(accepted)
        self.assertEqual(reason, "non_latin_script")

    def test_english_output_is_accepted(self):
        accepted, _reason = check_english_output(
            "A meaningful life can involve relationships, purposeful work, learning, and care for others."
        )
        self.assertTrue(accepted)

    def test_quality_flags_include_language_failure(self):
        flags = SynthesisEngine.response_quality_flags(
            "A useful English sentence with enough detail to answer. বাংলা লেখা আছে."
        )
        self.assertIn("non_english_output", flags)

    def test_bm25_excludes_explicit_non_english_but_keeps_unknown(self):
        retriever = BM25Retriever([
            {"document_id": "en1", "context": "language: en", "text": "Aristotle discusses virtue and human flourishing."},
            {"document_id": "bn1", "context": "language: bn", "text": "Aristotle philosophy বাংলা লেখা"},
            {"document_id": "unknown1", "text": "Virtue and flourishing in human life."},
        ])
        ids = {item["document_id"] for item in retriever.search("Aristotle virtue flourishing", limit=10)}
        self.assertNotIn("bn1", ids)
        self.assertIn("en1", ids)
        self.assertIn("unknown1", ids)

    def test_ingestion_preserves_language_and_sqlite_reads_legacy_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.jsonl"
            store = root / "knowledge.jsonl"
            index = root / "knowledge.sqlite"
            source.write_text(
                json.dumps({
                    "document_id": "r1", "question": "What is virtue?",
                    "language": "en", "text": "Virtue is a stable disposition."
                }) + "\n",
                encoding="utf-8",
            )
            ingest_sources(source, store)
            loaded = KnowledgeStore(store).load()
            self.assertEqual(loaded[0]["language"], "en")
            build_search_index(store, index)
            results = SQLiteFTSRetriever(index).search("virtue disposition", limit=5)
            self.assertTrue(results)
            self.assertEqual(results[0]["language"], "en")


if __name__ == "__main__":
    unittest.main()
