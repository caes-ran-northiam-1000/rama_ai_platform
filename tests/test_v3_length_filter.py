import json
import tempfile
import unittest
from pathlib import Path

from rama_finetuner.core import sha256_file
from rama_slm.data.v3_exports import (
    build_group_splits,
    build_task_export,
    validate_sft_export_manifest,
)
from rama_slm.data.v3_length_filter import build_length_filtered_sft_export
from tests.test_v3_schema import _record


def _v3_training_messages(record):
    messages = record["content"]["messages"]
    targets = record["content"].get("target_turn_indices")
    if targets is None:
        targets = [
            index for index, message in enumerate(messages)
            if message.get("role") == "assistant"
        ]
    return messages, targets


class FakeTokenizer:
    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt):
        length = sum(len(message["content"]) + 2 for message in messages)
        if add_generation_prompt:
            length += 1
        return {"input_ids": list(range(length))}


class V3LengthFilterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        records = []
        for index in range(30):
            record = _record(
                "conversation.sft",
                {
                    "messages": [
                        {"role": "user", "content": f"Question {index}?"},
                        {"role": "assistant", "content": f"short answer {index}"},
                    ],
                    "target_turn_indices": [1],
                },
                record_id=f"length-{index}",
            )
            record["dataset"]["split"] = None
            record["content"]["messages"][-1]["content"] = (
                "A" * 1200 if index % 8 == 0 else f"short answer {index}"
            )
            records.append(record)
        self.canonical = self.root / "canonical.jsonl"
        self.canonical.write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )
        self.assignments = self.root / "assignments"
        build_group_splits(self.canonical, self.assignments, seed=17)
        self.source = self.root / "source-export"
        build_task_export(
            self.canonical, self.assignments, self.source, task="sft",
        )
        self.source_manifest_hash = sha256_file(self.source / "manifest.json")
        self.destination = self.root / "filtered-export"

    def tearDown(self):
        self.temporary.cleanup()

    def test_creates_manifested_filtered_export_without_changing_source(self):
        result = build_length_filtered_sft_export(
            self.source,
            self.destination,
            tokenizer=FakeTokenizer(),
            message_builder=_v3_training_messages,
            max_seq_length=512,
            tokenizer_identity={"path": "synthetic-tokenizer", "sha256": "test"},
        )
        self.assertEqual(self.source_manifest_hash, sha256_file(self.source / "manifest.json"))
        manifest = validate_sft_export_manifest(self.destination / "manifest.json")
        self.assertEqual(manifest["export_scope"], "local_training")
        self.assertFalse(manifest["release_eligible"])
        self.assertTrue(result["counts"]["excluded"] > 0)
        self.assertEqual(
            result["counts"]["excluded_reasons"],
            {"sequence_length_exceeded": result["counts"]["excluded"]},
        )
        self.assertTrue(all(count > 0 for count in manifest["counts"].values()))

        exclusions = [
            json.loads(line)
            for line in (self.destination / "excluded_records.jsonl").read_text(
                encoding="utf-8",
            ).splitlines()
            if line
        ]
        self.assertEqual(len(exclusions), result["counts"]["excluded"])
        self.assertTrue(all(item["token_count"] > 512 for item in exclusions))
        self.assertTrue(all(item["max_seq_length"] == 512 for item in exclusions))
        self.assertTrue(all(
            item["reason_codes"] == ["sequence_length_exceeded"]
            for item in exclusions
        ))

        for split in ("train", "validation", "test"):
            self.assertGreater(manifest["counts"][split], 0)

    def test_refuses_to_overwrite_and_rejects_tampered_parent(self):
        self.destination.mkdir()
        with self.assertRaises(FileExistsError):
            build_length_filtered_sft_export(
                self.source,
                self.destination,
                tokenizer=FakeTokenizer(),
                message_builder=_v3_training_messages,
                max_seq_length=512,
                tokenizer_identity={},
            )
        self.destination.rmdir()
        with (self.source / "train.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("{}\n")
        with self.assertRaises(ValueError):
            build_length_filtered_sft_export(
                self.source,
                self.destination,
                tokenizer=FakeTokenizer(),
                message_builder=_v3_training_messages,
                max_seq_length=512,
                tokenizer_identity={},
            )
        self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
