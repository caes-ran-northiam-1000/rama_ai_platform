import json
import csv
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.schema0 import validate_record
from rama_data_analysis.records import (
    load_records,
    load_records_for_editor,
    new_conversation_record,
    new_qa_record,
    parse_messages_cell,
    save_records,
)


class RDWRecordTests(unittest.TestCase):
    def test_new_records_use_schema0_types_and_shapes(self):
        qa = new_qa_record()
        conversation = new_conversation_record()

        self.assertEqual(qa["record_type"], "knowledge.qa")
        self.assertEqual(set(qa), {
            "record_type", "record_id", "question", "answer", "context",
            "language", "topic", "tags", "source_location",
        })
        self.assertEqual(conversation["record_type"], "conversation.sft")
        self.assertEqual(conversation["messages"], [
            {"role": "user", "content": ""},
            {"role": "assistant", "content": ""},
        ])

    def test_load_and_save_schema0_records_preserves_unicode_and_source(self):
        qa = {
            **new_qa_record(),
            "record_id": "qa-1",
            "question": "What is ālayavijñāna?",
            "answer": "A concept in Yogācāra Buddhist philosophy.",
        }
        conversation = {
            **new_conversation_record(),
            "record_id": "chat-1",
            "messages": [
                {"role": "system", "content": "Answer carefully."},
                {"role": "user", "content": "What does this term mean?"},
                {"role": "assistant", "content": "It refers to store consciousness."},
                {"role": "user", "content": "Can you clarify?"},
                {"role": "assistant", "content": "It is a Yogācāra concept."},
            ],
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "input.jsonl"
            source.write_text(
                "\n".join(json.dumps(item, ensure_ascii=False) for item in (qa, conversation)) + "\n",
                encoding="utf-8",
            )
            original_source = source.read_bytes()
            loaded = load_records(source)
            self.assertEqual(loaded, [qa, conversation])

            output = root / "output.jsonl"
            self.assertEqual(save_records(output, loaded), 2)
            self.assertEqual(load_records(output), loaded)
            self.assertEqual(source.read_bytes(), original_source)

    def test_unsupported_or_invalid_record_rejects_complete_input(self):
        unsupported = {"record_type": "preference.dpo"}
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "mixed.jsonl"
            source.write_text(
                json.dumps({
                    "record_type": "knowledge.qa",
                    "question": "Q",
                    "answer": "A",
                }) + "\n" + json.dumps(unsupported) + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "record_type"):
                load_records(source)

    def test_duplicate_json_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "duplicate.jsonl"
            source.write_text(
                '{"record_type":"knowledge.qa","record_type":"conversation.sft"}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                load_records(source)

    def test_tsv_import_maps_schema0_qa_and_round_trips_unicode(self):
        record = {
            **new_qa_record(),
            "record_id": "RAMA_01",
            "question": "What is ālayavijñāna?",
            "answer": "A Yogācāra concept.\nA second line.",
            "language": "en",
            "topic": "Buddhist philosophy",
            "tags": ["The Buddha", "Yogācāra"],
            "source_location": "https://example.test/entry",
            "context": "Preserve context.",
        }
        with tempfile.TemporaryDirectory() as temporary:
            tsv_path = Path(temporary) / "records.tsv"
            save_records(tsv_path, [record])
            self.assertEqual(load_records(tsv_path), [record])

    def test_tsv_imports_long_form_multiturn_conversations(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "conversation.tsv"
            source.write_text(
                "record_type\trecord_id\trole\tcontent\tlanguage\ttags\n"
                "conversation.sft\tchat-1\tsystem\tBe careful.\ten\t[\"test\"]\n"
                "conversation.sft\tchat-1\tuser\tFirst question\ten\t[\"test\"]\n"
                "conversation.sft\tchat-1\tassistant\tFirst answer\ten\t[\"test\"]\n"
                "conversation.sft\tchat-1\tuser\tFollow-up\ten\t[\"test\"]\n"
                "conversation.sft\tchat-1\tassistant\tFollow-up answer\ten\t[\"test\"]\n",
                encoding="utf-8",
            )
            records = load_records(source)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["record_id"], "chat-1")
            self.assertEqual([item["role"] for item in records[0]["messages"]], [
                "system", "user", "assistant", "user", "assistant",
            ])

    def test_tsv_import_accepts_legacy_outer_quoted_conversation_json(self):
        messages = [
            {"role": "user", "content": "Question?"},
            {"role": "assistant", "content": "Answer."},
        ]
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "legacy.tsv"
            wrapped = '"' + json.dumps(messages, separators=(",", ":")) + '"'
            with source.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
                writer.writerow(("record_type", "record_id", "messages", "language", "topic", "tags", "source_location"))
                writer.writerow(("conversation.sft", "conv-1", wrapped, "en", "", "", ""))
            self.assertEqual(load_records(source)[0]["messages"], messages)

    def test_editor_load_keeps_malformed_message_json_editable(self):
        malformed = '[{"role":"user","content":"unfinished"}'
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "invalid.tsv"
            source.write_text(
                "record_type\trecord_id\tmessages\tlanguage\ttopic\ttags\tsource_location\n"
                f"conversation.sft\tconv-bad\t{malformed}\ten\t\t\t\n",
                encoding="utf-8",
            )
            records, warnings = load_records_for_editor(source)
            self.assertEqual(records[0]["messages"], malformed)
            self.assertTrue(any("invalid messages JSON" in warning for warning in warnings))
            with self.assertRaisesRegex(ValueError, "invalid messages JSON"):
                load_records(source)

    def test_editor_load_keeps_empty_messages_row_visible(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "empty-messages.tsv"
            source.write_text(
                "record_type\trecord_id\tmessages\tlanguage\ttopic\ttags\tsource_location\n"
                "conversation.sft\tconv-empty\t\ten\t\t\t\n",
                encoding="utf-8",
            )
            records, warnings = load_records_for_editor(source)
            self.assertEqual(records[0]["messages"], "")
            self.assertTrue(any("messages cell is empty" in warning for warning in warnings))

    def test_editor_load_keeps_unsupported_types_unknown_columns_and_extra_cells(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "mixed-invalid.tsv"
            with source.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
                writer.writerow(("record_type", "record_id", "question", "answer", "extra"))
                writer.writerow(("preference.dpo", "dpo-1", "Prompt", "Preferred", "extra value"))
                writer.writerow(("knowledge.qa", "qa-1", "Question", "Answer", "unmapped value"))
                writer.writerow(("knowledge.qa", "qa-2", "Question", "Answer", "unmapped value", "overflow"))

            records, warnings = load_records_for_editor(source)

            self.assertEqual(len(records), 3)
            self.assertEqual(records[0]["record_type"], "preference.dpo")
            self.assertEqual(records[0]["extra"], "extra value")
            self.assertEqual(records[1]["extra"], "unmapped value")
            self.assertIn("extra", records[1])
            self.assertEqual(records[2]["_extra_cells"], ["overflow"])
            self.assertTrue(all(
                "record_type" in error or "unknown fields" in error
                for record in records
                for error in validate_record(record)
            ))
            self.assertTrue(any("unsupported or missing record_type" in warning for warning in warnings))
            self.assertTrue(any("extra cell(s)" in warning for warning in warnings))

    def test_editor_load_retains_raw_lines_when_tsv_quoting_is_broken(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "broken-quotes.tsv"
            source.write_text(
                'record_type\trecord_id\tquestion\tanswer\n'
                'knowledge.qa\tqa-1\t"unterminated question\tAnswer\n'
                'knowledge.qa\tqa-2\tQuestion\tAnswer\n',
                encoding="utf-8",
            )
            records, warnings = load_records_for_editor(source)

            self.assertEqual(len(records), 3)
            self.assertTrue(all("_raw_tsv_line" in record for record in records))
            self.assertTrue(all(validate_record(record) for record in records))
            self.assertTrue(any("malformed TSV quoting" in warning for warning in warnings))

    def test_tsv_editor_recovery_preserves_split_answer_and_flags_incomplete_row(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "split.tsv"
            source.write_text(
                "record_type\trecord_id\tquestion\tanswer\tcontext\tlanguage\ttopic\ttags\tsource_location\n"
                "knowledge.qa\tRAMA_70\tQuestion?\tAnswer prefix\t\ten\tphilosophy\t\t\n"
                + ("Answer continuation that was split from the prior answer. " * 3)
                + "\tRAMA_71\ten\tdaoism\t"
                "Laozi; Zhuangzi\thttps://example.test/daoism\t\t\n",
                encoding="utf-8",
            )
            records, warnings = load_records_for_editor(source)

            self.assertEqual(len(records), 2)
            self.assertEqual(
                records[0]["answer"],
                "Answer prefix\n" + "Answer continuation that was split from the prior answer. " * 3,
            )
            self.assertEqual(records[1]["record_id"], "RAMA_71")
            self.assertEqual(records[1]["question"], "")
            self.assertEqual(records[1]["answer"], "")
            self.assertEqual(records[1]["tags"], ["Laozi", "Zhuangzi"])
            self.assertEqual(len(warnings), 1)

    def test_existing_destination_requires_explicit_overwrite_and_is_backed_up(self):
        record = {
            **new_qa_record(),
            "question": "Q",
            "answer": "A",
        }
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "records.jsonl"
            destination.write_text("keep me\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                save_records(destination, [record])
            self.assertEqual(destination.read_text(encoding="utf-8"), "keep me\n")

            record["answer"] = "Updated."
            save_records(destination, [record], overwrite_existing=True)
            self.assertEqual(load_records(destination), [record])
            self.assertEqual(
                destination.with_name(destination.name + ".bak").read_text(encoding="utf-8"),
                "keep me\n",
            )


if __name__ == "__main__":
    unittest.main()
