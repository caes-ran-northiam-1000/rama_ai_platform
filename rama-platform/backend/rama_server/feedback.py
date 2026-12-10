"""Feedback store — JSONL canonical, TSV read-compatible for migration.

One JSON object per line in ``feedback.jsonl``. Legacy ``feedback.tsv`` files
are still readable (and auto-migrated on first write) so existing data is
never lost. The previous hand-rolled TSV escape dialect (``\\n``/``\\t``) is
only used on the TSV read path.

Fixes over the legacy writer:
- ``tags`` and ``messages`` are native JSON values, not embedded JSON strings.
- Appends are O(1); ``set_*`` rewrites are atomic under a lock.
- No size-based rotation that silently dropped trusted corrections.
- ``master_rating`` changes are atomic rewrites, audited by the caller.
"""
from __future__ import annotations

import csv
import copy
import datetime
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Any

FEEDBACK_FIELDS = [
    "record_type", "feedback_id", "feedback_type", "question", "original_answer",
    "correct_answer", "alternate_answers", "reasoning", "context", "messages", "language", "topic", "tags",
    "source_location", "rating", "feedback_category", "error-category",
    "user_comment", "master_rating", "review_type", "original_rating",
    "corrected_rating", "timestamp", "user_id", "username",
]
USER_FIELDS = {
    "question", "original_answer", "correct_answer", "alternate_answers", "reasoning",
    "feedback_type", "context", "messages",
    "language", "topic", "tags", "source_location", "rating", "feedback_category",
    "error_category", "user_comment", "review_type", "original_rating",
    "corrected_rating", "conversation_id", "turn_index", "message_id", "model",
    "context_messages", "possible_prompts", "evidence_items", "aspects", "title", "title ", "rating_scale",
    "collection", "parent_record_id", "extensions",
}
FEEDBACK_TYPES = {"evaluation", "correction", "rating", "report", "review"}
REVIEW_TYPES = ["accuracy", "completeness", "clarity", "tone", "factuality",
                "safety", "style", "grounding", "other"]
_LIMITS = {"question": 20_000, "original_answer": 200_000, "context": 50_000,
           "user_comment": 5_000, "reasoning": 50_000}
MAX_ALTERNATE_ANSWERS = 5
MAX_ANSWER_CHARS = 200_000
RATING_VALUES = {"", "0", "1", "2", "3", "4", "5"}

# Legacy TSV reader needs an effectively unbounded field size.
csv.field_size_limit(sys.maxsize)


