import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.v2_to_v3 import convert_v2_jsonl
from rama_slm.data.v3_eligibility import calculate_local_training_eligibility
from rama_slm.data.v3_schema import validate_jsonl


class RamaV2JSONLToV3Tests(unittest.TestCase):
    def test_converts_records_preserves_legacy_fields_and_splits(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            input_path = root / "combined.jsonl"
            source_record = {
                "input": "What is justice?",
                "output": "Justice concerns fair treatment and institutions.",
                "schema_version": None,
                "record_id": "SRC-001",
                "split": "test",
                "language": "en",
                "topic": "ethics;political philosophy",
                "task_operation": "explain",
                "quality_metric_status": None,
                "tags": "Plato;Rawls",
                "source_location": None,
                "_combinator": {
                    "source_file": "/source/original.tsv",
                    "source_group": "/source/original.tsv",
                    "source_row": 4,
                    "source_index": 3,
                    "input_format": "tsv",
                },
                "extra_original_field": {"kept": True},
            }
            missing_record = {
                "input": None,
                "output": None,
                "record_id": "SRC-EMPTY",
                "split": "train",
            }
            input_path.write_text(
                "\n".join(json.dumps(item) for item in (source_record, missing_record)) + "\n",
                encoding="utf-8",
            )
            output_dir = root / "converted"

            result = convert_v2_jsonl(input_path, output_dir)
            converted_path = output_dir / "knowledge.jsonl"
            converted = json.loads(converted_path.read_text(encoding="utf-8").splitlines()[0])
            excluded = json.loads((output_dir / "excluded_records.jsonl").read_text(encoding="utf-8"))
            report = json.loads((output_dir / "conversion_report.json").read_text(encoding="utf-8"))

            self.assertTrue(result["validation"]["valid"])
            self.assertEqual(report["input_records"], 2)
            self.assertEqual(report["converted_records"], 1)
            self.assertEqual(report["excluded_records"], 1)
            self.assertEqual(report["conversion_errors"], 0)
            self.assertEqual(converted["record_id"], "SRC-001")
            self.assertEqual(converted["record_type"], "knowledge.qa")
            self.assertEqual(
                converted["extensions"]["training_compatibility"]["profile"],
                "rama.sft.v2.flat",
            )
            self.assertEqual(converted["content"]["question"], source_record["input"])
            self.assertEqual(converted["content"]["answer"], source_record["output"])
            self.assertEqual(converted["content"]["answer_type"], "explain")
            self.assertIn("topic: ethics;political philosophy", converted["content"]["context"])
            self.assertEqual(converted["classification"]["topics"], ["ethics", "political philosophy"])
            self.assertEqual(converted["classification"]["tags"], ["Plato", "Rawls"])
            self.assertIsNone(converted["dataset"]["split"])
            self.assertEqual(converted["extensions"]["legacy_fields"]["split"], "test")
            self.assertEqual(
                converted["extensions"]["legacy_fields"]["_combinator"],
                source_record["_combinator"],
            )
            self.assertEqual(
                converted["extensions"]["legacy_fields"]["extra_original_field"],
                {"kept": True},
            )
            self.assertIsNone(converted["provenance"]["rights_status"])
            self.assertIsNone(converted["provenance"]["verification_status"])
            self.assertEqual(converted["quality"]["status"], "unreviewed")
            self.assertFalse(converted["eligibility"]["sft"]["eligible"])
            self.assertTrue(calculate_local_training_eligibility(converted, "sft")["eligible"])
            self.assertEqual(excluded["reason_codes"], ["missing_question", "missing_answer"])
            self.assertEqual(excluded["source_record"], missing_record)
            self.assertTrue(validate_jsonl(converted_path)["valid"])
            with self.assertRaises(FileExistsError):
                convert_v2_jsonl(input_path, output_dir)

    def test_duplicate_ids_are_excluded_and_malformed_rows_are_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            input_path = root / "combined.jsonl"
            row = {
                "input": "Question?",
                "output": "Answer.",
                "record_id": "DUPLICATE",
                "language": "en",
            }
            input_path.write_text(
                json.dumps(row) + "\n" + json.dumps(row) + "\n" + '{"broken":\n',
                encoding="utf-8",
            )
            output_dir = root / "converted"

            result = convert_v2_jsonl(input_path, output_dir)
            report = json.loads((output_dir / "conversion_report.json").read_text(encoding="utf-8"))
            excluded = [
                json.loads(line)
                for line in (output_dir / "excluded_records.jsonl").read_text(encoding="utf-8").splitlines()
            ]

            self.assertEqual(report["input_records"], 3)
            self.assertEqual(report["converted_records"], 0)
            self.assertEqual(report["excluded_records"], 3)
            self.assertEqual(report["conversion_errors"], 3)
            self.assertEqual(report["duplicate_record_ids"], 2)
            self.assertEqual(report["malformed_json"], 1)
            self.assertFalse(excluded[0]["reason_codes"] == [])
            self.assertTrue(any("raw_line" in item for item in excluded))
            self.assertTrue(result["validation"]["valid"])


if __name__ == "__main__":
    unittest.main()
