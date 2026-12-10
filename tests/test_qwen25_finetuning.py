import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.schema0 import write_jsonl
from scripts.finetune_qwen25_rama import (
    build_full_examples,
    build_parser,
)
from scripts.finetune_qwen3_rama import build_chunked_examples
from scripts.prepare_qwen25_rama_data import prepare_qwen25_splits


class FakeTokenizer:
    role_ids = {"system": 10, "user": 20, "assistant": 30}

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        tokens = []
        for message in messages:
            tokens.append(self.role_ids[message["role"]])
            tokens.extend(self.encode(message["content"], add_special_tokens=False))
            tokens.append(2)
        if add_generation_prompt:
            tokens.append(self.role_ids["assistant"])
        return {"input_ids": tokens}

    def encode(self, text, *, add_special_tokens):
        return [ord(char) + 100 for char in text]

    def decode(self, tokens, *, skip_special_tokens):
        return "".join(chr(token - 100) for token in tokens)


class Qwen25FineTuningTests(unittest.TestCase):
    def _records(self, qa_count=10, conversation_count=10):
        records = [
            {
                "record_type": "knowledge.qa",
                "record_id": f"qa-{index}",
                "question": f"Question {index}?",
                "answer": f"Answer {index}.",
            }
            for index in range(qa_count)
        ]
        records.extend(
            {
                "record_type": "conversation.sft",
                "record_id": f"chat-{index}",
                "messages": [
                    {"role": "user", "content": f"User {index}?"},
                    {"role": "assistant", "content": f"Assistant {index}."},
                ],
            }
            for index in range(conversation_count)
        )
        return records

    def test_stratified_split_is_90_10_and_reproducible(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "canonical.jsonl"
            write_jsonl(source, self._records())

            first = prepare_qwen25_splits(source, root / "first", seed=17)
            second = prepare_qwen25_splits(source, root / "second", seed=17)

            self.assertEqual(first["records_per_split"], {"train": 18, "validation": 2})
            self.assertEqual(
                first["record_types_per_split"],
                {
                    "train": {"conversation.sft": 9, "knowledge.qa": 9},
                    "validation": {"conversation.sft": 1, "knowledge.qa": 1},
                },
            )
            for split in ("train", "validation"):
                first_data = (root / "first" / "sft" / f"{split}.jsonl").read_bytes()
                second_data = (root / "second" / "sft" / f"{split}.jsonl").read_bytes()
                self.assertEqual(first_data, second_data)
            manifest = json.loads((root / "first" / "split_manifest.json").read_text())
            self.assertEqual(manifest["source_records"], 20)
            self.assertEqual(sum(first["records_per_split"].values()), 20)

    def test_exact_duplicate_messages_never_cross_splits(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            records = self._records(qa_count=10, conversation_count=10)
            records.append(dict(records[-1], record_id="duplicate-chat"))
            source = root / "canonical.jsonl"
            write_jsonl(source, records)

            result = prepare_qwen25_splits(source, root / "prepared")

            self.assertEqual(result["unique_message_groups"], 20)
            split_by_content = {}
            for split in ("train", "validation"):
                path = root / "prepared" / "canonical" / f"{split}.jsonl"
                for line in path.read_text(encoding="utf-8").splitlines():
                    record = json.loads(line)
                    content = record.get("messages") or [
                        record.get("question"), record.get("answer"),
                    ]
                    key = json.dumps(content, ensure_ascii=False)
                    self.assertEqual(split_by_content.setdefault(key, split), split)
            self.assertEqual(sum(result["records_per_split"].values()), 21)

    def test_splitter_does_not_overwrite_existing_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "canonical.jsonl"
            write_jsonl(source, self._records(qa_count=2, conversation_count=2))
            output = root / "prepared"
            prepare_qwen25_splits(source, output)

            with self.assertRaises(FileExistsError):
                prepare_qwen25_splits(source, output)

    def test_trainer_uses_memory_conscious_validation_selected_defaults(self):
        args = build_parser().parse_args([])

        self.assertEqual(args.base_model.name, "Qwen_Qwen2.5-0.5B")
        self.assertEqual(args.device, "mps")
        self.assertEqual(args.precision, "bf16")
        self.assertEqual(args.max_seq_length, 4096)
        self.assertFalse(args.chunk_long_examples)
        self.assertEqual(args.chunk_overlap, 128)
        self.assertEqual(args.learning_rate, 5e-5)
        self.assertEqual(args.gradient_accumulation_steps, 8)
        self.assertEqual(args.output_dir.name, "qwen2.5_0.5b_combined_full_lora")
        self.assertEqual(args.save_steps, 20)
        self.assertEqual(args.eval_steps, 20)

    def test_full_examples_are_not_chunked_and_supervise_only_assistant_tokens(self):
        record = {
            "record_id": "multi-turn",
            "messages": [
                {"role": "user", "content": "First?"},
                {"role": "assistant", "content": "Earlier answer."},
                {"role": "user", "content": "Second?"},
                {"role": "assistant", "content": "Second response."},
            ],
        }

        examples = build_full_examples([record], FakeTokenizer(), max_seq_length=128)

        self.assertEqual(len(examples), 2)
        for example in examples:
            target_positions = [
                index for index, label in enumerate(example["labels"]) if label != -100
            ]
            self.assertTrue(target_positions)
            self.assertEqual(target_positions, list(range(target_positions[0], len(example["labels"]))))
        self.assertIn(FakeTokenizer.role_ids["user"], examples[1]["input_ids"])

    def test_full_example_over_limit_fails_instead_of_truncating_or_chunking(self):
        record = {
            "record_id": "long-answer",
            "messages": [
                {"role": "user", "content": "Question?"},
                {"role": "assistant", "content": "Answer. " * 20},
            ],
        }

        with self.assertRaisesRegex(ValueError, "does not truncate or chunk"):
            build_full_examples([record], FakeTokenizer(), max_seq_length=32)

    def test_chunked_examples_bound_length_and_supervise_each_answer_token_once(self):
        record = {
            "record_id": "long-answer",
            "messages": [
                {"role": "user", "content": "Question?"},
                {"role": "assistant", "content": "Answer. " * 40},
            ],
        }
        tokenizer = FakeTokenizer()
        prompt = tokenizer.apply_chat_template(
            record["messages"][:-1],
            tokenize=True,
            add_generation_prompt=True,
            enable_thinking=False,
        )["input_ids"]
        target = tokenizer.apply_chat_template(
            record["messages"],
            tokenize=True,
            add_generation_prompt=False,
            enable_thinking=False,
        )["input_ids"]

        chunks = build_chunked_examples(
            [record],
            tokenizer,
            max_seq_length=64,
            chunk_overlap=8,
            max_prompt_length=63,
        )

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk["input_ids"]) <= 64 for chunk in chunks))
        self.assertEqual(
            sum(label != -100 for chunk in chunks for label in chunk["labels"]),
            len(target) - len(prompt),
        )
        self.assertTrue(all(
            chunk["labels"][:len(prompt)] == [-100] * len(prompt)
            for chunk in chunks
        ))


if __name__ == "__main__":
    unittest.main()
