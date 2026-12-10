import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.schema0 import write_jsonl
from rama_slm.data.schema0_training import to_training_record
from scripts.finetune_qwen3_rama import (
    _validate_resume_checkpoint,
    build_chunked_examples,
)
from scripts.prepare_qwen3_rama_data import prepare_qwen3_splits


class FakeTokenizer:
    role_ids = {"system": 10, "user": 20, "assistant": 30}

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        if not tokenize or enable_thinking:
            raise ValueError("The fake Qwen tokenizer only supports tokenized non-thinking chats.")
        tokens = []
        for message in messages:
            tokens.append(self.role_ids[message["role"]])
            tokens.extend(ord(char) + 100 for char in message["content"])
            tokens.append(2)
        if add_generation_prompt:
            tokens.append(self.role_ids["assistant"])
        return {"input_ids": tokens}


class Qwen3FineTuningTests(unittest.TestCase):
    def test_long_assistant_targets_are_chunked_without_losing_or_retraining_targets(self):
        record = {
            "record_id": "long-answer",
            "messages": [
                {"role": "user", "content": "Question?"},
                {"role": "assistant", "content": "This is a longer answer. " * 8},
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
        expected_target_tokens = len(target) - len(prompt)

        chunks = build_chunked_examples([record], tokenizer, max_seq_length=32, chunk_overlap=4)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk["input_ids"]) <= 32 for chunk in chunks))
        self.assertEqual(
            sum(label != -100 for chunk in chunks for label in chunk["labels"]),
            expected_target_tokens,
        )
        self.assertTrue(all(chunk["labels"][:len(prompt)] == [-100] * len(prompt) for chunk in chunks))
        self.assertTrue(any(-100 in chunk["labels"] for chunk in chunks[1:]))

    def test_multi_turn_assistant_messages_create_separate_supervised_targets(self):
        record = {
            "record_id": "two-turns",
            "messages": [
                {"role": "user", "content": "First?"},
                {"role": "assistant", "content": "First answer."},
                {"role": "user", "content": "Second?"},
                {"role": "assistant", "content": "Second answer."},
            ],
        }
        chunks = build_chunked_examples(
            [record], FakeTokenizer(), max_seq_length=256, chunk_overlap=16,
        )
        self.assertEqual(len(chunks), 2)
        self.assertTrue(all(any(label != -100 for label in chunk["labels"]) for chunk in chunks))

    def test_splitter_keeps_exact_duplicate_training_messages_in_one_split(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            records = [
                {
                    "record_type": "knowledge.qa",
                    "record_id": f"qa-{index}",
                    "question": f"Question {index}?",
                    "answer": f"Answer {index}.",
                }
                for index in range(10)
            ]
            conversations = [
                {
                    "record_type": "conversation.sft",
                    "record_id": f"chat-{index}",
                    "messages": [
                        {"role": "user", "content": f"User {index}?"},
                        {"role": "assistant", "content": f"Assistant {index}."},
                    ],
                }
                for index in range(9)
            ]
            duplicate = dict(conversations[0], record_id="chat-duplicate")
            source = root / "canonical.jsonl"
            write_jsonl(source, records + conversations + [duplicate])

            result = prepare_qwen3_splits(source, root / "prepared")

            self.assertEqual(result["unique_message_groups"], 19)
            self.assertEqual(sum(result["records_per_split"].values()), 20)
            split_for_message = {}
            message_counts = {}
            for split in ("train", "validation", "test"):
                canonical = root / "prepared" / "canonical" / f"{split}.jsonl"
                sft = root / "prepared" / "sft" / f"{split}.jsonl"
                self.assertTrue(sft.is_file())
                for line in canonical.read_text(encoding="utf-8").splitlines():
                    record = json.loads(line)
                    key = json.dumps(
                        to_training_record(record)["messages"],
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    previous_split = split_for_message.setdefault(key, split)
                    self.assertEqual(previous_split, split)
                    message_counts[key] = message_counts.get(key, 0) + 1
            duplicate_key = json.dumps(
                to_training_record(conversations[0])["messages"],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            self.assertEqual(message_counts[duplicate_key], 2)

    def test_splitter_refuses_to_overwrite_an_existing_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "canonical.jsonl"
            write_jsonl(source, [
                {
                    "record_type": "knowledge.qa",
                    "question": "Question?",
                    "answer": "Answer.",
                },
            ])
            output = root / "prepared"
            prepare_qwen3_splits(source, output)
            with self.assertRaises(FileExistsError):
                prepare_qwen3_splits(source, output)

    def test_resume_requires_matching_run_metadata_and_complete_checkpoint(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "run"
            checkpoint = output / "checkpoint-5"
            checkpoint.mkdir(parents=True)
            run_config = {"trainer": "test", "settings": {"save_steps": 5}}
            (output / "run_config.json").write_text(json.dumps(run_config), encoding="utf-8")
            for name in (
                "trainer_state.json", "optimizer.pt", "scheduler.pt", "rng_state.pth",
                "adapter_config.json", "adapter_model.safetensors",
            ):
                (checkpoint / name).write_text("state", encoding="utf-8")

            self.assertEqual(
                _validate_resume_checkpoint(checkpoint, output, run_config),
                checkpoint.resolve(),
            )
            with self.assertRaisesRegex(ValueError, "training settings differ"):
                _validate_resume_checkpoint(
                    checkpoint, output, {"trainer": "test", "settings": {"save_steps": 10}},
                )
            (checkpoint / "optimizer.pt").unlink()
            with self.assertRaisesRegex(ValueError, "incomplete"):
                _validate_resume_checkpoint(checkpoint, output, run_config)


if __name__ == "__main__":
    unittest.main()
