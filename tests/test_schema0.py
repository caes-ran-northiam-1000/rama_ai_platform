import json
import tempfile
import unittest
from pathlib import Path

from rama_finetuner.core import inspect_dataset_folder
from rama_data_analysis.records import save_records
from rama_data_analysis.schema0_io import (
    import_chatgpt_export,
    import_general_file,
    import_source_file,
    parse_generated_records,
    resolve_export_format,
    serialize_csv,
    serialize_jsonl,
    serialize_records,
    serialize_tsv,
)
from scripts.migrate_rama_schema0 import migrate_record
from scripts.prepare_rama_schema0_sft import prepare_sft
from rama_slm.data.schema0 import validate_jsonl, validate_record, write_jsonl
from rama_slm.data.schema0_training import export_sft_jsonl, to_training_record, validate_training_jsonl


class Schema0ValidationTests(unittest.TestCase):
    def test_qa_requires_non_empty_question_and_answer(self):
        record = {"record_type": "knowledge.qa", "question": " What? ", "answer": " This. "}
        self.assertEqual(validate_record(record), [])
        self.assertIn("question: must be a non-empty string", validate_record({
            **record, "question": "  ",
        }))
        self.assertIn("answer: must be a non-empty string", validate_record({
            **record, "answer": "",
        }))

    def test_qa_accepts_optional_metadata_absent_null_and_empty(self):
        base = {"record_type": "knowledge.qa", "question": "Q", "answer": "A"}
        self.assertEqual(validate_record(base), [])
        self.assertEqual(validate_record({
            **base,
            "record_id": None,
            "context": "",
            "language": None,
            "topic": "",
            "tags": [],
            "source_location": None,
        }), [])

    def test_rejects_schema_version_unknown_fields_and_record_types(self):
        record = {"record_type": "knowledge.qa", "question": "Q", "answer": "A"}
        self.assertTrue(validate_record({**record, "schema_version": "rama.data.0"}))
        self.assertTrue(validate_record({**record, "record_type": "preference.dpo"}))

    def test_conversation_accepts_multi_turns_and_system_message(self):
        record = {
            "record_type": "conversation.sft",
            "messages": [
                {"role": "system", "content": "Be clear."},
                {"role": "user", "content": "First question"},
                {"role": "assistant", "content": "First answer"},
                {"role": "user", "content": "Follow-up"},
                {"role": "assistant", "content": "Follow-up answer"},
            ],
        }
        self.assertEqual(validate_record(record), [])

    def test_conversation_rejects_invalid_roles_empty_content_and_missing_roles(self):
        valid = {
            "record_type": "conversation.sft",
            "messages": [
                {"role": "user", "content": "Q"},
                {"role": "assistant", "content": "A"},
            ],
        }
        self.assertTrue(validate_record({
            **valid,
            "messages": [
                {"role": "user", "content": "Q"},
                {"role": "moderator", "content": "A"},
            ],
        }))
        self.assertTrue(validate_record({
            **valid,
            "messages": [
                {"role": "user", "content": " "},
                {"role": "assistant", "content": "A"},
            ],
        }))
        self.assertTrue(validate_record({
            **valid, "messages": [{"role": "user", "content": "Q"}],
        }))

    def test_writer_refuses_overwrite_and_cleans_failed_new_output(self):
        valid = {"record_type": "knowledge.qa", "question": "Q", "answer": "A"}
        invalid = {"record_type": "knowledge.qa", "question": "Q", "answer": ""}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            existing = root / "existing.jsonl"
            existing.write_text("preserve\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                write_jsonl(existing, [valid])
            self.assertEqual(existing.read_text(encoding="utf-8"), "preserve\n")
            failed = root / "failed.jsonl"
            with self.assertRaises(ValueError):
                write_jsonl(failed, [valid, invalid])
            self.assertFalse(failed.exists())


class Schema0TrainingTests(unittest.TestCase):
    def test_sft_export_is_a_separate_minimal_training_contract(self):
        canonical = {
            "record_type": "knowledge.qa",
            "record_id": "QA-1",
            "question": "Question?",
            "answer": "Answer.",
            "context": "Context not retained as separate canonical metadata in SFT.",
            "language": "en",
            "topic": "ethics",
            "tags": ["reviewed"],
            "source_location": "source:4",
        }

        training = to_training_record(canonical)

        self.assertEqual(set(training), {"record_id", "messages"})
        self.assertEqual(training["record_id"], "QA-1")
        self.assertEqual(training["messages"][0]["content"], "Question?\n\nContext:\nContext not retained as separate canonical metadata in SFT.")
        self.assertFalse({"record_type", "topic", "tags", "source_location", "language"} & set(training))

    def test_workspace_json_and_tsv_round_trip_both_schema0_record_types(self):
        examples = (
            {
                "record_type": "conversation.sft",
                "record_id": "conversation-1",
                "messages": [
                    {"role": "system", "content": "Be clear."},
                    {"role": "user", "content": "Question?"},
                    {"role": "assistant", "content": "Answer."},
                    {"role": "user", "content": "Follow-up?"},
                    {"role": "assistant", "content": "Follow-up answer."},
                ],
                "language": "en",
                "topic": "test",
                "tags": ["chat", "multi-turn"],
                "source_location": "source:1",
            },
            {
                "record_type": "knowledge.qa",
                "record_id": "qa-1",
                "question": "Question?",
                "answer": "Answer.",
                "context": "Useful context.",
                "language": "en",
                "topic": "test",
                "tags": ["knowledge", "qa"],
                "source_location": "source:2",
            },
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for record in examples:
                record_type = record["record_type"]
                json_text = serialize_records([record])
                self.assertEqual(parse_generated_records(json_text, record_type), [record])

                tsv_path = root / f"{record_type}.tsv"
                tsv_path.write_text(serialize_tsv([record]), encoding="utf-8")
                imported = import_source_file(
                    tsv_path, expected_record_type=record_type,
                )
                self.assertEqual(imported["skipped"], [])
                self.assertEqual(imported["imported"], [record])

    def test_source_format_export_matches_supported_input_extensions(self):
        examples = (
            (".json", ".json"),
            (".jsonl", ".jsonl"),
            (".ndjson", ".ndjson"),
            (".csv", ".csv"),
            (".tsv", ".tsv"),
            (".pdf", ".json"),
            ("", ".json"),
        )
        for source_suffix, expected in examples:
            with self.subTest(source_suffix=source_suffix):
                self.assertEqual(
                    resolve_export_format("Source format", source_suffix),
                    (expected, expected),
                )

    def test_jsonl_csv_and_tsv_serializers_preserve_schema0_content(self):
        records = [{
            "record_type": "knowledge.qa",
            "record_id": "qa-1",
            "question": "What is RAMA?",
            "answer": "A data format.",
            "tags": ["data", "qa"],
        }]
        jsonl = serialize_jsonl(records)
        self.assertEqual(json.loads(jsonl), records[0])

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for suffix, content, delimiter in (
                (".csv", serialize_csv(records), ","),
                (".tsv", serialize_tsv(records), "\t"),
            ):
                path = root / f"records{suffix}"
                path.write_text(content, encoding="utf-8")
                imported = import_source_file(path, expected_record_type="knowledge.qa")
                self.assertEqual(imported["skipped"], [])
                self.assertEqual(len(imported["imported"]), 1)
                self.assertEqual(imported["imported"][0]["question"], records[0]["question"])
                self.assertEqual(imported["imported"][0]["answer"], records[0]["answer"])
                self.assertEqual(imported["imported"][0]["tags"], records[0]["tags"])
                self.assertEqual(validate_record(imported["imported"][0]), [])
                self.assertIn(delimiter, content.splitlines()[0])

    def test_schema0_export_is_validated_and_never_overwrites_source(self):
        record = {
            "record_type": "knowledge.qa",
            "record_id": "qa-1",
            "question": "Question?",
            "answer": "Answer.",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.tsv"
            source.write_text("original source text", encoding="utf-8")
            output = root / "export.tsv"
            output.write_text(serialize_tsv([record]), encoding="utf-8")
            imported = import_source_file(output, expected_record_type="knowledge.qa")
            self.assertEqual(imported["imported"][0]["question"], "Question?")
            self.assertEqual(source.read_text(encoding="utf-8"), "original source text")
            with self.assertRaises(FileExistsError):
                save_records(output, [record])
            self.assertEqual(source.read_text(encoding="utf-8"), "original source text")

    def test_generated_view_rejects_bad_record_and_other_workspace_type(self):
        qa = {"record_type": "knowledge.qa", "question": "Q", "answer": "A"}
        with self.assertRaisesRegex(ValueError, "workspace exports only"):
            parse_generated_records(serialize_records([qa]), "conversation.sft")
        with self.assertRaisesRegex(ValueError, "Record 1"):
            parse_generated_records('{"record_type":"knowledge.qa","question":"","answer":"A"}', "knowledge.qa")
        with self.assertRaisesRegex(ValueError, "question"):
            serialize_jsonl([{"record_type": "knowledge.qa", "question": "", "answer": "A"}])

    def test_imports_labeled_text_and_markdown_tables(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            transcript = root / "conversation.txt"
            transcript.write_text(
                "User: What is wisdom?\nAssistant: It includes sound judgment.\n",
                encoding="utf-8",
            )
            conversation = import_source_file(transcript)
            self.assertEqual(conversation["imported"][0]["record_type"], "conversation.sft")
            self.assertEqual(conversation["imported"][0]["messages"][0]["content"], "What is wisdom?")

            table = root / "questions.md"
            table.write_text(
                "| question | answer |\n| --- | --- |\n| What is virtue? | A practiced disposition. |\n",
                encoding="utf-8",
            )
            qa = import_source_file(table)
            self.assertEqual(qa["imported"][0]["question"], "What is virtue?")
            self.assertEqual(qa["imported"][0]["answer"], "A practiced disposition.")

    def test_migration_maps_only_compatible_qa_and_conversations(self):
        flat_qa = migrate_record({"input": "Question?", "output": "Answer."})
        self.assertEqual(flat_qa["record_type"], "knowledge.qa")
        self.assertEqual(validate_record(flat_qa), [])

        conversation = migrate_record({
            "record_type": "conversation.sft",
            "content": {
                "messages": [
                    {"role": "user", "content": "Question?"},
                    {"role": "assistant", "content": "Answer."},
                ],
                "target_turn_indices": [1],
            },
            "classification": {"language": "en", "topics": ["ethics"], "tags": []},
        })
        self.assertEqual(conversation["record_type"], "conversation.sft")
        self.assertEqual(validate_record(conversation), [])
        self.assertNotIn("schema_version", conversation)

        with self.assertRaisesRegex(ValueError, "unsupported record type"):
            migrate_record({"record_type": "preference.dpo", "content": {}})
        with self.assertRaisesRegex(ValueError, "partial assistant target"):
            migrate_record({
                "record_type": "conversation.sft",
                "content": {
                    "messages": [
                        {"role": "user", "content": "Q"},
                        {"role": "assistant", "content": "A1"},
                        {"role": "assistant", "content": "A2"},
                    ],
                    "target_turn_indices": [1],
                },
            })

    def test_qa_and_conversation_export_load_and_finetuner_inspection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            canonical = root / "canonical.jsonl"
            qa = {
                "record_type": "knowledge.qa",
                "question": "Question?",
                "answer": "Answer.",
                "context": "Relevant context.",
            }
            conversation = {
                "record_type": "conversation.sft",
                "messages": [
                    {"role": "system", "content": "Be useful."},
                    {"role": "user", "content": "First?"},
                    {"role": "assistant", "content": "First answer."},
                    {"role": "user", "content": "Second?"},
                    {"role": "assistant", "content": "Second answer."},
                ],
            }
            write_jsonl(canonical, [qa, conversation])
            train = export_sft_jsonl(canonical, root / "train.jsonl")
            validation = export_sft_jsonl(canonical, root / "validation.jsonl")
            self.assertEqual(train["records"], 2)
            self.assertEqual(validation["records"], 2)
            self.assertTrue(validate_training_jsonl(root / "train.jsonl")["valid"])

            exported = [json.loads(line) for line in (root / "train.jsonl").read_text().splitlines()]
            self.assertEqual(exported[0]["messages"][0]["content"],
                             "Question?\n\nContext:\nRelevant context.")
            self.assertEqual(len(exported[1]["messages"]), 5)
            inspection = inspect_dataset_folder(root, data_schema="schema0")
            self.assertTrue(inspection["ready"], inspection["splits"])
            self.assertEqual(inspection["splits"]["train"]["records"], 2)

    def test_chatgpt_import_creates_schema0_and_uses_shared_sft_export(self):
        conversation = {
            "id": "chat-1",
            "title": "Simple conversation",
            "current_node": "assistant-node",
            "mapping": {
                "root": {
                    "id": "root",
                    "message": None,
                    "parent": None,
                    "children": ["user-node"],
                },
                "user-node": {
                    "id": "user-node",
                    "parent": "root",
                    "children": ["assistant-node"],
                    "message": {
                        "author": {"role": "user"},
                        "content": {"content_type": "text", "parts": ["Hello?"]},
                    },
                },
                "assistant-node": {
                    "id": "assistant-node",
                    "parent": "user-node",
                    "children": [],
                    "message": {
                        "author": {"role": "assistant"},
                        "content": {"content_type": "text", "parts": ["Hello."]},
                    },
                },
            },
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "chatgpt.json"
            source.write_text(json.dumps([conversation]), encoding="utf-8")
            imported = import_chatgpt_export(source)
            record = imported["imported"][0]
            self.assertEqual(record["record_type"], "conversation.sft")
            self.assertNotIn("schema_version", record)
            self.assertEqual(validate_record(record), [])
            canonical = root / "conversations.jsonl"
            self.assertEqual(save_records(canonical, [record]), 1)
            prepared = root / "prepared.jsonl"
            self.assertEqual(export_sft_jsonl(canonical, prepared)["records"], 1)
            self.assertTrue(validate_training_jsonl(prepared)["valid"])

    def test_general_jsonl_reports_bad_lines_and_shared_sft_export_handles_both_types(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "records.jsonl"
            source.write_text(
                "\n".join((
                    json.dumps({"record_type": "knowledge.qa", "question": "Q?", "answer": "A."}),
                    "{malformed",
                    json.dumps({
                        "record_type": "conversation.sft",
                        "messages": [
                            {"role": "user", "content": "Hello?"},
                            {"role": "assistant", "content": "Hello."},
                        ],
                    }),
                    json.dumps({"record_type": "preference.dpo", "question": "Q?", "answer": "A."}),
                )) + "\n",
                encoding="utf-8",
            )
            result = import_general_file(source)
            self.assertEqual([record["record_type"] for record in result["imported"]], [
                "knowledge.qa", "conversation.sft",
            ])
            self.assertEqual(len(result["skipped"]), 2)
            self.assertEqual(result["skipped"][0]["reason_code"], "invalid_json")
            self.assertEqual(result["skipped"][1]["reason_code"], "unsupported_record_type")
            self.assertTrue(all(not validate_record(record) for record in result["imported"]))

            canonical = root / "canonical.jsonl"
            self.assertEqual(save_records(canonical, result["imported"]), 2)
            self.assertEqual(validate_jsonl(canonical)["records"], 2)
            prepared = root / "train.jsonl"
            self.assertEqual(export_sft_jsonl(canonical, prepared)["records"], 2)
            self.assertTrue(validate_training_jsonl(prepared)["valid"])
            self.assertEqual(result["skipped"][0]["source_location"], f"{source}:2")
            self.assertIn("invalid JSON", result["skipped"][0]["reason"])

    def test_general_csv_grouping_and_explicit_column_mapping(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            conversations = root / "chats.csv"
            conversations.write_text(
                "thread,kind,utterance\n"
                "chat-a,human,Question A\n"
                "chat-a,assistant,Answer A\n"
                "chat-b,user,Question B\n"
                "chat-b,bot,Answer B\n",
                encoding="utf-8",
            )
            imported = import_general_file(
                conversations,
                mapping={"role": "kind", "content": "utterance", "group": "thread"},
            )
            self.assertEqual(len(imported["imported"]), 2)
            self.assertEqual([record["messages"][0]["content"] for record in imported["imported"]], [
                "Question A", "Question B",
            ])
            self.assertEqual(imported["skipped"], [])

            qa_file = root / "custom.csv"
            qa_file.write_text("prompt_text,completion_text\nWhat?,This.\n", encoding="utf-8")
            qa_import = import_source_file(
                qa_file,
                import_format="general",
                mapping={"question": "prompt_text", "answer": "completion_text"},
            )
            self.assertEqual(qa_import["imported"][0]["record_type"], "knowledge.qa")
            self.assertEqual(qa_import["imported"][0]["question"], "What?")
            self.assertEqual(validate_record(qa_import["imported"][0]), [])

            conversation_import = import_source_file(
                qa_file,
                import_format="general",
                expected_record_type="conversation.sft",
                mapping={"question": "prompt_text", "answer": "completion_text"},
            )
            self.assertEqual(
                conversation_import["imported"][0]["messages"],
                [
                    {"role": "user", "content": "What?"},
                    {"role": "assistant", "content": "This."},
                ],
            )

            prompt_completion = root / "prompt-completion.csv"
            prompt_completion.write_text(
                "prompt,completion\nQuestion?,Answer.\n",
                encoding="utf-8",
            )
            sft_import = import_source_file(
                prompt_completion, expected_record_type="conversation.sft",
            )
            self.assertEqual(
                sft_import["imported"][0]["messages"],
                [
                    {"role": "user", "content": "Question?"},
                    {"role": "assistant", "content": "Answer."},
                ],
            )

            message_table = root / "messages.csv"
            message_table.write_text(
                'messages,topic\n'
                '"[{""role"":""user"",""content"":""Hi?""},{""role"":""assistant"",""content"":""Hello.""}]",greeting\n',
                encoding="utf-8",
            )
            message_import = import_source_file(
                message_table, expected_record_type="conversation.sft",
            )
            self.assertEqual(len(message_import["imported"]), 1)
            self.assertEqual(message_import["imported"][0]["messages"][0]["content"], "Hi?")

    def test_auto_import_dispatches_chatgpt_without_rewriting_source(self):
        conversation = {
            "id": "chat-1",
            "current_node": "assistant-node",
            "mapping": {
                "user-node": {
                    "id": "user-node", "parent": None, "children": ["assistant-node"],
                    "message": {"author": {"role": "user"}, "content": {"content_type": "text", "parts": ["Q"]}},
                },
                "assistant-node": {
                    "id": "assistant-node", "parent": "user-node", "children": [],
                    "message": {"author": {"role": "assistant"}, "content": {"content_type": "text", "parts": ["A"]}},
                },
            },
        }
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "chat.json"
            original = json.dumps([conversation])
            source.write_text(original, encoding="utf-8")
            result = import_source_file(source)
            self.assertEqual(result["imported"][0]["record_type"], "conversation.sft")
            self.assertEqual(source.read_text(encoding="utf-8"), original)

    def test_split_preparation_creates_training_folder_without_overwriting(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            train = root / "canonical-train.jsonl"
            validation = root / "canonical-validation.jsonl"
            record = {"record_type": "knowledge.qa", "question": "Q", "answer": "A"}
            write_jsonl(train, [record])
            write_jsonl(validation, [record])
            destination = root / "sft"
            result = prepare_sft(train, validation, destination)
            self.assertEqual(result["counts"], {"train": 1, "validation": 1})
            self.assertTrue(validate_training_jsonl(destination / "train.jsonl")["valid"])
            with self.assertRaises(FileExistsError):
                prepare_sft(train, validation, destination)


if __name__ == "__main__":
    unittest.main()
