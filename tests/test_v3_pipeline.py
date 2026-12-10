import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.v3_eligibility import calculate_eligibility
from rama_slm.data.v3_evaluation import (
    FIXED_RETRIEVAL_CASES,
    GENERATION_CASE_IDS,
    GENERATION_PROFILES,
    GENERATION_RUBRIC,
    compare_retrieval_indexes,
    create_generation_review_template,
    evaluate_cutover_gate,
)
from rama_slm.data.v3_exports import ExportError, build_group_splits, build_task_export
from rama_slm.data.v3_review import ReviewError, apply_review_file
from rama_slm.knowledge.retriever import build_search_index


REVIEWED_AT = "2026-01-02T03:04:05Z"


def _record(record_id, *, approved=False, source_group=None, duplicate_group=None):
    record = {
        "schema_version": "rama.data.v3",
        "record_id": record_id,
        "record_type": "knowledge.qa",
        "content": {
            "question": f"What is virtue {record_id}?",
            "answer": f"Virtue is a practiced disposition {record_id}.",
            "context": "A test fixture.",
        },
        "classification": {
            "language": "en",
            "domains": ["philosophy"],
            "topics": ["ethics"],
            "subtopics": [],
            "concepts": [],
            "traditions": [],
            "tags": [],
        },
        "provenance": {
            "sources": [],
            "verification_status": "unverified",
            "rights_status": "unknown",
            "transformations": [],
        },
        "quality": {
            "status": "unreviewed",
            "reviewer": None,
            "reviewed_at": None,
            "overall_score": None,
            "dimensions": {},
        },
        "dataset": {
            "dataset_id": "v3-pipeline-tests",
            "source_group": source_group,
            "duplicate_group": duplicate_group,
        },
        "eligibility": {},
        "lifecycle": {"status": "active"},
    }
    if approved:
        record["quality"].update({
            "status": "approved",
            "reviewer": "Ramai01",
            "reviewed_at": REVIEWED_AT,
            "evaluations": {
                "answer_quality": {
                    "status": "approved",
                    "reviewer": "Ramai01",
                    "reviewed_at": REVIEWED_AT,
                    "notes": "Test fixture review.",
                    "criteria": {
                        "accuracy": "pass",
                        "clarity": "pass",
                        "scope": "pass",
                        "fairness": "pass",
                    },
                },
                "task_approvals": {
                    task: {
                        "status": "approved",
                        "reviewer": "Ramai01",
                        "reviewed_at": REVIEWED_AT,
                        "rationale": f"Approved for {task} test coverage.",
                    }
                    for task in ("sft", "retrieval")
                },
            },
        })
    record["eligibility"] = calculate_eligibility(record)
    return record


def _write_jsonl(path, records):
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    return path


