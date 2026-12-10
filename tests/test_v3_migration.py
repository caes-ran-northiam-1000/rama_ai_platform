import csv
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.v3_migration import MigrationError, publish_release, run_dry_run
from rama_slm.data.v3_schema import validate_jsonl


class RamaV3MigrationDryRunTests(unittest.TestCase):
    def test_maps_matching_rows_and_quarantines_provenance_mismatches(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.tsv"
            with source.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
                writer.writerow(["input", "output"])
                writer.writerow(["A question\ncontinued", "A supported answer."])
                writer.writerow(["Another question?", "Another answer."])
                writer.writerow(["", "Answer with no question."])

            with source.open("r", encoding="utf-8", newline="") as handle:
                reader = csv.reader(handle, delimiter="\t")
                next(reader)
                first_row = next(reader)
                first_source_line = reader.line_num
                next(reader)
                next(reader)
                third_source_line = reader.line_num

            def legacy_record(record_id, question, answer, source_row, split):
                return {
                    "input": question,
                    "output": answer,
                    "record_id": record_id,
                    "split": split,
                    "language": "en",
                    "topic": "ethics",
                    "_combinator": {
                        "source_file": str(source),
                        "source_group": str(source),
                        "source_row": source_row,
                        "source_index": 1,
                        "input_format": "tsv",
                    },
                }

            input_path = root / "combined.jsonl"
            input_records = [
                legacy_record("old-1", first_row[0], first_row[1], first_source_line, "train"),
                legacy_record("old-2", "No matching question", "No matching answer", 999, "test"),
                legacy_record("old-3", None, "Answer with no question.", third_source_line, "train"),
            ]
            input_path.write_text(
                "".join(json.dumps(record) + "\n" for record in input_records),
                encoding="utf-8",
            )
            input_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
            source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            report_dir = root / "dry-run"

            report = run_dry_run(input_path, report_dir, source_root=root)

            decisions = [
                json.loads(line)
                for line in (report_dir / "record_decisions.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(report["counts"]["records"], 3)
            self.assertEqual(report["counts"]["mapped"], 1)
            self.assertEqual(report["counts"]["quarantined"], 2)
            self.assertTrue(decisions[0]["source_row_content_match"])
            self.assertEqual(decisions[0]["legacy_split"], "train")
            self.assertEqual(decisions[0]["eligibility_status"], "ineligible_for_all_tasks")
            self.assertIn("rights_not_confirmed", decisions[0]["eligibility_blockers"])
            self.assertEqual(decisions[1]["mapping_status"], "quarantined")
            self.assertIn("source_row_content_mismatch", decisions[1]["reason_codes"])
            self.assertTrue(decisions[2]["source_row_content_match"])
            self.assertIn("missing_question", decisions[2]["reason_codes"])
            self.assertEqual(report["sources"]["source.tsv"]["row_matches"], 2)
            self.assertEqual(report["sources"]["source.tsv"]["row_mismatches"], 1)
            self.assertEqual(
                hashlib.sha256(input_path.read_bytes()).hexdigest(),
                input_hash,
            )
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), source_hash)
            self.assertFalse((report_dir / "canonical.jsonl").exists())

            with self.assertRaises(FileExistsError):
                run_dry_run(input_path, report_dir, source_root=root)

            release_dir = root / "release-v3"
            published = publish_release(
                input_path,
                report_dir,
                release_dir,
                source_root=root,
            )
            release_path = release_dir / "knowledge.jsonl"
            validation = validate_jsonl(release_path)
            release_records = [
                json.loads(line)
                for line in release_path.read_text(encoding="utf-8").splitlines()
            ]
            self.assertTrue(validation["valid"], validation["errors"])
            self.assertEqual(published["counts"]["canonical_records"], 2)
            self.assertEqual(published["counts"]["active_mapped"], 1)
            self.assertEqual(published["counts"]["quarantined_canonical"], 1)
            self.assertEqual(published["counts"]["unrepresentable_rows"], 1)
            self.assertEqual(
                sorted(record["lifecycle"]["status"] for record in release_records),
                ["active", "quarantined"],
            )
            self.assertTrue(all(record["provenance"]["rights_status"] == "unknown" for record in release_records))
            self.assertTrue(all(not record["eligibility"]["sft"]["eligible"] for record in release_records))
            self.assertTrue(all("split" not in record["dataset"] for record in release_records))
            manifest = json.loads((release_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["mapping"]["status"], "published_after_dry_run_review")

            with self.assertRaises(FileExistsError):
                publish_release(input_path, report_dir, release_dir, source_root=root)

            changed_input = root / "changed.jsonl"
            changed_input.write_bytes(input_path.read_bytes() + b"\n")
            with self.assertRaisesRegex(MigrationError, "input changed"):
                publish_release(
                    changed_input,
                    report_dir,
                    root / "changed-input-release",
                    source_root=root,
                )

            changed_source_root = root / "changed-sources"
            changed_source_root.mkdir()
            changed_source = changed_source_root / source.name
            shutil.copyfile(source, changed_source)
            changed_source.write_bytes(changed_source.read_bytes() + b"\n")
            with self.assertRaisesRegex(MigrationError, "source.tsv.*changed"):
                publish_release(
                    input_path,
                    report_dir,
                    root / "changed-source-release",
                    source_root=changed_source_root,
                )

            changed_decisions_dir = root / "changed-decisions"
            shutil.copytree(report_dir, changed_decisions_dir)
            with (changed_decisions_dir / "record_decisions.jsonl").open("a", encoding="utf-8") as handle:
                handle.write("{}\n")
            with self.assertRaisesRegex(MigrationError, "decision file changed"):
                publish_release(
                    input_path,
                    changed_decisions_dir,
                    root / "changed-decisions-release",
                    source_root=root,
                )

            changed_report_dir = root / "changed-report"
            shutil.copytree(report_dir, changed_report_dir)
            changed_report_path = changed_report_dir / "migration_report.json"
            changed_report = json.loads(changed_report_path.read_text(encoding="utf-8"))
            changed_report["sources"]["source.tsv"]["sha256"] = "0" * 64
            changed_report_path.write_text(json.dumps(changed_report), encoding="utf-8")
            with self.assertRaisesRegex(MigrationError, "source.tsv.*changed"):
                publish_release(
                    input_path,
                    changed_report_dir,
                    root / "changed-report-release",
                    source_root=root,
                )


if __name__ == "__main__":
    unittest.main()
