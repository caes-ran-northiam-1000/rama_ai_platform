import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.knowledge.retriever import BM25Retriever
from rama_slm.knowledge.store import KnowledgeStore


class CanonicalKnowledgeStoreTests(unittest.TestCase):
    def test_schema0_knowledge_qa_is_searchable_and_conversations_are_not_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "canonical.jsonl"
            records = [
                {
                    "record_type": "knowledge.qa",
                    "record_id": "RAMA_QA_01",
                    "question": "What makes life meaningful?",
                    "answer": "Chosen relationships and purposeful commitments can make life meaningful.",
                    "context": "Philosophy",
                    "topic": "Existentialism",
                    "tags": ["meaning", "purpose"],
                },
                {
                    "record_type": "conversation.sft",
                    "record_id": "RAMA_CHAT_01",
                    "messages": [
                        {"role": "user", "content": "What makes life meaningful?"},
                        {"role": "assistant", "content": "This is training data, not evidence."},
                    ],
                },
            ]
            path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")

            documents = KnowledgeStore(path).load()
            hits = BM25Retriever.from_store(path).search("meaningful life relationships", limit=5)

        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0]["record_id"], "RAMA_QA_01")
        self.assertIn("Philosophy", documents[0]["text"])
        self.assertEqual(hits[0]["record_id"], "RAMA_QA_01")
        self.assertNotIn("conversation.sft", {item.get("record_type") for item in documents})


if __name__ == "__main__":
    unittest.main()
