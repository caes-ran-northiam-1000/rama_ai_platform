import csv
import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.prepare import prepare_dataset
from rama_slm.data.schema import FIELDS, validate_tsv
from rama_slm.training.common import read_jsonl

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "data/raw/rama0.tsv"

@unittest.skipUnless(SAMPLE.is_file(), "Optional historical rama0.tsv source is not present")
class SchemaTests(unittest.TestCase):
    def test_sample_is_valid_and_has_exact_header(self):
        report = validate_tsv(SAMPLE)
        self.assertTrue(report.valid, report.errors)
        self.assertEqual(len(FIELDS), 24)
        self.assertEqual(len(report.rows), 670)

    def test_invalid_controlled_label_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "bad_label.tsv"
            with SAMPLE.open("r", encoding="utf-8", newline="") as source:
                rows = list(csv.reader(source, delimiter="\t"))
            rows[1][FIELDS.index("stance")] = "maybe"
            with target.open("w", encoding="utf-8", newline="") as output:
                csv.writer(output, delimiter="\t", lineterminator="\n").writerows(rows)
            report = validate_tsv(target)
            self.assertFalse(report.valid)
            self.assertTrue(any("invalid stance" in error for error in report.errors))

    def test_prepare_keeps_validation_out_of_train_files(self):
        with tempfile.TemporaryDirectory() as temp:
            counts = prepare_dataset(SAMPLE, temp)
            self.assertEqual(counts["domain_train"], 41)
            self.assertEqual(counts["pretraining_train"], 0)
            self.assertEqual(counts["instruction_train"], 604)
            self.assertEqual(counts["validation"], 10)
            train_files = [Path(temp) / name for name in ("domain_train.jsonl", "pretraining_train.jsonl", "instruction_train.jsonl")]
            ids = [json.loads(line)["record_id"] for path in train_files for line in path.read_text().splitlines() if line]
            self.assertTrue(all(record_id.startswith("RAMA_") for record_id in ids))
            held_out = [json.loads(line) for line in (Path(temp) / "validation.jsonl").read_text().splitlines()]
            source_ids = {item["metadata"]["source_id"] for item in held_out}
            self.assertTrue(source_ids)
            with self.assertRaises(ValueError):
                read_jsonl(Path(temp) / "validation.jsonl", allowed_splits={"train"})
            manifest = json.loads((Path(temp) / "manifest.json").read_text())
            self.assertEqual(len(manifest["records"]["validation"]), 10)

    def test_header_order_is_strict(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "bad.tsv"
            content = SAMPLE.read_text(encoding="utf-8").splitlines()
            content[0] = "\t".join(reversed(FIELDS))
            target.write_text("\n".join(content) + "\n", encoding="utf-8")
            report = validate_tsv(target)
            self.assertFalse(report.valid)
            self.assertIn("24 agreed fields", report.errors[0])

if __name__ == "__main__":
    unittest.main()
