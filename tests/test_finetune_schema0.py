import json
import tempfile
import unittest
from pathlib import Path

from rama_finetuner.core import inspect_dataset_folder
from rama_finetuner.evaluate_compare import _evaluation_cases
from rama_slm.data.schema0 import write_jsonl
from rama_slm.data.schema0_training import export_sft_jsonl
from scripts.finetune_rama import (
    RamaChatDataset,
    _schema0_evaluation_cases,
    build_parser,
    load_records,
)


class FakeTokenizer:
    role_ids = {"system": 10, "user": 20, "assistant": 30}

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt):
        tokens = []
        for message in messages:
            tokens.append(self.role_ids[message["role"]])
            tokens.extend(ord(char) + 100 for char in message["content"])
            tokens.append(2)
        if add_generation_prompt:
            tokens.append(self.role_ids["assistant"])
        return {"input_ids": tokens}


class Schema0FineTunerTests(unittest.TestCase):
    def _dataset(self, root: Path) -> Path:
        canonical = root / "canonical.jsonl"
        write_jsonl(canonical, [
            {
                "record_type": "knowledge.qa",
                "question": "What is virtue?",
                "answer": "A settled disposition.",
            },
            {
                "record_type": "conversation.sft",
                "record_id": "chat-1",
                "messages": [
                    {"role": "system", "content": "Answer carefully."},
                    {"role": "user", "content": "First?"},
                    {"role": "assistant", "content": "First answer."},
                    {"role": "user", "content": "Second?"},
                    {"role": "assistant", "content": "Second answer."},
                ],
            },
        ])
        for split in ("train", "validation"):
            export_sft_jsonl(canonical, root / f"{split}.jsonl")
        return root

    def test_trainer_defaults_to_schema0_and_rejects_v3_selection(self):
        parser = build_parser()
        args = parser.parse_args([])
        self.assertEqual(args.data_schema, "schema0")
        self.assertEqual(parser._option_string_actions["--data-schema"].choices, ("schema0", "v2"))
        with self.assertRaises(SystemExit):
            parser.parse_args(["--data-schema", "v3"])

    def test_both_record_types_load_export_and_inspect(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dataset = self._dataset(root)
            report = inspect_dataset_folder(dataset, data_schema="schema0")
            self.assertTrue(report["ready"], report["splits"])
            records = load_records(dataset / "train.jsonl", "train", None, 17, "schema0")
            self.assertEqual(len(records), 2)
            self.assertEqual(len(RamaChatDataset(records, FakeTokenizer(), 512)), 2)
            cases = _schema0_evaluation_cases(records[0])
            self.assertEqual(cases[0]["question"], "What is virtue?")
            self.assertIsNone(cases[0]["record_id"])
            self.assertEqual(len(_evaluation_cases(records, "schema0")), 3)

    def test_v3_is_not_an_active_finetuner_dataset_schema(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(ValueError, "Unsupported dataset schema"):
                inspect_dataset_folder(temporary, data_schema="v3")


if __name__ == "__main__":
    unittest.main()
