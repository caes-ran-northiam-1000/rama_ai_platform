import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.v3_schema import validate_jsonl, validate_record, validate_records
from rama_slm.data.v3_eligibility import (
    ELIGIBILITY_POLICY_VERSION,
    calculate_eligibility,
)


ROOT = Path(__file__).resolve().parents[1]


def _record(record_type, content, record_id="test-1"):
    decision = {
        "eligible": False,
        "reason_codes": ["awaiting_review"],
        "policy_version": "test.v1",
    }
    return {
        "schema_version": "rama.data.v3",
        "record_id": record_id,
        "record_type": record_type,
        "content": content,
        "classification": {
            "language": "en",
            "domains": ["philosophy"],
            "topics": [],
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
        "dataset": {"dataset_id": "test"},
        "eligibility": {
            task: {**decision, "reason_codes": list(decision["reason_codes"])}
            for task in ("retrieval", "sft", "dpo", "classification")
        },
        "lifecycle": {"status": "active"},
    }


def _valid_records():
    return [
        _record("knowledge.qa", {"question": "What is knowledge?", "answer": "A justified true belief."}),
        _record("knowledge.source_passage", {"locator": "Book I, section 1"}, "test-2"),
        _record("conversation.sft", {
            "messages": [
                {"role": "system", "content": "Answer carefully."},
                {"role": "user", "content": "What is meaning?"},
                {"role": "assistant", "content": "Philosophers disagree."},
                {"role": "user", "content": "Why?"},
                {"role": "assistant", "content": "They use different accounts."},
            ],
            "target_turn_indices": [2, 4],
        }, "test-3"),
        _record("preference.dpo", {
            "prompt": [{"role": "user", "content": "Is existentialism always atheistic?"}],
            "chosen": [{"role": "assistant", "content": "No, religious existentialists exist."}],
            "rejected": [{"role": "assistant", "content": "Yes, without exception."}],
        }, "test-4"),
        _record("classification.example", {
            "task": "sentiment",
            "task_version": "1",
            "input": "I feel hopeful.",
            "target": "positive",
            "label_set_version": "sentiment.v1",
        }, "test-5"),
        _record("feedback.correction", {
            "question": "What was incorrect?",
            "correction": "The answer omitted an important distinction.",
            "consent": False,
        }, "test-6"),
    ]


class RamaV3SchemaTests(unittest.TestCase):
    def test_all_record_types_validate(self):
        for record in _valid_records():
            with self.subTest(record_type=record["record_type"]):
                self.assertEqual(validate_record(record), [])

    def test_multi_turn_target_indices_must_select_assistant_messages(self):
        record = _valid_records()[2]
        record["content"]["target_turn_indices"] = [1]
        self.assertIn(
            "content.target_turn_indices: targets must select assistant messages",
            validate_record(record),
        )

    def test_preference_responses_must_differ(self):
        record = _valid_records()[3]
        record["content"]["rejected"] = list(record["content"]["chosen"])
        self.assertIn("content.chosen: must differ from content.rejected", validate_record(record))

    def test_unknown_envelope_fields_are_rejected(self):
        record = _valid_records()[0]
        record["training_eligible"] = True
        self.assertTrue(any("unknown fields" in error for error in validate_record(record)))

    def test_malformed_enum_values_return_diagnostics(self):
        record = _valid_records()[0]
        record["record_type"] = []
        record["provenance"]["rights_status"] = {}
        self.assertTrue(validate_record(record))

    def test_null_rights_and_review_states_are_valid_unreviewed_values(self):
        record = _valid_records()[0]
        record["provenance"]["rights_status"] = None
        record["provenance"]["verification_status"] = None
        record["quality"]["status"] = None
        record["quality"]["evaluations"] = {
            "answer_quality": {
                "status": None,
                "reviewer": None,
                "reviewed_at": None,
                "notes": None,
            },
            "task_approvals": {
                "retrieval": {
                    "status": None,
                    "reviewer": None,
                    "reviewed_at": None,
                    "rationale": None,
                },
            },
        }

        self.assertEqual(validate_record(record), [])

    def test_duplicate_record_ids_are_rejected_in_release(self):
        records = _valid_records()[:2]
        records[1]["record_id"] = records[0]["record_id"]
        report = validate_records(records)
        self.assertFalse(report["valid"])
        self.assertIn("record_id: duplicate within release", report["errors"][0]["errors"])

    def test_jsonl_reports_duplicate_keys_and_ids(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "records.jsonl"
            first = json.dumps(_valid_records()[0])
            duplicate_id = json.dumps(_valid_records()[0])
            duplicate_key = '{"schema_version":"rama.data.v3","schema_version":"rama.data.v3"}'
            nonstandard_constant = '{"rating":NaN}'
            path.write_bytes(
                f"{first}\n{duplicate_id}\n{duplicate_key}\n{nonstandard_constant}\n".encode("utf-8")
                + b'{"bad":"\xff"}\n'
            )

            report = validate_jsonl(path)

        self.assertFalse(report["valid"])
        self.assertEqual(report["records"], 5)
        self.assertIn("record_id: duplicate within release", report["errors"][0]["errors"])
        self.assertIn("duplicate JSON key", report["errors"][1]["errors"][0])
        self.assertIn("non-standard JSON constant", report["errors"][2]["errors"][0])
        self.assertIn("invalid UTF-8", report["errors"][3]["errors"][0])

    def test_missing_file_returns_structured_error(self):
        report = validate_jsonl(ROOT / "missing-v3-file.jsonl")
        self.assertFalse(report["valid"])
        self.assertIsNone(report["errors"][0]["line"])

    def test_published_schema_is_valid_json(self):
        schema_path = ROOT / "docs" / "rama.data.v3.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")

    def test_validation_cli_accepts_a_valid_record(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "records.jsonl"
            path.write_text(json.dumps(_valid_records()[0]) + "\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "validate_rama_data_v3.py"), str(path)],
                capture_output=True,
                text=True,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("VALID", result.stdout)


class RamaV3EligibilityTests(unittest.TestCase):
    def setUp(self):
        self.record = _valid_records()[2]
        self.record["quality"].update({
            "status": "approved",
            "reviewer": "Ramai01",
            "reviewed_at": "2026-01-02T03:04:05Z",
            "evaluations": {
                "answer_quality": {
                    "status": "approved",
                    "reviewer": "Ramai01",
                    "reviewed_at": "2026-01-02T03:04:05Z",
                    "notes": "Reviewed against the answer-quality criteria.",
                    "criteria": {
                        "accuracy": "pass",
                        "clarity": "pass",
                        "scope": "pass",
                        "fairness": "pass",
                    },
                },
                "task_approvals": {
                    "sft": {
                        "status": "approved",
                        "reviewer": "Ramai01",
                        "reviewed_at": "2026-01-02T03:04:05Z",
                        "rationale": "Approved for the SFT task.",
                    },
                },
            },
        })
        self.record["provenance"]["rights_status"] = "known_permitted"
        self.record["provenance"]["rights_attestation"] = {
            "license": "CC BY 4.0",
            "evidence_path": "license.txt",
            "evidence_sha256": "a" * 64,
            "permitted_uses": ["sft"],
            "reviewer": "Ramai01",
            "reviewed_at": "2026-01-02T03:04:05Z",
        }

    def test_approved_conversation_is_sft_eligible_only(self):
        decisions = calculate_eligibility(self.record)
        self.assertTrue(decisions["sft"]["eligible"])
        self.assertEqual(decisions["sft"]["reason_codes"], [])
        self.assertEqual(decisions["sft"]["policy_version"], ELIGIBILITY_POLICY_VERSION)
        self.assertFalse(decisions["retrieval"]["eligible"])
        self.assertIn("record_type_not_allowed", decisions["retrieval"]["reason_codes"])

    def test_stored_eligibility_is_not_trusted(self):
        self.record["eligibility"]["sft"]["eligible"] = True
        self.record["provenance"]["rights_status"] = "unknown"
        decision = calculate_eligibility(self.record)["sft"]
        self.assertFalse(decision["eligible"])
        self.assertIn("rights_not_confirmed", decision["reason_codes"])

    def test_null_rights_and_reviews_do_not_grant_eligibility(self):
        self.record["provenance"]["rights_status"] = None
        self.record["quality"]["status"] = None
        self.record["quality"]["evaluations"]["answer_quality"]["status"] = None
        self.record["quality"]["evaluations"]["task_approvals"]["sft"]["status"] = None

        self.assertEqual(validate_record(self.record), [])
        decision = calculate_eligibility(self.record)["sft"]
        self.assertFalse(decision["eligible"])
        self.assertIn("rights_not_confirmed", decision["reason_codes"])
        self.assertIn("awaiting_human_review", decision["reason_codes"])
        self.assertIn("answer_quality_not_approved", decision["reason_codes"])
        self.assertIn("task_not_approved", decision["reason_codes"])

    def test_unknown_language_and_privacy_flags_block_sft(self):
        self.record["classification"]["language"] = None
        self.record["quality"]["dimensions"]["privacy_flags"] = ["possible_email_address"]
        decision = calculate_eligibility(self.record)["sft"]
        self.assertIn("language_unknown", decision["reason_codes"])
        self.assertIn("privacy_flags_unresolved", decision["reason_codes"])

    def test_unverified_source_passage_is_not_retrieval_eligible(self):
        record = _record(
            "knowledge.source_passage",
            {"text": "A passage."},
        )
        record["quality"].update({
            "status": "approved",
            "reviewer": "Ramai01",
            "reviewed_at": "2026-01-02T03:04:05Z",
        })
        record["provenance"]["rights_status"] = "known_permitted"
        decision = calculate_eligibility(record)["retrieval"]
        self.assertFalse(decision["eligible"])
        self.assertIn("source_not_verified", decision["reason_codes"])

    def test_source_backed_qa_requires_verified_source_evidence(self):
        self.record["provenance"]["sources"] = [{"source_id": "source-1"}]
        decision = calculate_eligibility(self.record)["sft"]
        self.assertFalse(decision["eligible"])
        self.assertIn("source_not_verified", decision["reason_codes"])

    def test_feedback_never_enters_task_exports_directly(self):
        record = _record(
            "feedback.correction",
            {"question": "Question?", "correction": "Correction."},
        )
        for decision in calculate_eligibility(record).values():
            self.assertFalse(decision["eligible"])
            self.assertIn("record_type_not_allowed", decision["reason_codes"])


if __name__ == "__main__":
    unittest.main()
