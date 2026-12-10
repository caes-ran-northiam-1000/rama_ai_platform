import csv
import json
import tempfile
import unittest
from pathlib import Path

from rama_data_analysis.combinator import combine_datasets, read_schema0_inputs
from rama_slm.data.schema0 import validate_record


class CombinatorSchema0Tests(unittest.TestCase):
    def _write_tsv(self, path: Path, fields: tuple[str, ...], rows: list[tuple[str, ...]]) -> None:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
            writer.writerow(fields)
            writer.writerows(rows)

    def test_combines_qa_and_conversation_as_canonical_schema0_jsonl(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            qa_path = root / "qa.tsv"
            conversation_path = root / "conversation.tsv"
            self._write_tsv(
                qa_path,
                ("record_type", "record_id", "question", "answer", "context",
                 "language", "topic", "tags", "source_location"),
                [("knowledge.qa", "qa-1", "Question?", "Answer.", "", "en",
                  "topic", "tag one; tag two", "source")],
            )
            self._write_tsv(
                conversation_path,
                ("record_type", "record_id", "question", "answer", "context",
                 "messages", "language", "topic", "tags", "source_location"),
                [("conversation.sft", "chat-1", "", "", "",
                  json.dumps([
                      {"role": "user", "content": "Hello?"},
                      {"role": "assistant", "content": "Hello."},
                  ]),
                  "", "", "[]", "")],
            )
            output = root / "combined.jsonl"

            summary = combine_datasets((qa_path, conversation_path), output)
            result = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]

            self.assertEqual(summary["records"], 2)
            self.assertEqual(summary["knowledge_qa"], 1)
            self.assertEqual(summary["conversation_sft"], 1)
            self.assertEqual(result[0]["tags"], ["tag one", "tag two"])
            self.assertIsNone(result[1]["language"])
            self.assertNotIn("_combinator", result[0])
            self.assertNotIn("question", result[1])
            self.assertTrue(all(not validate_record(record) for record in result))

            namespaced = root / "namespaced.jsonl"
            combine_datasets((qa_path, conversation_path), namespaced, namespace_ids=True)
            namespaced_records = [
                json.loads(line) for line in namespaced.read_text(encoding="utf-8").splitlines()
            ]
            self.assertTrue(namespaced_records[0]["record_id"].startswith("SRC0001-"))
            self.assertTrue(namespaced_records[1]["record_id"].startswith("SRC0002-"))

    def test_accepts_rama_compatibility_schema_with_question_answer_and_messages(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "rama_compat.tsv"
            self._write_tsv(
                path,
                ("record_type", "record_id", "question", "answer", "context",
                 "messages", "language", "topic", "tags", "source_location"),
                [
                    ("conversation.sft", "conv_000001", "Hi", "Hi there!", "",
                     json.dumps([
                         {"role": "user", "content": "Hi"},
                         {"role": "assistant", "content": "Hi there!"},
                     ]), "en", "greeting", "[\"greeting\"]", ""),
                ],
            )
            records, sources, repairs, issues = read_schema0_inputs(path)
            self.assertEqual(issues, [])
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["record_type"], "conversation.sft")
            self.assertEqual(records[0]["messages"][0]["content"], "Hi")
            self.assertEqual(len(repairs), 0)
            self.assertEqual(len(sources), 1)

    def test_recovers_misspelled_types_and_split_answer_with_audit_notes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "recovery.tsv"
            self._write_tsv(
                path,
                ("record_type", "record_id", "question", "answer", "context",
                 "language", "topic", "tags", "source_location"),
                [
                    ("knowledge.qa", "RAMA_70", "What is Daoism?", "Initial answer.",
                     "", "en", "daoism", "", "source"),
                    ("ide " + ("continued explanation " * 60), "RAMA_71", "en", "daoism",
                     "philosophy", "https://example.test", "", "", "source"),
                    ("knowledgknowledge.qa", "RAMA_94", "What is induction?",
                     "It reasons from evidence.", "", "en", "logic", "", "source"),
                ],
            )

            records, sources, repairs, issues = read_schema0_inputs(path)

            self.assertEqual(issues, [])
            self.assertEqual(len(records), 2)
            self.assertIn("continued explanation", records[0]["answer"])
            self.assertEqual(records[1]["record_type"], "knowledge.qa")
            self.assertEqual(len(repairs), 2)
            self.assertEqual(len(sources), 1)

    def test_invalid_input_does_not_replace_existing_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            good = root / "good.jsonl"
            bad = root / "bad.jsonl"
            output = root / "existing.jsonl"
            good.write_text(
                json.dumps({"record_type": "knowledge.qa", "question": "Q", "answer": "A"}) + "\n",
                encoding="utf-8",
            )
            bad.write_text(json.dumps({"record_type": "other.type"}) + "\n", encoding="utf-8")
            output.write_text("keep existing output\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "unsupported record_type"):
                combine_datasets((good, bad), output)
            self.assertEqual(output.read_text(encoding="utf-8"), "keep existing output\n")

    def test_clean_faults_excludes_invalid_rows_without_modifying_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_a = root / "mixed.tsv"
            source_b = root / "valid.tsv"
            output = root / "cleaned.jsonl"
            self._write_tsv(
                source_a,
                ("record_type", "record_id", "question", "answer"),
                [
                    ("knowledge.qa", "good-1", "Question?", "Answer."),
                    ("other.type", "bad-1", "Bad row", ""),
                ],
            )
            self._write_tsv(
                source_b,
                ("record_type", "record_id", "question", "answer"),
                [("knowledge.qa", "good-2", "Second?", "Second answer.")],
            )
            original_a = source_a.read_bytes()
            original_b = source_b.read_bytes()

            summary = combine_datasets((source_a, source_b), output, clean_faults=True)
            records = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]

            self.assertEqual(summary["records"], 2)
            self.assertEqual(summary["invalid_rows_removed"], 1)
            self.assertEqual(len(summary["removed_faults"]), 1)
            self.assertEqual([record["record_id"] for record in records], ["good-1", "good-2"])
            self.assertTrue(all(not validate_record(record) for record in records))
            self.assertEqual(source_a.read_bytes(), original_a)
            self.assertEqual(source_b.read_bytes(), original_b)

    def test_requires_two_sources_and_jsonl_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "one.jsonl"
            source.write_text(
                json.dumps({"record_type": "knowledge.qa", "question": "Q", "answer": "A"}) + "\n",
                encoding="utf-8",
            )
            second = Path(temporary) / "two.jsonl"
            second.write_text(
                json.dumps({"record_type": "knowledge.qa", "question": "Q2", "answer": "A2"}) + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "at least two"):
                combine_datasets((source,), Path(temporary) / "output.jsonl")
            with self.assertRaisesRegex(ValueError, ".jsonl"):
                combine_datasets((source, second), Path(temporary) / "output.json")


if __name__ == "__main__":
    unittest.main()