class RamaV3ReviewPipelineTests(unittest.TestCase):
    def test_review_overlay_requires_matching_license_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence_root = root / "evidence"
            evidence_root.mkdir()
            license_file = evidence_root / "license.txt"
            license_file.write_text("Test license evidence.\n", encoding="utf-8")
            digest = hashlib.sha256(license_file.read_bytes()).hexdigest()

            source = _write_jsonl(root / "source.jsonl", [_record("qa-1")])
            decisions = {
                "record_id": "qa-1",
                "reviewer": "Ramai01",
                "reviewed_at": REVIEWED_AT,
                "answer_quality": {
                    "status": "approved",
                    "notes": "Reviewed against the answer-quality rubric.",
                    "criteria": {
                        "accuracy": "pass",
                        "clarity": "pass",
                        "scope": "pass",
                        "fairness": "pass",
                    },
                },
                "source_verification": {
                    "status": "not_applicable",
                    "notes": "This QA item does not depend on a source passage.",
                    "evidence_path": None,
                    "evidence_sha256": None,
                },
                "rights": {
                    "status": "known_permitted",
                    "license": "CC BY 4.0",
                    "evidence_path": "license.txt",
                    "evidence_sha256": digest,
                    "permitted_uses": ["sft", "retrieval"],
                    "notes": "License evidence reviewed for the listed tasks.",
                },
                "task_approvals": {
                    task: {"status": "approved", "rationale": f"Approved for {task}."}
                    for task in ("sft", "retrieval")
                },
            }
            decision_path = root / "decisions.jsonl"
            _write_jsonl(decision_path, [decisions])
            output = root / "reviewed.jsonl"

            result = apply_review_file(
                source,
                decision_path,
                output,
                evidence_root=evidence_root,
            )

            reviewed = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
            self.assertTrue(result["valid"])
            self.assertEqual(result["review_decisions_applied"], 1)
            self.assertTrue(reviewed["eligibility"]["sft"]["eligible"])
            self.assertTrue(reviewed["eligibility"]["retrieval"]["eligible"])
            self.assertEqual(source.read_text(encoding="utf-8").count("known_permitted"), 0)

            decisions["rights"]["evidence_sha256"] = "0" * 64
            bad_decision_path = root / "bad-decisions.jsonl"
            _write_jsonl(bad_decision_path, [decisions])
            with self.assertRaisesRegex(ReviewError, "hash does not match"):
                apply_review_file(
                    source,
                    bad_decision_path,
                    root / "bad-reviewed.jsonl",
                    evidence_root=evidence_root,
                )


