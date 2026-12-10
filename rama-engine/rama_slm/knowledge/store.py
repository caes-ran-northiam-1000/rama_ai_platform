from __future__ import annotations

import json
import re
from pathlib import Path

from ..engines.language_policy import extract_document_language
from ..data.schema0 import validate_record
from ..corpus_io import iter_data_files

TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
STOPWORDS = {"a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "for", "from", "has", "have", "how", "i", "in", "into", "is", "it", "its", "of", "on", "or", "that", "the", "their", "this", "to", "was", "were", "what", "when", "where", "which", "who", "with", "would"}
REMOVED_KNOWLEDGE_FIELDS = {
    "quality_metric", "quality_score", "subtopic", "reasoning_approaches", "domain_lenses",
    "represented_stance", "difficulty", "thinker", "thinkers",
}
PROVENANCE_FIELDS = {
    "license", "source_id", "source_type", "quotation_type", "source_title", "source_path",
}


def _active_document(raw: dict) -> dict:
    """Remove retired analysis fields while retaining source attribution."""
    document = dict(raw)
    if not document.get("tags"):
        document["tags"] = document.get("thinkers") or document.get("thinker") or ""
    language = extract_document_language(document)
    if language:
        document["language"] = language
    for field in REMOVED_KNOWLEDGE_FIELDS:
        document.pop(field, None)
    return document

def tokenize(text: str) -> list[str]:
    return [word.casefold() for word in TOKEN_RE.findall(text) if word.casefold() not in STOPWORDS]

class KnowledgeStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        documents = []
        with self.path.open("r", encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                raw = json.loads(line)
                if str(raw.get("quality_metric_status") or "").strip().casefold() == "nope":
                    continue
                if raw.get("record_type") == "conversation.sft":
                    continue
                doc = _active_document(raw)
                if doc.get("record_type") == "knowledge.qa":
                    question = str(doc.get("question") or "").strip()
                    answer = str(doc.get("answer") or "").strip()
                    if not question or not answer:
                        raise ValueError(f"{self.path}:{number}: knowledge.qa needs question and answer.")
                    record_id = str(doc.get("record_id") or f"{self.path.name}:{number}")
                    context = str(doc.get("context") or "").strip()
                    doc.update({
                        "document_id": record_id,
                        "record_id": record_id,
                        "text": f"{answer}\n\n{context}" if context else answer,
                    })
                    doc.pop("record_type", None)
                    doc.pop("answer", None)
                    doc.pop("context", None)
                doc.pop("quality_metric_status", None)
                if not doc.get("text"):
                    raise ValueError(f"{self.path}:{number}: knowledge text is required.")
                documents.append(doc)
        return documents

    def save(self, documents: list[dict]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            for doc in documents:
                handle.write(json.dumps(doc, ensure_ascii=False) + "\n")
        temporary.replace(self.path)

def ingest_sources(source: str | Path, store_path: str | Path, chunk_chars: int = 1200) -> dict[str, int]:
    source, store = Path(source), KnowledgeStore(store_path)
    files = iter_data_files(source) if source.is_dir() else [source]
    known = {doc.get("document_id") for doc in store.load()}
    added, skipped = [], 0
    allowed = {".txt", ".md", ".rst", ".jsonl"}
    for path in files:
        if path.suffix.casefold() not in allowed:
            continue
        if path.suffix.casefold() == ".jsonl":
            for line_num, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                raw = json.loads(line)
                if str(raw.get("status") or "").casefold() == "removed":
                    skipped += 1
                    continue
                if str(raw.get("quality_metric_status") or "").casefold() == "nope":
                    skipped += 1
                    continue
                record_type = raw.get("record_type")
                if record_type == "conversation.sft":
                    skipped += 1
                    continue
                if record_type == "knowledge.qa":
                    errors = validate_record(raw)
                    if errors:
                        raise ValueError(
                            f"{path}:{line_num}: invalid Schema 0 record: {'; '.join(errors)}"
                        )
                    text = str(raw["answer"]).strip()
                    context = str(raw.get("context") or "").strip()
                    if context:
                        text += "\n\nContext:\n" + context
                else:
                    text = str(raw.get("text", raw.get("content", ""))).strip()
                if not text:
                    continue
                doc_id = str(raw.get("document_id") or raw.get("record_id") or f"{path.stem}:{line_num}")
                if doc_id in known:
                    skipped += 1
                    continue
                controls = {"document_id", "text", "content", "context", "metadata", "question", "instruction", "schema_version", "record_id", "split", "task_type", "input", "output", "target"}
                controls.update({"record_type", "answer", "messages"})
                controls.update(PROVENANCE_FIELDS)
                language = extract_document_language(raw)
                standard_context = [f"language: {language}"] if language else []
                extra_data = []
                for key, value in raw.items():
                    normalized_key = str(key).casefold()
                    if (value is None or not str(value).strip()
                            or normalized_key in {"language", "lang", "content_language"}
                            or normalized_key in controls
                            or normalized_key in REMOVED_KNOWLEDGE_FIELDS
                            or normalized_key.startswith("_rama_")):
                        continue
                    item = str(value) if normalized_key == "extra_data" else f"{key}: {value}"
                    if normalized_key in {"topic", "tags", "thinkers", "thinker", "source_location",
                                           "language", "task_operation", "quality_metric_status"}:
                        standard_context.append(item)
                    else:
                        extra_data.append(item)
                if standard_context:
                    text += "\n\nRelated context:\n" + "\n".join(standard_context)
                if extra_data:
                    text += "\n\nExtra data:\n" + "\n".join(f"- {item}" for item in extra_data)
                added.append({"document_id": doc_id, "text": text,
                              **({"record_id": doc_id} if record_type == "knowledge.qa" else {}),
                              "language": language,
                              "question": str(raw.get("question", "")),
                              "instruction": str(raw.get("instruction", "")),
                              "topic": str(raw.get("topic", "")),
                              "tags": str(raw.get("tags") or raw.get("thinkers") or raw.get("thinker") or ""),
                              "source_location": str(raw.get("source_location") or f"{path}:{line_num}"),
                              **{field: raw[field] for field in PROVENANCE_FIELDS if raw.get(field) is not None}})
                known.add(doc_id)
            continue
        content = path.read_text(encoding="utf-8")
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", content) if part.strip()]
        chunk_index = 0
        for paragraph_index, paragraph in enumerate(paragraphs, 1):
            for start in range(0, len(paragraph), max(100, chunk_chars)):
                text = paragraph[start:start + max(100, chunk_chars)].strip()
                if not text:
                    continue
                chunk_index += 1
                doc_id = f"{path.resolve()}#chunk-{chunk_index}"
                if doc_id in known:
                    skipped += 1
                    continue
                added.append({"document_id": doc_id, "text": text,
                              "source_location": f"paragraph {paragraph_index}, chunk {chunk_index}"})
                known.add(doc_id)
    store.save(store.load() + added)
    return {"added": len(added), "skipped_existing": skipped, "total": len(store.load())}