def _unescape(value: str) -> str:
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            out.append({"n": "\n", "t": "\t", "\\": "\\"}.get(nxt, "\\" + nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def public_row(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _as_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return [part.strip() for part in value.split(",") if part.strip()]
    return []


def _rating100(value: Any, scale: Any = None) -> int | None:
    if value in (None, ""):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    # Legacy 0–5 values map to the new 0–100 scale in 20-point steps.
    if isinstance(scale, dict) and int(scale.get("max", 5) or 5) == 100:
        return max(0, min(100, n))
    return n * 20 if 0 <= n <= 5 else max(0, min(100, n))


def _schema_record(raw: dict, record_number: int = 1) -> dict:
    """Convert a flat legacy row or canonical row into schema v1."""
    if raw.get("schema") == "rama_feedback_schema" and isinstance(raw.get("feedback"), dict):
        record = copy.deepcopy(raw)
        # Normalize the historical typo so the persisted schema has one title key.
        if "title" not in record and "title " in record:
            record["title"] = record.pop("title ")
        fb = record["feedback"]
    else:
        timestamp = str(raw.get("timestamp") or datetime.datetime.now().astimezone().isoformat(timespec="seconds"))
        try:
            messages = raw.get("messages", [])
            if isinstance(messages, str):
                messages = json.loads(messages) if messages else []
        except json.JSONDecodeError:
            messages = []
        if isinstance(messages, dict):
            messages = messages.get("messages", [])
        context_messages = []
        message_source = raw.get("context_messages") or messages
        for m in message_source if isinstance(message_source, list) else []:
            if isinstance(m, dict):
                role = str(m.get("role") or "user")
                txt = m.get("text", m.get("content", ""))
                if isinstance(txt, str):
                    context_messages.append({"role": role, "text": txt})
        urls = []
        for e in _as_list(raw.get("evidence_items")):
            if isinstance(e, dict):
                urls.extend(u for u in e.get("urls", []) if isinstance(u, str))
        source_location = str(raw.get("source_location") or "")
        if source_location.startswith(("http://", "https://")):
            urls.append(source_location)
        urls = list(dict.fromkeys(urls))
        evidence_items = [e for e in _as_list(raw.get("evidence_items")) if isinstance(e, dict)]
        if not evidence_items and urls:
            evidence_items = [{"evidence_id": "ev_01", "urls": urls, "retrieved_at": timestamp}]
        ev_ids = [e["evidence_id"] for e in evidence_items]
        original = str(raw.get("original_answer") or "")
        raw_original_rating = raw.get("original_rating")
        if raw_original_rating in (None, ""):
            raw_original_rating = raw.get("rating")
        original_rating = _rating100(raw_original_rating, raw.get("rating_scale"))
        answers = []
        if original:
            answers.append({"answer_id": "ans_orig", "role": "original", "text": original,
                            "rating": original_rating, "is_preferred": False, "evidence_ids": []})
        correct = str(raw.get("correct_answer") or "")
        alts = _as_list(raw.get("alternate_answers"))
        if correct and not any(isinstance(a, dict) and a.get("answer") == correct for a in alts):
            alts.insert(0, {"answer": correct, "rating": raw.get("corrected_rating")})
        for i, item in enumerate(alts):
            if not isinstance(item, dict) or not isinstance(item.get("answer"), str) or not item["answer"].strip():
                continue
            role = "user_chosen" if i == 0 else "alternate"
            answers.append({"answer_id": "ans_user" if i == 0 else f"ans_alt_{i}",
                            "role": role, "text": item["answer"],
                            "rating": _rating100(item.get("rating"), raw.get("rating_scale")), "is_preferred": False,
                            "evidence_ids": ev_ids.copy()})
        master = str(raw.get("master_rating") or "")
        status = "trusted" if master == "1" else "excluded" if master == "0" else "pending_review"
        # Existing explicit trust is evidence of preference; unreviewed records stay neutral.
        if status == "trusted":
            candidates = [a for a in answers if a["role"] != "original"]
            if candidates:
                best = max(candidates, key=lambda a: a["rating"] if a["rating"] is not None else -1)
                if best["rating"] is None:
                    best["rating"] = 100
                preferred = copy.deepcopy(best)
                preferred.update({"answer_id": "ans_best", "role": "candidate", "rating": 100,
                                  "is_preferred": True})
                answers.append(preferred)
        ftype = str(raw.get("feedback_type") or "evaluation")
        aspects = _as_list(raw.get("aspects")) or ([str(raw.get("review_type"))] if raw.get("review_type") else [])
        if raw.get("feedback_category") and str(raw["feedback_category"]) not in aspects:
            aspects.append(str(raw["feedback_category"]))
        if not aspects:
            aspects = ["accuracy"] if ftype == "correction" else ["overall_quality"]
        annotator = {"id": str(raw.get("user_id") or "unknown"), "role": "user"}
        extensions = {k: raw[k] for k in ("username", "topic", "feedback_category", "error-category", "review_type",
                                           "master_rating", "context", "rating", "original_rating", "corrected_rating")
                      if raw.get(k) not in (None, "")}
        feedback_id = str(raw.get("feedback_id") or f"fb_{secrets.token_hex(8)}")
        record = {
            "schema": "rama_feedback_schema", "schema_version": "1.0",
            "record_id": str(raw.get("record_id") or f"rama_ai_{record_number:04d}"),
            "title": str(raw.get("title") or raw.get("title ") or raw.get("question") or "Feedback record")[:200],
            "collection": str(raw.get("collection") or "rama_master_knowledge"),
            "parent_record_id": raw.get("parent_record_id"), "kind": "knowledge_qa_feedback",
            "tags": _as_list(raw.get("tags")), "extensions": {**(raw.get("extensions") or {}), **extensions},
        }
        if raw.get("_valid") is False:
            # Retain misaligned legacy rows for audit, but keep them out of
            # trusted/admin evaluation views after schema migration.
            record["extensions"]["_legacy_row_valid"] = False
        fb = {
            "id": feedback_id, "created_at": str(raw.get("created_at") or timestamp),
            "updated_at": str(raw.get("updated_at") or timestamp),
            "source": {"origin": str(raw.get("origin") or "chat"),
                       "conversation_id": raw.get("conversation_id"), "turn_index": raw.get("turn_index"),
                       "message_id": raw.get("message_id"), "model": raw.get("model"),
                       "context_messages": context_messages},
            "annotator": annotator, "feedback_type": ftype,
            "aspects": aspects, "language": str(raw.get("language") or "en"),
            "prompt": {"original_prompt": str(raw.get("question") or ""),
                       "possible_prompts": _as_list(raw.get("possible_prompts"))},
            "rating_scale": raw.get("rating_scale") if isinstance(raw.get("rating_scale"), dict) else {"min": 0, "max": 100}, "evidence_items": evidence_items,
            "answers": answers, "rationale": str(raw.get("reasoning") or ""),
            "user_comment": str(raw.get("user_comment") or ""), "status": status,
        }
        record["feedback"] = fb
    # Canonical fields also expose a legacy projection for API and retrieval clients.
    return _with_legacy(record)


def _with_legacy(record: dict) -> dict:
    fb = record.get("feedback", {})
    source = fb.get("source", {})
    answers = fb.get("answers", [])
    original = next((a for a in answers if a.get("role") == "original"), {})
    chosen = next((a for a in answers if a.get("role") == "user_chosen"), {})
    alts = [a for a in answers if a.get("role") in {"user_chosen", "alternate"}]
    ext = record.get("extensions", {})
    rating = lambda v: "" if v is None else str(round(int(v) / 20))
    master = {"trusted": "1", "excluded": "0"}.get(fb.get("status"), "")
    legacy = {
        "record_type": "answer.feedback", "feedback_id": fb.get("id", ""),
        "feedback_type": fb.get("feedback_type", "evaluation"),
        "question": fb.get("prompt", {}).get("original_prompt", ""),
        "original_answer": original.get("text", ""), "correct_answer": chosen.get("text", ""),
        "alternate_answers": json.dumps([{"answer": a.get("text", ""), "rating": rating(a.get("rating"))}
                                         for a in alts], ensure_ascii=False),
        "reasoning": fb.get("rationale", ""), "context": ext.get("context", ""),
        "messages": source.get("context_messages", []), "language": fb.get("language", "en"),
        "topic": ext.get("topic", ""), "tags": record.get("tags", []),
        "source_location": next(iter(u for e in fb.get("evidence_items", []) for u in e.get("urls", [])), ""),
        "rating": rating(original.get("rating")), "feedback_category": ext.get("feedback_category", ""),
        "error-category": ext.get("error-category", ""), "user_comment": fb.get("user_comment", ""),
        "master_rating": master, "review_type": ext.get("review_type", ""),
        "aspects": fb.get("aspects", []),
        "original_rating": rating(original.get("rating")), "corrected_rating": rating(chosen.get("rating")),
        "timestamp": fb.get("created_at", ""), "user_id": fb.get("annotator", {}).get("id", ""),
        "username": ext.get("username", ""), "_valid": ext.get("_legacy_row_valid") is not False,
        "tags_list": record.get("tags", []), "record_id": record.get("record_id"),
    }
    return {**record, **legacy}


def _norm_row(raw: dict) -> dict:
    """Coerce a stored record (JSONL object or TSV row) to canonical fields."""
    if raw.get("schema") == "rama_feedback_schema":
        return _with_legacy(raw)
    row = {f: str(raw.get(f) or "") for f in FEEDBACK_FIELDS}
    for jf in ("messages", "tags", "alternate_answers"):
        v = raw.get(jf)
        if isinstance(v, (list, dict)) or (v not in (None, "") and not isinstance(v, str)):
            row[jf] = json.dumps(v, ensure_ascii=False)
    return row


def _read_tsv(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t", quotechar='"')
        header = next(reader, None) or FEEDBACK_FIELDS
        for values in reader:
            if not values or not any(v.strip() for v in values):
                continue
            values += [""] * (len(header) - len(values))
            row = {h: _unescape(v) for h, v in zip(header, values, strict=False)}
            for f in FEEDBACK_FIELDS:
                row.setdefault(f, "")
            row["_valid"] = row.get("record_type") == "answer.feedback"
            raw_tags = row.get("tags", "")
            try:
                row["tags_list"] = json.loads(raw_tags) if raw_tags.startswith("[") else \
                    [t.strip() for t in raw_tags.split(",") if t.strip()]
            except json.JSONDecodeError:
                row["tags_list"] = [raw_tags]
            rows.append(row)
    return rows


def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    text = path.read_text(encoding="utf-8")
    # Recover older JSONL written with literal newlines inside quoted strings.
    objects, buf, quoted, escaped, depth, clean = [], [], False, False, 0, []
    for ch in text:
        if quoted and ch == "\n":
            clean.append("\\n")
            continue
        clean.append(ch)
        if quoted:
            if escaped: escaped = False
            elif ch == "\\": escaped = True
            elif ch == '"': quoted = False
        elif ch == '"': quoted = True
        elif ch == "{": depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                objects.append("".join(clean).strip())
                clean = []
    objects.extend(x for x in "".join(clean).splitlines() if x.strip())
    for n, blob in enumerate(objects, 1):
        try:
            rec = json.loads(blob)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        row = _schema_record(rec, n)
        rows.append(row)
    return rows


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for i, r in enumerate(rows, 1):
            if r.get("schema") == "rama_feedback_schema":
                record = copy.deepcopy(r)
                fb = record.get("feedback", {})
                ext = record.setdefault("extensions", {})
                if "question" in r: fb.setdefault("prompt", {})["original_prompt"] = r["question"]
                if "feedback_type" in r: fb["feedback_type"] = r["feedback_type"]
                if "reasoning" in r: fb["rationale"] = r["reasoning"]
                if "user_comment" in r: fb["user_comment"] = r["user_comment"]
                if "timestamp" in r: fb["updated_at"] = r["timestamp"]
                if isinstance(r.get("tags"), list): record["tags"] = r["tags"]
                if r.get("review_type"): ext["review_type"] = r["review_type"]
                if r.get("aspects"): fb["aspects"] = list(r["aspects"])
                elif r.get("review_type"): fb["aspects"] = [r["review_type"]]
                if r.get("master_rating") is not None:
                    fb["status"] = {"1": "trusted", "0": "excluded", "": "pending_review"}.get(str(r["master_rating"]), "pending_review")
                answers = fb.get("answers", [])
                chosen = next((a for a in answers if a.get("role") == "user_chosen"), None)
                answers[:] = [a for a in answers if a.get("role") != "candidate"]
                for ans in answers:
                    ans["is_preferred"] = False
                if fb.get("status") == "trusted" and chosen:
                    candidate = copy.deepcopy(chosen)
                    candidate.update({"answer_id": "ans_best", "role": "candidate", "rating": 100,
                                      "is_preferred": True})
                    answers.append(candidate)
                for ans in answers:
                    if ans.get("role") == "user_chosen" and r.get("correct_answer"):
                        ans["text"] = r["correct_answer"]
                record = _with_legacy(record)
            else:
                record = _schema_record(r, i)
            for key in ("_valid", "tags_list"):
                record.pop(key, None)
            # Store only the versioned canonical schema. Compatibility fields are projections.
            record = {k: record.get(k) for k in (
                "schema", "schema_version", "record_id", "title", "collection", "parent_record_id",
                "kind", "tags", "extensions", "feedback")}
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class FeedbackStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        # Canonical file is JSONL; a sibling .tsv is the legacy source.
        if self.path.suffix == ".tsv":
            self.path = self.path.with_suffix(".jsonl")
            self._legacy_tsv = self.path.with_suffix(".tsv")
        else:
            self._legacy_tsv = None
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}

    def _ensure(self) -> None:
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # One-time migration: legacy TSV -> JSONL, then keep TSV as .bak.
            legacy = self._legacy_tsv or self.path.with_suffix(".tsv")
            if legacy.exists():
                rows = _read_tsv(legacy)
                _write_jsonl(self.path, rows)
                try:
                    os.replace(legacy, legacy.with_suffix(".tsv.bak"))
                except OSError:
                    pass
            else:
                self.path.write_text("", encoding="utf-8")
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        else:
            # One-time, recoverable migration of the old flat JSONL format.
            try:
                with self.path.open(encoding="utf-8") as fh:
                    first = next((json.loads(line) for line in fh if line.strip()), {})
            except (OSError, json.JSONDecodeError):
                first = {}
            if first and first.get("schema") != "rama_feedback_schema":
                import shutil
                backup = self.path.with_name(self.path.name + ".pre_schema_v1.bak")
                if not backup.exists():
                    shutil.copy2(self.path, backup)
                rows = _read_jsonl(self.path)
                self._link_legacy_conversations(rows)
                _write_jsonl(self.path, rows)
            elif first:
                # Normalize canonical v1 rows in place (notably the historical
                # trailing-space `title ` key) while preserving a recoverable copy.
                rows = _read_jsonl(self.path)
                normalized = []
                changed = False
                for row in rows:
                    clean = _schema_record(row, len(normalized) + 1)
                    clean = {k: clean.get(k) for k in (
                        "schema", "schema_version", "record_id", "title", "collection",
                        "parent_record_id", "kind", "tags", "extensions", "feedback")}
                    changed = changed or clean != row
                    normalized.append(clean)
                if changed:
                    backup = self.path.with_name(self.path.name + ".pre_title_normalization.bak")
                    if not backup.exists():
                        import shutil
                        shutil.copy2(self.path, backup)
                    _write_jsonl(self.path, normalized)

    def _link_legacy_conversations(self, rows: list[dict]) -> None:
        """Link legacy feedback to chat only when both prompt and answer match uniquely."""
        users_root = self.path.parents[1] / "users" / "user_data" / "users"
        if not users_root.is_dir():
            return
        conversation_cache: dict[str, list[tuple[str, list[dict]]]] = {}
        for row in rows:
            fb = row.get("feedback", {})
            source = fb.get("source", {})
            user_id = str(fb.get("annotator", {}).get("id") or "")
            if source.get("conversation_id") or not user_id or user_id == "unknown":
                continue
            prompt = " ".join(str(fb.get("prompt", {}).get("original_prompt") or "").split())
            answer = " ".join(str(next((a.get("text", "") for a in fb.get("answers", [])
                                           if a.get("role") == "original"), "")).split())
            if not prompt or not answer:
                continue
            conv_dir = users_root / user_id / "conversations"
            matches = []
            if user_id not in conversation_cache:
                cached = []
                for conv_path in conv_dir.glob("chat_*.jsonl") if conv_dir.is_dir() else []:
                    try:
                        messages = [json.loads(line) for line in conv_path.read_text(encoding="utf-8").splitlines() if line.strip()]
                    except (OSError, json.JSONDecodeError):
                        continue
                    cached.append((conv_path.stem, messages))
                conversation_cache[user_id] = cached
            for conv_id, messages in conversation_cache[user_id]:
                for i in range(1, len(messages)):
                    user_msg, assistant_msg = messages[i - 1], messages[i]
                    if user_msg.get("role") != "user" or assistant_msg.get("role") != "assistant":
                        continue
                    if " ".join(str(user_msg.get("text", "")).split()) != prompt:
                        continue
                    if " ".join(str(assistant_msg.get("text", "")).split()) != answer:
                        continue
                    matches.append((conv_id, messages, i))
            if len(matches) != 1:
                continue
            conv_id, messages, assistant_index = matches[0]
            assistant_msg = messages[assistant_index]
            source.update({"conversation_id": conv_id,
                           "turn_index": sum(1 for m in messages[:assistant_index + 1] if m.get("role") == "user"),
                           "message_id": assistant_msg.get("id"),
                           "model": (assistant_msg.get("data") or {}).get("model"),
                           "context_messages": [{"role": m.get("role", "user"), "text": m.get("text", "")}
                                                for m in messages[max(0, assistant_index - 9):assistant_index + 1]
                                                if m.get("role") in {"user", "assistant"}]})

    def _rate_limit(self, key: str, per_hour: int = 30) -> None:
        now = time.time()
        hits = [t for t in self._hits.get(key, []) if now - t < 3600]
        if len(hits) >= per_hour:
            raise ValueError("Feedback rate limit reached; try again later.")
        hits.append(now)
        self._hits[key] = hits
        if len(self._hits) > 4096:
            self._hits.clear()

    def _read(self) -> list[dict]:
        self._ensure()
        return _read_jsonl(self.path)

    def append(self, payload: dict, user_id: str | None, username: str = "") -> dict:
        unknown = sorted(set(payload) - USER_FIELDS)
        if unknown:
            raise ValueError("Unsupported feedback fields: " + ", ".join(unknown))
        ftype = str(payload.get("feedback_type") or "evaluation")
        if ftype not in FEEDBACK_TYPES:
            raise ValueError(f"feedback_type must be one of {sorted(FEEDBACK_TYPES)}.")
        for key, limit in _LIMITS.items():
            if len(str(payload.get(key) or "")) > limit:
                raise ValueError(f"{key} is too long.")
        reasoning = payload.get("reasoning", "")
        if reasoning is not None and not isinstance(reasoning, str):
            raise ValueError("reasoning must be text.")

        def _rating(v, name):
            if v in (None, ""):
                return ""
            try:
                iv = int(v)
            except (TypeError, ValueError):
                raise ValueError(f"{name} must be an integer from 0 to 100.") from None
            if not 0 <= iv <= 100:
                raise ValueError(f"{name} must be an integer from 0 to 100.")
            return str(iv)

        rating = _rating(payload.get("rating"), "rating")
        original_rating = _rating(payload.get("original_rating"), "original_rating")
        corrected_rating = _rating(payload.get("corrected_rating"), "corrected_rating")
        raw_alternatives = payload.get("alternate_answers")
        if raw_alternatives in (None, ""):
            alternate_answers = []
        else:
            if isinstance(raw_alternatives, str):
                try:
                    raw_alternatives = json.loads(raw_alternatives)
                except json.JSONDecodeError as exc:
                    raise ValueError("alternate_answers must be a JSON array.") from exc
            if not isinstance(raw_alternatives, list):
                raise ValueError("alternate_answers must be a JSON array.")
            if len(raw_alternatives) > MAX_ALTERNATE_ANSWERS:
                raise ValueError(f"alternate_answers must contain at most {MAX_ALTERNATE_ANSWERS} answers.")
            alternate_answers = []
            for index, alternative in enumerate(raw_alternatives, start=1):
                if not isinstance(alternative, dict) or set(alternative) - {"answer", "rating"}:
                    raise ValueError(f"alternate_answers item {index} must contain answer and rating fields.")
                answer = alternative.get("answer", "")
                if not isinstance(answer, str):
                    raise ValueError(f"alternate_answers item {index} answer must be text.")
                if len(answer) > MAX_ANSWER_CHARS:
                    raise ValueError(f"alternate_answers item {index} answer is too long.")
                answer_rating = _rating(alternative.get("rating"), f"alternate_answers item {index} rating")
                if not answer.strip():
                    raise ValueError(f"alternate_answers item {index} answer is required.")
                alternate_answers.append({"answer": answer, "rating": answer_rating})
        if alternate_answers:
            # Keep the original single-answer fields populated for older readers.
            correct_answer = alternate_answers[0]["answer"]
            if alternate_answers[0]["rating"] != "":
                corrected_rating = alternate_answers[0]["rating"]
        else:
            correct_answer = payload.get("correct_answer", "")
        if not isinstance(correct_answer, str):
            raise ValueError("correct_answer must be text.")
        if len(correct_answer) > MAX_ANSWER_CHARS:
            raise ValueError("correct_answer is too long.")
        rt = str(payload.get("review_type") or "")[:64]
        tags = payload.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        messages = payload.get("messages") or []
        if isinstance(messages, str):
            try:
                messages = json.loads(messages)
            except json.JSONDecodeError:
                messages = []
        row = {
            "record_type": "answer.feedback", "feedback_id": "fb_" + secrets.token_hex(8),
            "feedback_type": ftype, "question": payload.get("question", ""),
            "original_answer": payload.get("original_answer", ""),
            "correct_answer": correct_answer,
            "alternate_answers": json.dumps(alternate_answers, ensure_ascii=False, separators=(",", ":"))
            if alternate_answers else "",
            "reasoning": reasoning or "",
            "context": payload.get("context", ""),
            "messages": messages if isinstance(messages, (list, dict)) else [],
            "language": str(payload.get("language") or "en")[:16], "topic": str(payload.get("topic") or "")[:100],
            "tags": [str(t)[:50] for t in tags][:20],
            "collection": str(payload.get("collection") or "rama_master_knowledge")[:120],
            "parent_record_id": str(payload.get("parent_record_id") or "").strip() or None,
            "extensions": payload.get("extensions") if isinstance(payload.get("extensions"), dict) else {},
            "source_location": str(payload.get("source_location") or "")[:500],
            "rating": rating,
            "feedback_category": str(payload.get("feedback_category") or "")[:100],
            "error-category": str(payload.get("error_category") or "")[:100],
            "user_comment": payload.get("user_comment", ""), "master_rating": "",
            "review_type": rt,
            "original_rating": original_rating,
            "corrected_rating": corrected_rating,
            "timestamp": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "user_id": str(user_id or ""), "username": str(username or ""),
            "conversation_id": payload.get("conversation_id"), "turn_index": payload.get("turn_index"),
            "message_id": payload.get("message_id"), "model": payload.get("model"),
            "context_messages": payload.get("context_messages") or messages,
            "possible_prompts": payload.get("possible_prompts") or [],
            "evidence_items": payload.get("evidence_items") or [],
            "aspects": payload.get("aspects") or [], "title": payload.get("title") or payload.get("title ") or payload.get("question") or "Feedback record",
            "rating_scale": payload.get("rating_scale") or {"min": 0, "max": 100},
        }
        with self._lock:
            self._rate_limit(user_id or "anonymous")
            self._ensure()
            rows = self._read()
            ids = {r.get("feedback_id") for r in rows}
            while row["feedback_id"] in ids:
                row["feedback_id"] = "fb_" + secrets.token_hex(8)
            row = _schema_record(row, len(rows) + 1)
            # Replace the legacy projection with just the v1 schema on disk.
            canonical = {k: row.get(k) for k in (
                "schema", "schema_version", "record_id", "title", "collection", "parent_record_id",
                "kind", "tags", "extensions", "feedback")}
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(canonical, ensure_ascii=False) + "\n")
        return {"saved": True, "feedback_id": row["feedback"]["id"], "record_id": row["record_id"]}

    def read_all(self) -> list[dict]:
        return self._read()

    @staticmethod
    def _eff_rating(r: dict) -> int:
        for k in ("corrected_rating", "original_rating", "rating"):
            v = r.get(k)
            if v not in (None, ""):
                try:
                    return max(0, min(5, int(v)))
                except (TypeError, ValueError):
                    pass
        return 5  # unrated knowledge/feedback counts as top rating

    def trusted(self) -> list[dict]:
        rows = [r for r in self._read() if r["_valid"] and r.get("master_rating", "").strip() == "1"
                and (r.get("correct_answer") or "").strip()]
        return sorted(rows, key=self._eff_rating, reverse=True)

    def _rewrite(self, rows: list[dict]) -> None:
        _write_jsonl(self.path, rows)

    def set_master_rating(self, feedback_id: str, value: str) -> dict:
        if value not in {"1", "0", ""}:
            raise ValueError("master_rating must be '1' (trusted), '0' (excluded), or '' (unverified).")
        with self._lock:
            rows = self._read()
            target = next((r for r in rows if r["_valid"] and r.get("feedback_id") == feedback_id), None)
            if target is None:
                raise KeyError(feedback_id)
            previous = target.get("master_rating", "")
            target["master_rating"] = value
            self._rewrite(rows)
        return {"feedback_id": feedback_id, "previous": previous, "master_rating": value}

    def set_rating(self, feedback_id: str, rating: int) -> dict:
        if not isinstance(rating, int) or isinstance(rating, bool) or not 0 <= rating <= 100:
            raise ValueError("rating must be an integer from 0 to 100.")
        with self._lock:
            rows = self._read()
            target = next((r for r in rows if r["_valid"] and r.get("feedback_id") == feedback_id), None)
            if target is None:
                raise KeyError(feedback_id)
            previous = target.get("rating", "")
            target["rating"] = str(rating)
            for answer in target.get("feedback", {}).get("answers", []):
                if answer.get("role") == "original":
                    answer["rating"] = rating
            self._rewrite(rows)
        return {"feedback_id": feedback_id, "previous": previous, "rating": rating}

    def set_review(self, feedback_id: str, review_type: str, original_rating,
                   corrected_rating, aspects: list[str] | None = None) -> dict:
        review_type = str(review_type or "")[:64]

        def _norm(v, keep):
            if v is None:
                return keep
            if v == "":
                return ""
            iv = int(v)
            if not 0 <= iv <= 100:
                raise ValueError("ratings must be integers from 0 to 100.")
            return str(iv)

        with self._lock:
            rows = self._read()
            target = next((r for r in rows if r["_valid"] and r.get("feedback_id") == feedback_id), None)
            if target is None:
                raise KeyError(feedback_id)
            prev = {"review_type": target.get("review_type", ""),
                    "original_rating": target.get("original_rating", ""),
                    "corrected_rating": target.get("corrected_rating", "")}
            orr = _norm(original_rating, prev["original_rating"])
            crr = _norm(corrected_rating, prev["corrected_rating"])
            target["review_type"], target["original_rating"], target["corrected_rating"] = \
                review_type, orr, crr
            target["aspects"] = [str(value)[:64] for value in aspects if str(value).strip()] if aspects else ([review_type] if review_type else [])
            for answer in target.get("feedback", {}).get("answers", []):
                if answer.get("role") == "original" and original_rating is not None:
                    answer["rating"] = None if orr == "" else int(orr)
                elif answer.get("role") == "user_chosen" and corrected_rating is not None:
                    answer["rating"] = None if crr == "" else int(crr)
            raw_alternatives = target.get("alternate_answers", "")
            if raw_alternatives:
                try:
                    alternatives = json.loads(raw_alternatives)
                except json.JSONDecodeError:
                    alternatives = []
                if isinstance(alternatives, list) and alternatives and isinstance(alternatives[0], dict):
                    alternatives[0]["rating"] = crr or None
                    target["alternate_answers"] = json.dumps(
                        alternatives, ensure_ascii=False, separators=(",", ":"))
            self._rewrite(rows)
        return {"feedback_id": feedback_id, "previous": prev,
                "review_type": review_type, "aspects": target["aspects"],
                "original_rating": orr, "corrected_rating": crr}

    def stats(self) -> dict:
        rows = [r for r in self._read() if r["_valid"]]
        ratings = []
        for r in rows:
            for k in ("corrected_rating", "original_rating", "rating"):
                v = str(r.get(k, "")).strip()
                if v.lstrip("-").isdigit():
                    ratings.append(int(v)); break
        return {
            "total": len(rows),
            "trusted": sum(1 for r in rows if r.get("master_rating") == "1"),
            "excluded": sum(1 for r in rows if r.get("master_rating") == "0"),
            "unverified": sum(1 for r in rows if not r.get("master_rating")),
            "corrections": sum(1 for r in rows if r.get("feedback_type") == "correction"),
            "avg_rating": (sum(ratings) / len(ratings)) if ratings else None,
            "positive": sum(1 for v in ratings if v > 0),
            "negative": sum(1 for v in ratings if v < 0),
        }