class RamaV3SplitAndExportTests(unittest.TestCase):
    def test_group_split_task_exports_and_retrieval_comparison(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence_root = root / "evidence"
            evidence_root.mkdir()
            license_file = evidence_root / "license.txt"
            license_file.write_text("Test license evidence.\n", encoding="utf-8")
            license_hash = hashlib.sha256(license_file.read_bytes()).hexdigest()
            records = []
            for index in range(40):
                source_group = f"source-{index}"
                duplicate_group = f"duplicate-{index}"
                if index == 0:
                    source_group, duplicate_group = "source-linked-a", "duplicate-linked"
                elif index == 1:
                    source_group, duplicate_group = "source-linked-b", "duplicate-linked"
                record = _record(
                    f"qa-{index:03d}",
                    approved=True,
                    source_group=source_group,
                    duplicate_group=duplicate_group,
                )
                record["provenance"]["rights_status"] = "known_permitted"
                record["provenance"]["rights_attestation"] = {
                    "license": "CC BY 4.0",
                    "evidence_path": "license.txt",
                    "evidence_sha256": license_hash,
                    "permitted_uses": ["sft", "retrieval"],
                    "reviewer": "Ramai01",
                    "reviewed_at": REVIEWED_AT,
                }
                record["eligibility"] = calculate_eligibility(record)
                self.assertTrue(record["eligibility"]["sft"]["eligible"])
                self.assertTrue(record["eligibility"]["retrieval"]["eligible"])
                records.append(record)
            source = _write_jsonl(root / "approved.jsonl", records)

            splits_dir = root / "splits"
            first = build_group_splits(source, splits_dir, seed=17)
            repeated = build_group_splits(source, root / "splits-repeat", seed=17)
            assignments_text = (splits_dir / "assignments.jsonl").read_text(encoding="utf-8")
            repeated_text = (root / "splits-repeat" / "assignments.jsonl").read_text(encoding="utf-8")
            self.assertEqual(assignments_text, repeated_text)
            self.assertEqual(first["assignments_sha256"], repeated["assignments_sha256"])
            assignments = {
                row["record_id"]: row
                for row in map(json.loads, assignments_text.splitlines())
            }
            self.assertEqual(assignments["qa-000"]["split"], assignments["qa-001"]["split"])

            sft = build_task_export(
                source,
                splits_dir,
                root / "sft",
                task="sft",
                evidence_root=evidence_root,
                reviewed_release=True,
            )
            retrieval = build_task_export(
                source,
                splits_dir,
                root / "retrieval",
                task="retrieval",
                evidence_root=evidence_root,
                reviewed_release=True,
            )
            self.assertEqual(sft["status"], "ready")
            self.assertEqual(retrieval["status"], "ready")
            self.assertEqual(retrieval["retrieval_index_documents"], retrieval["counts"]["exported_by_split"]["train"])
            for task_dir in (root / "sft", root / "retrieval"):
                for split in ("train", "validation", "test"):
                    split_file = task_dir / f"{split}.jsonl"
                    rows = [json.loads(line) for line in split_file.read_text(encoding="utf-8").splitlines()]
                    self.assertTrue(rows)
                    self.assertTrue(all(row["record_id"] in assignments for row in rows))
                    self.assertTrue(all(assignments[row["record_id"]]["split"] == split for row in rows))

            v2_data = _write_jsonl(
                root / "v2.jsonl",
                [{
                    "document_id": "legacy-qa-1",
                    "record_id": "legacy-qa-1",
                    "question": "What makes a life meaningful?",
                    "text": "A meaningful life is shaped by value and purpose.",
                    "topic": "meaning",
                    "language": "en",
                }],
            )
            v2_index = root / "v2.sqlite"
            build_search_index(v2_data, v2_index)
            comparison_path = root / "retrieval-comparison.json"
            comparison = compare_retrieval_indexes(
                v2_index,
                root / "retrieval" / "index.sqlite",
                comparison_path,
            )
            report = json.loads(comparison_path.read_text(encoding="utf-8"))
            self.assertEqual(comparison["cases"], len(FIXED_RETRIEVAL_CASES))
            self.assertEqual(len(report["cases"]), len(FIXED_RETRIEVAL_CASES))
            self.assertTrue(all(
                item["human_relevance_0_to_2"] is None
                for case in report["cases"]
                for version in ("v2", "v3")
                for item in case[version]
            ))

            local = build_task_export(
                source,
                splits_dir,
                root / "local-sft",
                task="sft",
            )
            local_manifest = json.loads(
                (root / "local-sft" / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(local["status"], "ready")
            self.assertEqual(local["export_scope"], "local_training")
            self.assertFalse(local["release_eligible"])
            self.assertEqual(
                sum(local["counts"]["exported_by_split"].values()),
                sum(local_manifest["counts"]["exported_by_split"].values()),
            )
            local_rows = [
                json.loads(line)
                for split in ("train", "validation", "test")
                for line in (root / "local-sft" / f"{split}.jsonl").read_text().splitlines()
            ]
            self.assertTrue(local_rows)
            original_by_id = {record["record_id"]: record for record in records}
            self.assertTrue(all(
                row["eligibility"] == original_by_id[row["record_id"]]["eligibility"]
                for row in local_rows
            ))
            self.assertTrue(all(row["provenance"]["rights_status"] == "known_permitted" for row in local_rows))

    def test_export_rechecks_evidence_hash_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence_root = root / "evidence"
            evidence_root.mkdir()
            license_file = evidence_root / "license.txt"
            license_file.write_text("Original evidence.\n", encoding="utf-8")
            record = _record("qa-1", approved=True)
            record["provenance"]["rights_status"] = "known_permitted"
            record["provenance"]["rights_attestation"] = {
                "license": "CC BY 4.0",
                "evidence_path": "license.txt",
                "evidence_sha256": hashlib.sha256(license_file.read_bytes()).hexdigest(),
                "permitted_uses": ["sft", "retrieval"],
                "reviewer": "Ramai01",
                "reviewed_at": REVIEWED_AT,
            }
            record["eligibility"] = calculate_eligibility(record)
            source = _write_jsonl(root / "approved.jsonl", [record])
            splits_dir = root / "splits"
            build_group_splits(source, splits_dir, seed=17)
            license_file.write_text("Changed evidence.\n", encoding="utf-8")

            with self.assertRaisesRegex(ExportError, "hash no longer matches"):
                build_task_export(
                    source,
                    splits_dir,
                    root / "sft",
                    task="sft",
                    evidence_root=evidence_root,
                    reviewed_release=True,
                )
            self.assertFalse((root / "sft").exists())

    def test_local_export_writes_restriction_exclusion_ledger(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            restricted = _record("restricted-1")
            restricted["provenance"]["rights_status"] = "restricted"
            source = _write_jsonl(root / "restricted.jsonl", [restricted])
            splits_dir = root / "splits"
            build_group_splits(source, splits_dir)
            result = build_task_export(
                source,
                splits_dir,
                root / "sft",
                task="sft",
            )
            excluded = json.loads(
                (root / "sft" / "excluded_records.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()[0]
            )
            manifest = json.loads((root / "sft" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "blocked_no_eligible_records")
        self.assertEqual(excluded["record_id"], "restricted-1")
        self.assertIn("rights_explicitly_restricted", excluded["reason_codes"])
        self.assertEqual(manifest["counts"]["excluded"], 1)
        self.assertIn("excluded_records.jsonl", manifest["outputs"])

    def test_local_export_defaults_to_unreviewed_unknown_rights_records(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            records = [_record(f"local-{index}") for index in range(40)]
            for record in records:
                record["dataset"]["duplicate_group"] = record["record_id"]
                record["classification"]["language"] = "unknown"
                record["provenance"]["sources"] = [{"source_id": "unverified-source"}]
                record["provenance"]["verification_status"] = "unverified"
                record["lifecycle"]["status"] = "superseded"
            source = _write_jsonl(root / "records.jsonl", records)
            splits_dir = root / "splits"
            build_group_splits(source, splits_dir)
            result = build_task_export(
                source,
                splits_dir,
                root / "local",
                task="sft",
            )
            manifest = json.loads((root / "local" / "manifest.json").read_text())
            output_rows = [
                json.loads(line)
                for split in ("train", "validation", "test")
                for line in (root / "local" / f"{split}.jsonl").read_text().splitlines()
            ]
        self.assertEqual(result["status"], "ready")
        self.assertEqual(len(output_rows), len(records))
        self.assertEqual(manifest["export_scope"], "local_training")
        self.assertFalse(manifest["release_eligible"])
        self.assertTrue(all(not row["eligibility"]["sft"]["eligible"] for row in output_rows))
        self.assertTrue(all(row["provenance"]["rights_status"] == "unknown" for row in output_rows))
        self.assertTrue(all(row["provenance"]["verification_status"] == "unverified" for row in output_rows))
        self.assertTrue(all(row["classification"]["language"] == "unknown" for row in output_rows))

    def test_local_export_blocks_privacy_flags_and_explicit_restrictions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            restricted = _record("restricted-1")
            restricted["provenance"]["rights_status"] = "restricted"
            private = _record("private-1")
            private["quality"]["dimensions"]["privacy_flags"] = ["possible_personal_information"]
            source = _write_jsonl(root / "records.jsonl", [restricted, private])
            assignments = root / "splits"
            build_group_splits(source, assignments)
            result = build_task_export(
                source,
                assignments,
                root / "local",
                task="sft",
            )
            excluded = [
                json.loads(line)
                for line in (root / "local" / "excluded_records.jsonl").read_text().splitlines()
            ]
        self.assertEqual(result["status"], "blocked_no_eligible_records")
        self.assertEqual({row["record_id"] for row in excluded}, {"restricted-1", "private-1"})
        reasons = {row["record_id"]: row["reason_codes"] for row in excluded}
        self.assertIn("rights_explicitly_restricted", reasons["restricted-1"])
        self.assertIn("privacy_flags_unresolved", reasons["private-1"])

    def test_source_passage_export_rechecks_source_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence_root = root / "evidence"
            evidence_root.mkdir()
            license_file = evidence_root / "license.txt"
            source_file = evidence_root / "source.txt"
            license_file.write_text("Test license.\n", encoding="utf-8")
            source_file.write_text("Verified source copy.\n", encoding="utf-8")
            record = _record("passage-1", approved=True)
            record["record_type"] = "knowledge.source_passage"
            record["content"] = {"text": "A verified passage.", "locator": "Section 1"}
            record["provenance"]["sources"] = [{"source_id": "book-1", "locator": "Section 1"}]
            record["provenance"]["verification_status"] = "verified"
            record["provenance"]["rights_status"] = "known_permitted"
            record["provenance"]["rights_attestation"] = {
                "license": "CC BY 4.0",
                "evidence_path": "license.txt",
                "evidence_sha256": hashlib.sha256(license_file.read_bytes()).hexdigest(),
                "permitted_uses": ["retrieval"],
                "reviewer": "Ramai01",
                "reviewed_at": REVIEWED_AT,
            }
            evaluations = record["quality"]["evaluations"]
            evaluations["task_approvals"] = {
                "retrieval": {
                    "status": "approved",
                    "reviewer": "Ramai01",
                    "reviewed_at": REVIEWED_AT,
                    "rationale": "Approved for retrieval.",
                },
            }
            evaluations["source_verification"] = {
                "status": "verified",
                "reviewer": "Ramai01",
                "reviewed_at": REVIEWED_AT,
                "notes": "Matched to the cited source.",
                "evidence_path": "source.txt",
                "evidence_sha256": hashlib.sha256(source_file.read_bytes()).hexdigest(),
            }
            record["eligibility"] = calculate_eligibility(record)
            self.assertTrue(record["eligibility"]["retrieval"]["eligible"])
            source = _write_jsonl(root / "source.jsonl", [record])
            splits_dir = root / "splits"
            build_group_splits(source, splits_dir)
            source_file.write_text("Source changed after review.\n", encoding="utf-8")

            with self.assertRaisesRegex(ExportError, "source-verification evidence hash"):
                build_task_export(
                    source,
                    splits_dir,
                    root / "retrieval",
                    task="retrieval",
                    evidence_root=evidence_root,
                    reviewed_release=True,
                )
            self.assertFalse((root / "retrieval").exists())

    def test_generation_review_template_has_fixed_blank_cases(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "generation_review.json"
            result = create_generation_review_template(output)
            report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result["cases"], len(GENERATION_CASE_IDS) * len(GENERATION_PROFILES))
        self.assertEqual(len(report["cases"]), result["cases"])
        self.assertTrue(all(
            item[version]["response"] is None
            and all(item[version]["scores"][criterion] is None for criterion in GENERATION_RUBRIC)
            for item in report["cases"]
            for version in ("v2", "v3")
        ))

    def test_cutover_gate_stays_blocked_without_human_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence = root / "evidence"
            evidence.mkdir()
            for task in ("sft", "retrieval"):
                task_dir = evidence / task
                task_dir.mkdir()
                (task_dir / "manifest.json").write_text(
                    json.dumps({
                        "status": "ready",
                        "export_scope": "local_training",
                        "release_eligible": False,
                        "retrieval_index_documents": 1 if task == "retrieval" else None,
                        "counts": {"exported_by_split": {split: 1 for split in ("train", "validation", "test")}},
                    }),
                    encoding="utf-8",
                )
            create_generation_review_template(evidence / "generation_review.json")
            (evidence / "rollback.json").write_text(
                json.dumps({"rollback_ready": True}),
                encoding="utf-8",
            )
            result = evaluate_cutover_gate(evidence, root / "gate.json")
            report = json.loads((root / "gate.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "blocked")
        self.assertTrue(report["reasons"])
        self.assertEqual(report["action"], "No runtime/config switch was performed.")
        self.assertTrue(any("response is missing" in reason for reason in report["reasons"]))
        self.assertTrue(any("rollback has not been exercised" in reason for reason in report["reasons"]))
        self.assertTrue(any("SFT export is local-only" in reason for reason in report["reasons"]))
        self.assertTrue(any("retrieval export is local-only" in reason for reason in report["reasons"]))


if __name__ == "__main__":
    unittest.main()
