import csv
import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.v3_schema import validate_jsonl
from rama_slm.data.v3_tsv import TSVImportError, convert_qa_tsv


class RamaV3TSVImportTests(unittest.TestCase):
    def test_converts_tsv_rows_without_promoting_legacy_splits_or_eligibility(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            input_path = root / "ramai01.tsv"
            with input_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=[
                        "input", "output", "record_id", "split", "language",
                        "topic", "task_operation", "tags", "source_location",
                    ],
                    delimiter="\t",
                    lineterminator="\n",
                )
                writer.writeheader()
                writer.writerow({
                    "input": "Question one?",
                    "output": "Answer one.",
                    "record_id": "RAMA_1",
                    "split": "test",
                    "language": "en",
                    "topic": "ethics",
                    "task_operation": "",
                    "tags": "care; none; virtue",
                    "source_location": "https://example.org/source",
                })
                writer.writerow({
                    "input": "Question two?",
                    "output": "Answer two.",
                    "record_id": "RAMA_2",
                    "split": "train",
                    "language": "en",
                    "topic": "logic",
                    "task_operation": "explanatory",
                    "tags": "",
                    "source_location": "Original synthesis created for Rama training",
                })
            output_path = root / "out" / "knowledge.jsonl"

            result = convert_qa_tsv(input_path, output_path)
            records = [
                json.loads(line)
                for line in output_path.read_text(encoding="utf-8").splitlines()
            ]

            self.assertTrue(result["valid"])
            self.assertEqual(result["records"], 2)
            self.assertTrue(validate_jsonl(output_path)["valid"])
            self.assertEqual([record["record_type"] for record in records], ["knowledge.qa"] * 2)
            self.assertEqual(records[0]["content"]["question"], "Question one?")
            self.assertEqual(records[0]["content"]["answer"], "Answer one.")
            self.assertEqual(records[0]["classification"]["tags"], ["care", "virtue"])
            self.assertEqual(records[0]["provenance"]["sources"][0]["source_type"], "url")
            self.assertEqual(records[1]["provenance"]["sources"][0]["source_type"], "legacy_source_location")
            self.assertEqual(records[0]["extensions"]["legacy_fields"]["split"], "test")
            self.assertNotIn("split", records[0]["dataset"])
            self.assertTrue(all(record["quality"]["status"] == "unreviewed" for record in records))
            self.assertTrue(all(record["provenance"]["rights_status"] == "unknown" for record in records))
            self.assertTrue(all(not record["eligibility"]["sft"]["eligible"] for record in records))
            with self.assertRaises(FileExistsError):
                convert_qa_tsv(input_path, output_path)

    def test_rejects_empty_qa_rows_without_creating_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            input_path = root / "ramai01.tsv"
            input_path.write_text("input\toutput\nQuestion?\t\n", encoding="utf-8")
            output_path = root / "knowledge.jsonl"
            with self.assertRaisesRegex(TSVImportError, "empty"):
                convert_qa_tsv(input_path, output_path)
            self.assertFalse(output_path.exists())


if __name__ == "__main__":
    unittest.main()
