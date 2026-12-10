import csv
import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.data.feedback import (
    FEEDBACK_FIELDS,
    append_feedback,
    ensure_feedback_file,
    read_feedback_file,
    set_master_rating,
)


class FeedbackStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / "feedback.tsv"

    def tearDown(self):
        self.temporary.cleanup()

    def test_creates_exact_header_and_appends_escaped_nullable_records(self):
        ensure_feedback_file(self.path)
        first = append_feedback(
            self.path,
            question="What is wisdom?\tA question",
            original_answer='Original "answer"\nsecond line',
            correct_answer="A considered judgment.",
            messages=[{"role": "user", "content": "What is wisdom?"}],
            tags=["ethics", "judgment"],
            rating=10,
        )
        second = append_feedback(self.path, question="Another question")

        with self.path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, delimiter="\t")
            rows = list(reader)
            self.assertEqual(reader.fieldnames, list(FEEDBACK_FIELDS))
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(first["feedback_id"], second["feedback_id"])
        self.assertEqual(rows[0]["question"], "What is wisdom?\tA question")
        self.assertEqual(rows[0]["original_answer"], 'Original "answer"\nsecond line')
        self.assertEqual(json.loads(rows[0]["messages"])[0]["role"], "user")
        self.assertEqual(json.loads(rows[0]["tags"]), ["ethics", "judgment"])
        self.assertEqual(rows[0]["master_rating"], "")
        self.assertEqual(rows[1]["original_answer"], "")
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_rating_and_trust_require_explicit_valid_values(self):
        with self.assertRaisesRegex(ValueError, "rating"):
            append_feedback(self.path, question="Q", rating=7)
        with self.assertRaisesRegex(ValueError, "feedback_category"):
            append_feedback(self.path, question="Q", feedback_category="good")
        with self.assertRaisesRegex(ValueError, "master_rating"):
            append_feedback(self.path, question="Q", master_rating=2)

        saved = append_feedback(self.path, question="Q", correct_answer="Verified text")
        self.assertEqual(read_feedback_file(self.path)[0]["master_rating"], "")
        set_master_rating(self.path, saved["feedback_id"], 1)
        self.assertEqual(read_feedback_file(self.path)[0]["master_rating"], "1")
        set_master_rating(self.path, saved["feedback_id"], None)
        self.assertEqual(read_feedback_file(self.path)[0]["master_rating"], "")

    def test_schema0_migration_keeps_backup_and_marks_rows_unverified(self):
        original = (
            "record_type\trecord_id\tquestion\tanswer\tcontext\tmessages\t"
            "language\ttopic\ttags\tsource_location\textra_data\n"
            'knowledge.qa\tlegacy_1\tQuestion?\t"Answer with\nnewline"\tcontext\t'
            '\t en\tphilosophy\t"[""logic""]"\tarchive\t"{\"review_note\":\"keep\"}"\n'
            'knowledge.qa\tlegacy_1\tSecond?\tSecond answer.\t\t\ten\tphilosophy\t\t\t\n'
        )
        self.path.write_text(original, encoding="utf-8")

        ensure_feedback_file(self.path)

        rows = read_feedback_file(self.path)
        backups = list(self.path.parent.glob("feedback.tsv.bak*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), original)
        self.assertEqual(rows[0]["feedback_id"], "legacy_1")
        self.assertEqual(rows[0]["correct_answer"], "Answer with\nnewline")
        self.assertEqual(rows[0]["original_answer"], "")
        self.assertEqual(rows[0]["master_rating"], "")
        self.assertNotEqual(rows[0]["feedback_id"], rows[1]["feedback_id"])
        self.assertIn("review_note", rows[0]["context"])

    def test_new_feedback_requires_the_original_question(self):
        with self.assertRaisesRegex(ValueError, "original question"):
            append_feedback(self.path, original_answer="An answer")

    def test_trust_update_rejects_unknown_records(self):
        with self.assertRaisesRegex(ValueError, "not found"):
            set_master_rating(self.path, "missing", 1)


if __name__ == "__main__":
    unittest.main()