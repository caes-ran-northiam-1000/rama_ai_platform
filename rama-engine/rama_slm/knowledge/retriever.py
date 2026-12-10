"""A compact Okapi BM25 retriever with no third-party dependency."""
from __future__ import annotations

import math
import json
import re
import sqlite3
import threading
from contextlib import closing
from collections import Counter
from pathlib import Path

from .store import KnowledgeStore, tokenize
from ..engines.language_policy import extract_document_language, is_english_document
from ..data.feedback import ensure_feedback_file, read_feedback_file

REMOVED_DOCUMENT_FIELDS = {
    "quality_metric", "quality_score", "subtopic", "reasoning_approaches", "domain_lenses",
    "represented_stance", "difficulty", "quality_metric_status",
}


def _clean_document(raw: dict) -> dict:
    document = dict(raw)
    if not document.get("tags"):
        document["tags"] = document.get("thinker") or document.get("thinkers") or ""
    language = extract_document_language(document)
    if language:
        document["language"] = language
    for field in (*REMOVED_DOCUMENT_FIELDS, "thinker", "thinkers"):
        document.pop(field, None)
    return document

class BM25Retriever:
    def __init__(self, documents: list[dict], k1: float = 1.5, b: float = 0.75):
        self.documents = [
            _clean_document(document) for document in documents
            if str(document.get("quality_metric_status") or "").strip().casefold() != "nope"
            and is_english_document(document)
        ]
        documents = self.documents
        self.k1, self.b = k1, b
        # Keep question and topical metadata in separate boosted fields so
        # question-shaped training records remain findable even when an answer
        # uses different vocabulary.
        self.tokens = [tokenize(doc.get("text", "")) for doc in documents]
        self.question_tokens = [tokenize(doc.get("question", "")) for doc in documents]
        self.topic_tokens = [tokenize(" ".join(str(doc.get(key, "")) for key in
                                                ("topic", "tags", "perspective")))
                             for doc in documents]
        self.instruction_tokens = [tokenize(doc.get("instruction", "")) for doc in documents]
        self.lengths = [len(doc) for doc in self.tokens]
        self.average_length = sum(self.lengths) / max(1, len(self.lengths))
        self.document_frequency = Counter(
            term for fields in zip(self.tokens, self.question_tokens,
                                   self.topic_tokens, self.instruction_tokens)
            for term in set().union(*(set(field) for field in fields))
        )

    @classmethod
    def from_store(cls, path):
        if Path(path).suffix.casefold() in {".sqlite", ".db"}:
            return SQLiteFTSRetriever(path)
        return cls(KnowledgeStore(path).load())

    def search(self, query: str, limit: int = 5) -> list[dict]:
        terms = tokenize(query)
        if not terms or not self.documents:
            return []
        results = []
        count = len(self.documents)
        for index, (doc, words) in enumerate(zip(self.documents, self.tokens)):
            frequencies = Counter(words)
            question_frequencies = Counter(self.question_tokens[index])
            topic_frequencies = Counter(self.topic_tokens[index])
            instruction_frequencies = Counter(self.instruction_tokens[index])
            score = 0.0
            for term in terms:
                frequency = frequencies[term]
                question_frequency = question_frequencies[term]
                topic_frequency = topic_frequencies[term]
                instruction_frequency = instruction_frequencies[term]
                if not any((frequency, question_frequency, topic_frequency, instruction_frequency)):
                    continue
                df = self.document_frequency[term]
                idf = math.log(1 + (count - df + 0.5) / (df + 0.5))
                denominator = frequency + self.k1 * (1 - self.b + self.b * self.lengths[index] / max(self.average_length, 1.0))
                if frequency:
                    score += idf * frequency * (self.k1 + 1) / denominator
                if question_frequency:
                    score += 3.5 * idf * question_frequency / (question_frequency + 1.0)
                if topic_frequency:
                    score += 2.5 * idf * topic_frequency / (topic_frequency + 1.0)
                if instruction_frequency:
                    score += 1.5 * idf * instruction_frequency / (instruction_frequency + 1.0)
            if score > 0:
                results.append({**doc, "score": score})
        return sorted(results, key=lambda item: (-item["score"], item.get("document_id", "")))[:limit]


class FeedbackTSVRetriever:
    """Retrieve only explicitly trusted corrections from the feedback store."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._signature = None
        self._documents: list[dict] = []
        self._retriever = BM25Retriever([])
        self._refresh()

    @property
    def document_count(self) -> int:
        self._refresh()
        return len(self._documents)

    @property
    def documents(self) -> list[dict]:
        self._refresh()
        with self._lock:
            return [dict(document) for document in self._documents]

    @staticmethod
    def _normalize_question(question: str) -> str:
        return " ".join(re.findall(r"\w+", str(question).casefold(), flags=re.UNICODE))

    def find_exact(self, question: str) -> dict | None:
        """Return the latest explicitly trusted correction for an exact question."""
        target = self._normalize_question(question)
        if not target:
            return None
        self._refresh()
        with self._lock:
            for document in reversed(self._documents):
                if self._normalize_question(document.get("question", "")) == target:
                    return dict(document)
        return None

    def _refresh(self) -> None:
        try:
            stat = self.path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
        except FileNotFoundError:
            signature = None
        with self._lock:
            if signature == self._signature:
                return
            ensure_feedback_file(self.path)
            try:
                stat = self.path.stat()
                signature = (stat.st_mtime_ns, stat.st_size)
            except FileNotFoundError:
                signature = None
            documents: list[dict] = []
            if signature is not None and signature[1] > 0:
                for raw in read_feedback_file(self.path):
                    if raw["master_rating"] != "1":
                        continue
                    question = raw["question"].strip()
                    answer = raw["correct_answer"].strip()
                    if not question or not answer:
                        continue
                    support = [raw["user_comment"].strip(), raw["context"].strip()]
                    text = answer
                    if any(support):
                        text += "\nSupporting context:\n" + "\n".join(item for item in support if item)
                    feedback_id = raw["feedback_id"]
                    documents.append({
                        "document_id": f"trusted-feedback:{feedback_id}",
                        "record_id": feedback_id,
                        "feedback_id": feedback_id,
                        "source_type": "trusted_feedback",
                        "question": question,
                        "output": answer,
                        "correct_answer": answer,
                        "topic": raw["topic"],
                        "tags": raw["tags"],
                        "language": raw["language"],
                        "text": text,
                        "context": raw["context"],
                        "user_comment": raw["user_comment"],
                        "source_location": raw["source_location"] or f"feedback.tsv:{feedback_id}",
                    })
            self._documents = documents
            self._retriever = BM25Retriever(documents)
            self._signature = signature

    def search(self, query: str, limit: int = 5) -> list[dict]:
        self._refresh()
        return self._retriever.search(query, limit)


class SQLiteFTSRetriever:
    """Disk-backed full-text index for corpora too large for a Python token index."""
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(f"RAG search index not found: {self.path}")
        with closing(sqlite3.connect(self.path)) as connection:
            self.document_count = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]

    def search(self, query: str, limit: int = 5) -> list[dict]:
        terms = list(dict.fromkeys(tokenize(query)))
        if not terms or limit < 1:
            return []
        match = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
        with closing(sqlite3.connect(self.path)) as connection:
            columns = [row[1] for row in connection.execute("PRAGMA table_info(rag_fts)")]
            weights = [0.0 if name == "document_id" else
                       {"question": 3.5, "topical": 2.5, "instruction": 1.5, "text": 1.0}.get(name, 0.0)
                       for name in columns]
            weight_sql = ", ".join(str(value) for value in weights)
            sql = f"""
                SELECT documents.payload, bm25(rag_fts, {weight_sql}) AS rank
                FROM rag_fts JOIN documents ON documents.rowid = rag_fts.rowid
                WHERE rag_fts MATCH ?
                  AND lower(COALESCE(json_extract(documents.payload, '$.quality_metric_status'), '')) != 'nope'
                ORDER BY rank
            """
            cursor = connection.execute(sql, (match,))
            results = []
            while len(results) < limit:
                rows = cursor.fetchmany(max(limit * 4, 50))
                if not rows:
                    break
                for payload, rank in rows:
                    document = _clean_document(json.loads(payload))
                    if not is_english_document(document):
                        continue
                    results.append({**document, "score": -float(rank)})
                    if len(results) >= limit:
                        break
        return results


def build_search_index(knowledge_jsonl: str | Path, index_path: str | Path) -> int:
    """Build a compact FTS5 index over JSONL knowledge without loading it all in memory."""
    knowledge_jsonl, index_path = Path(knowledge_jsonl), Path(index_path)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = index_path.with_suffix(index_path.suffix + ".tmp")
    temporary.unlink(missing_ok=True)
    count = 0
    try:
        with closing(sqlite3.connect(temporary)) as connection:
            connection.execute("PRAGMA journal_mode=OFF")
            connection.execute("PRAGMA synchronous=OFF")
            connection.execute("CREATE TABLE documents (document_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL)")
            connection.execute(
                "CREATE VIRTUAL TABLE rag_fts USING fts5(document_id UNINDEXED, question, topical, instruction, text, tokenize='unicode61 remove_diacritics 2')"
            )
            with knowledge_jsonl.open("r", encoding="utf-8") as handle:
                for line_number, line in enumerate(handle, 1):
                    if not line.strip():
                        continue
                    raw_document = json.loads(line)
                    if str(raw_document.get("quality_metric_status") or "").strip().casefold() == "nope":
                        continue
                    document = _clean_document(raw_document)
                    document_id = str(document.get("document_id", ""))
                    text = str(document.get("text") or "").strip()
                    if not document_id or not text:
                        raise ValueError(f"{knowledge_jsonl}:{line_number}: document_id and text are required.")
                    payload = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
                    cursor = connection.execute(
                        "INSERT INTO documents(document_id, payload) VALUES (?, ?)",
                        (document_id, payload),
                    )
                    rowid = cursor.lastrowid
                    topical = " ".join(str(document.get(field, "")) for field in
                                       ("topic", "tags", "perspective"))
                    connection.execute(
                        "INSERT INTO rag_fts(rowid, document_id, question, topical, instruction, text) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (rowid, document_id, document.get("question", ""), topical,
                         document.get("instruction", ""), text),
                    )
                    count += 1
                    if count % 2000 == 0:
                        connection.commit()
            connection.commit()
        temporary.replace(index_path)
        return count
    finally:
        temporary.unlink(missing_ok=True)
