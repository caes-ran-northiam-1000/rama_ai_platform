"""Load common language-dataset formats and normalize them for Rama training.

The adapters deliberately use the Python standard library for text formats.
Parquet support is optional and requires ``pyarrow``.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import random
from pathlib import Path
from typing import Iterable

from .field_schema import load_field_schema

SPLIT_ALIASES = {
    "train": "train", "training": "train", "tr": "train",
    "validation": "validation", "valid": "validation", "val": "validation", "dev": "validation",
    "test": "test", "testing": "test", "eval": "test", "evaluation": "test", "holdout": "test", "heldout": "test",
}
ALIASES = {
    "id": ("record_id", "id", "_id", "uuid", "example_id"),
    "split": ("split", "set", "partition", "subset"),
    "messages": ("messages", "conversation", "conversations", "chat", "dialogue", "dialog", "turns"),
    "instruction": ("instruction", "instructions", "task", "directive", "system_prompt", "task_operation"),
    "input": ("input", "question", "query", "user", "prompt", "premise", "claim"),
    "context": ("context", "passage", "background", "document", "article", "text", "content"),
    "target": ("target", "output", "response", "answer", "answers", "completion", "assistant", "assistant_response", "chosen", "summary", "abstract"),
    "text": ("text", "document", "content", "passage", "body", "sentence", "dialogue", "transcript"),
    "label": ("label", "labels", "class", "category", "sentiment"),
    "system": ("system", "system_prompt"),
}
PRETRAIN_TASKS = {"pretrain", "domain_pretrain", "pretraining", "language_modeling", "text"}
# Headerless v1 files remain a migration-only input. They are normalized into
# the active input/output path and never emitted as a schema.
LEGACY_V1_INPUT_ORDER = (
    "record_id", "task_type", "split", "language", "topic", "subtopic",
    "instruction", "input", "context", "target", "thinkers", "perspective",
    "stance", "reasoning_mode", "answer_structure", "source_id", "source_title",
    "source_location", "source_type", "license", "quotation_type",
    "sentiment_label", "difficulty", "quality_score",
)


def _key(value: object) -> str:
    return "".join(char for char in str(value).casefold() if char.isalnum())


def _value(raw: dict, name: str, mapping: dict[str, str] | None = None,
           field_schema: dict | None = None):
    """Look up a field case-insensitively; mappings may use dotted paths."""
    lookup = {_key(key): key for key in raw}
    field_definitions = (field_schema or {}).get("fields", {})
    spec = next((value for key, value in field_definitions.items() if _key(key) == _key(name)), {})
    candidates = ([mapping[name]] if mapping and name in mapping else []) + list(ALIASES.get(name, (name,)))
    candidates.extend(spec.get("aliases", []))
    for candidate in candidates:
        value = raw
        for part in str(candidate).split("."):
            if not isinstance(value, dict):
                value = None
                break
            actual = lookup.get(_key(part)) if value is raw else next(
                (key for key in value if _key(key) == _key(part)), None
            )
            value = value.get(actual) if actual is not None else None
        if value is not None and _string(value):
            return value
    return None


def _string(value) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    if isinstance(value, str):
        text = value.strip()
        return "" if text.casefold() in {"", "nan", "nat", "null", "none", "n/a", "na", "#n/a", "<na>"} else text
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return "\n".join(_string(part) for part in value if part is not None).strip()
    if isinstance(value, dict):
        # Common QA datasets store answer text inside a small nested object.
        for name in ("text", "content", "value", "answer"):
            if name in value:
                return _string(value[name])
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value).strip()
    return "" if text.casefold() in {"", "nan", "nat", "null", "none", "n/a", "na", "#n/a", "<na>"} else text


def _split_name(value) -> str | None:
    if value is None:
        return None
    return SPLIT_ALIASES.get(str(value).strip().casefold())


def _path_split(path: Path) -> str | None:
    candidates = [path.stem] if path.is_file() else []
    candidates.extend(reversed(path.parts[:-1] if path.is_file() else path.parts))
    for part in candidates:
        normalized = str(part).casefold().replace("-", "_").replace(".", "_")
        for alias, split in SPLIT_ALIASES.items():
            if normalized == alias or normalized.endswith("_" + alias) or normalized.startswith(alias + "_"):
                return split
    return None


_CORE_COLUMN_KEYS = ({_key(alias) for aliases in ALIASES.values() for alias in aliases}
                     | {"recordid", "tasktype", "split", "set", "partition", "subset"})
_RESERVED_COLUMN_KEYS = {"recordid", "id", "uuid", "exampleid", "split", "set", "partition", "subset",
                         "tasktype", "objective", "sourcefile", "sourcerow", "sourcenamespace",
                         "schemaversion", "qualitymetric", "qualitymetricstatus", "qualityscore",
                         "license", "sourceid", "sourcetype", "quotationtype", "sourcetitle",
                         "subtopic", "reasoningapproaches", "domainlenses", "representedstance", "difficulty"}
_REMOVED_FIELD_KEYS = {"qualitymetric", "qualityscore", "license", "sourceid", "sourcetype",
                       "quotationtype", "sourcetitle", "subtopic", "reasoningapproaches",
                       "domainlenses", "representedstance", "difficulty"}


def _lookup_field(raw: dict, path: str):
    value = raw
    for part in str(path).split("."):
        if not isinstance(value, dict):
            return None
        actual = next((key for key in value if _key(key) == _key(part)), None)
        value = value.get(actual) if actual is not None else None
    return value


def _extra_field_lines(raw: dict, field_schema: dict,
                       mapping: dict[str, str] | None = None) -> str:
    """Serialize selected non-core values with optional semantic descriptions."""
    field_schema = field_schema or {}
    include_all_fields = field_schema.get("include_all_fields")
    if include_all_fields is None and not field_schema.get("include_fields") and not field_schema.get("fields"):
        include_all_fields = True
    definitions = field_schema.get("fields", {})
    excluded = {_key(name) for name in field_schema.get("exclude_fields", [])}
    definitions_by_name = {_key(name): spec for name, spec in definitions.items()}
    definitions_by_alias = {
        _key(alias): spec
        for spec in definitions.values()
        for alias in spec.get("aliases", [])
    }
    definition_names_by_alias = {
        _key(alias): name
        for name, spec in definitions.items()
        for alias in spec.get("aliases", [])
    }
    core_column_keys = set(_CORE_COLUMN_KEYS)
    for canonical_name in (*ALIASES, "task_type"):
        core_spec = definitions_by_name.get(_key(canonical_name), {})
        core_column_keys.update(_key(alias) for alias in core_spec.get("aliases", []))
    for source_name in (mapping or {}).values():
        core_column_keys.add(_key(source_name))

    def format_value(name: str, value, spec: dict | None) -> str | None:
        if isinstance(value, dict) or _string(value) == "":
            return None
        key = _key(name)
        if key in core_column_keys or key in _RESERVED_COLUMN_KEYS or key in _REMOVED_FIELD_KEYS or key in excluded or key.startswith("_rama_"):
            return None
        spec = spec or {}
        display_name = "tags" if key in {"thinker", "thinkers"} else name
        label = spec.get("label") or display_name.replace("_", " ").replace(".", " ")
        line = f"- {label} ({name})"
        if spec.get("unit"):
            line += f" [unit: {spec['unit']}]"
        line += f": {_string(value)}"
        details = []
        if spec.get("description"):
            details.append(spec["description"])
        categories = spec.get("categories", {})
        category_meanings = [description for category, description in categories.items()
                             if _key(category) == _key(value)]
        if category_meanings:
            details.append("Category meaning: " + "; ".join(category_meanings))
        if details:
            line += " — " + ". ".join(details)
        return line

    output = []
    seen_paths = set()
    if include_all_fields:
        for name, value in raw.items():
            key = _key(name)
            if key in core_column_keys or key in _RESERVED_COLUMN_KEYS or key in _REMOVED_FIELD_KEYS or key in excluded or key.startswith("_rama_"):
                continue
            if key == "extradata":
                existing_block = _string(value)
                if existing_block:
                    output.append(existing_block)
                    seen_paths.add(key)
                continue
            spec = definitions_by_name.get(key) or definitions_by_alias.get(key)
            line = format_value(str(name), value, spec)
            if line:
                output.append(line)
                seen_paths.add(key)

    selected = list(field_schema.get("include_fields", []))
    selected.extend(name for name in definitions if name not in selected)
    for name in selected:
        normalized_name = _key(name)
        canonical_name = name if normalized_name in definitions_by_name else definition_names_by_alias.get(normalized_name, name)
        spec = definitions_by_name.get(normalized_name) or definitions_by_alias.get(normalized_name) or {}
        candidates = [canonical_name, *spec.get("aliases", [])]
        for candidate in candidates:
            key = _key(candidate)
            if key in seen_paths:
                break
            value = _lookup_field(raw, candidate)
            if key == "extradata":
                existing_block = _string(value)
                if existing_block:
                    output.append(existing_block)
                    seen_paths.add(key)
                    break
            line = format_value(candidate, value, spec)
            if line:
                output.append(line)
                seen_paths.add(key)
                break
    return "\n".join(output)


def _append_field_block(text: str, fields: str) -> str:
    if not fields:
        return text
    suffix = "\nAssistant:"
    if text.endswith(suffix):
        return text[:-len(suffix)] + "\n\nExtra data:\n" + fields + suffix
    return text + "\n\nExtra data:\n" + fields if text else "Extra data:\n" + fields


def _json_items(value, split_hint: str | None = None) -> Iterable[dict]:
    if isinstance(value, list):
        for item in value:
            if isinstance(item, (dict, str)):
                record = dict(item) if isinstance(item, dict) else {"text": item}
                if split_hint:
                    record.setdefault("_rama_split_hint", split_hint)
                yield record
        return
    if isinstance(value, dict):
        # Support common exports shaped as {"data": [...]}, as well as a
        # DatasetDict-shaped object with train/validation/test arrays.
        dataset_keys = [key for key in value if _split_name(key)]
        if dataset_keys and all(isinstance(value[key], list) for key in dataset_keys):
            for key in dataset_keys:
                yield from _json_items(value[key], _split_name(key))
            return
        for key in ("data", "records", "examples", "dataset"):
            if isinstance(value.get(key), list):
                yield from _json_items(value[key], split_hint)
                return
            if isinstance(value.get(key), dict) and any(_split_name(name) for name in value[key]):
                yield from _json_items(value[key], split_hint)
                return
        record = dict(value)
        if split_hint:
            record.setdefault("_rama_split_hint", split_hint)
        yield record


def _read_one(path: Path) -> list[dict]:
    suffix = path.suffix.casefold()
    compressed = suffix == ".gz"
    if compressed:
        suffix = Path(path.stem).suffix.casefold()
        if suffix in {".parquet", ".pq"}:
            raise ValueError("Gzip-compressed Parquet files are not supported; use an uncompressed .parquet file.")
    hint = _path_split(path)
    open_text = gzip.open if compressed else open
    if suffix in {".jsonl", ".ndjson"}:
        records = []
        with open_text(path, "rt", encoding="utf-8-sig") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{path}:{line_number}: invalid JSON: {exc.msg}.") from exc
                if isinstance(item, str):
                    item = {"text": item}
                if not isinstance(item, dict):
                    raise ValueError(f"{path}:{line_number}: each JSONL row must be an object or text string.")
                if hint:
                    item.setdefault("_rama_split_hint", hint)
                records.append(item)
        return records
    if suffix == ".json":
        try:
            with open_text(path, "rt", encoding="utf-8-sig") as handle:
                value = json.load(handle)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}: invalid JSON: {exc.msg}.") from exc
        return list(_json_items(value, hint))
    if suffix in {".csv", ".tsv"}:
        delimiter = "\t" if suffix == ".tsv" else ","
        with open_text(path, "rt", encoding="utf-8-sig", newline="") as probe:
            first_row = next((row for row in csv.reader(probe, delimiter=delimiter)
                              if row and any(field.strip() for field in row)), [])
        if len(first_row) == 2 and [cell.strip().casefold() for cell in first_row] not in (
            ["input", "output"], ["input", "target"], ["question", "answer"],
        ):
            rows = []
            with open_text(path, "rt", encoding="utf-8-sig", newline="") as handle:
                for line_number, cells in enumerate(csv.reader(handle, delimiter=delimiter), 1):
                    if len(cells) != 2 or not any(cell.strip() for cell in cells):
                        continue
                    item = {"input": cells[0], "output": cells[1], "_rama_source_row": line_number}
                    if hint:
                        item["_rama_split_hint"] = hint
                    rows.append(item)
            return rows
        first_names = tuple(cell.strip().casefold() for cell in first_row)
        has_data_header = bool(set(first_names) & {
            "record_id", "task_type", "input", "output", "target", "question", "answer",
        })
        if (len(first_row) == len(LEGACY_V1_INPUT_ORDER)
                and first_names != LEGACY_V1_INPUT_ORDER and not has_data_header):
            rows = []
            with open_text(path, "rt", encoding="utf-8-sig", newline="") as handle:
                for line_number, cells in enumerate(csv.reader(handle, delimiter=delimiter), 1):
                    if len(cells) != len(LEGACY_V1_INPUT_ORDER) or not any(cell.strip() for cell in cells):
                        continue
                    item = dict(zip(LEGACY_V1_INPUT_ORDER, cells))
                    item["_rama_source_row"] = line_number
                    if hint:
                        item["_rama_split_hint"] = hint
                    rows.append(item)
            return rows
        with open_text(path, "rt", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=delimiter)
            if not reader.fieldnames:
                raise ValueError(f"{path}: expected a header row for {suffix[1:].upper()} input.")
            rows = []
            for line_number, item in enumerate(reader, 2):
                if not any(str(value or "").strip() for value in item.values()):
                    continue
                item["_rama_source_row"] = line_number
                if hint:
                    item.setdefault("_rama_split_hint", hint)
                rows.append(item)
            return rows
    if suffix in {".parquet", ".pq"}:
        try:
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise RuntimeError("Reading Parquet requires pyarrow; install it with `python -m pip install pyarrow`.") from exc
        records = []
        parquet = pq.ParquetFile(path)
        row_number = 0
        for batch in parquet.iter_batches(batch_size=4096):
            for item in batch.to_pylist():
                row_number += 1
                item["_rama_source_row"] = row_number
                if hint:
                    item.setdefault("_rama_split_hint", hint)
                records.append(item)
        return records
    if suffix in {".txt", ".md", ".rst"}:
        with open_text(path, "rt", encoding="utf-8-sig") as handle:
            text = handle.read().strip()
        return [{"text": text, "_rama_source_row": 1,
                 **({"_rama_split_hint": hint} if hint else {})}] if text else []
    raise ValueError(f"Unsupported dataset format {suffix or '(no extension)'!r} for {path}.")


def read_dataset(source: str | Path | Iterable[str | Path],
                 train_only_sources: Iterable[str | Path] = ()) -> tuple[list[dict], list[str]]:
    """Read one or more dataset files and/or directories."""
    supported = {".jsonl", ".ndjson", ".json", ".csv", ".tsv", ".parquet", ".pq", ".txt", ".md", ".rst"}
    sources = [source] if isinstance(source, (str, Path)) else list(source)
    if not sources:
        raise ValueError("Provide at least one dataset file or directory.")
    file_sources = []
    for entry in sources:
        path = Path(entry).resolve()
        if path.is_dir():
            candidates = sorted(file for file in path.rglob("*") if file.is_file() and
                                (file.suffix.casefold() in supported or
                                 (file.suffix.casefold() == ".gz" and
                                  Path(file.stem).suffix.casefold() in supported - {".parquet", ".pq"})))
            if not candidates:
                raise ValueError(f"No supported dataset files found under {path}.")
            file_sources.extend((file.resolve(), path) for file in candidates)
        elif path.is_file():
            file_sources.append((path, path))
        else:
            raise FileNotFoundError(f"Dataset not found: {path}")
    files = [path for path, _ in file_sources]
    resolved = [str(path.resolve()) for path in files]
    if len(set(resolved)) != len(resolved):
        raise ValueError("A dataset file was supplied more than once.")
    records = []
    train_only_groups = {str(Path(path).resolve()) for path in train_only_sources}
    multiple_files = len(files) > 1
    for file_number, (path, source_group) in enumerate(file_sources, 1):
        path_hint = _path_split(path)
        if path_hint is None and str(source_group.resolve()) in train_only_groups:
            path_hint = "train"
        for index, raw in enumerate(_read_one(path), 1):
            combinator = raw.get("_combinator")
            provenance = combinator if isinstance(combinator, dict) else {}
            raw["_rama_source_file"] = str(provenance.get("source_file") or path.resolve())
            raw["_rama_source_group"] = str(provenance.get("source_group") or source_group.resolve())
            raw["_rama_source_row"] = provenance.get("source_row", index)
            if path_hint:
                raw["_rama_split_hint"] = path_hint
            else:
                raw.pop("_rama_split_hint", None)
            if multiple_files:
                raw["_rama_source_namespace"] = f"SRC{file_number:04d}"
            else:
                raw.pop("_rama_source_namespace", None)
            records.append(raw)
    return records, resolved


def _messages(value) -> list[tuple[str, str]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    if isinstance(value, dict):
        for key in ("messages", "conversation", "conversations", "turns", "data"):
            if isinstance(value.get(key), list):
                value = value[key]
                break
    if not isinstance(value, list):
        return []
    result = []
    for message in value:
        if isinstance(message, str):
            continue
        if not isinstance(message, dict):
            continue
        role = _string(message.get("role") or message.get("from") or message.get("speaker") or message.get("author")).casefold()
        content = message.get("content", message.get("value", message.get("text", message.get("message"))))
        if isinstance(content, list):
            content = " ".join(_string(part.get("text") if isinstance(part, dict) else part) for part in content)
        content = _string(content)
        role = {"human": "user", "prompter": "user", "customer": "user", "gpt": "assistant",
                "bot": "assistant", "ai": "assistant", "model": "assistant", "system": "system"}.get(role, role)
        if role in {"user", "assistant", "system"} and content:
            result.append((role, content))
    return result


def _prompt_from_messages(messages: list[tuple[str, str]]) -> list[tuple[str, str, int]]:
    results = []
    history = []
    for index, (role, content) in enumerate(messages):
        if role == "assistant":
            if any(previous_role == "user" for previous_role, _ in history):
                prompt = "\n".join(f"{name.title()}: {text}" for name, text in history) + "\nAssistant:"
                results.append((prompt, content, index))
            history.append((role, content))
        else:
            history.append((role, content))
    return results


def normalize_record(raw: dict, index: int, mapping: dict[str, str] | None = None,
                    field_schema: dict | None = None) -> list[dict]:
    """Convert one source row to zero or more Rama records."""
    source_file = str(raw.get("_rama_source_file", ""))
    source_group = str(raw.get("_rama_source_group", source_file))
    source_row = raw.get("_rama_source_row", index)
    # Document and conversation IDs keep related rows together when assigning
    # splits; provenance labels alone do not establish a shared document.
    group_fields = {"documentid", "articleid", "conversationid", "messagetreeid", "threadid"}
    group_value = next((value for name, value in raw.items()
                        if _key(name) in group_fields and value not in (None, "")), None)
    namespace = _string(raw.get("_rama_source_namespace"))
    group_key = f"{source_file}:source:{group_value}" if group_value is not None else f"{source_file}:{source_row}"
    if namespace:
        group_key = f"{namespace}:{group_key}"
    source_record_id = _string(_value(raw, "id", mapping, field_schema))
    record_id = source_record_id or f"record-{index:08d}"
    if namespace and source_record_id:
        record_id = f"{namespace}-{record_id}"
    split_value = _value(raw, "split", mapping, field_schema)
    split = _split_name(split_value) or _split_name(raw.get("_rama_split_hint"))
    if split is None and _string(_value(raw, "input", mapping, field_schema)) and _string(_value(raw, "target", mapping, field_schema)):
        split = "train"
    if _string(split_value) and not _split_name(split_value):
        raise ValueError(f"Record {record_id!r} has unsupported split label {split_value!r}; use train, validation, or test.")
    if _string(_value(raw, "quality_metric_status", mapping, field_schema)).casefold() == "nope":
        return []
    extra_fields = _extra_field_lines(raw, field_schema or {}, mapping)

    message_rows = _messages(_value(raw, "messages", mapping, field_schema))
    if message_rows:
        output = []
        for turn, (prompt, target, message_index) in enumerate(_prompt_from_messages(message_rows), 1):
            prompt = _append_field_block(prompt, extra_fields)
            output.append({"record_id": f"{record_id}-turn-{turn:04d}", "task_type": "instruction",
                           "split": split, "objective": "instruction", "text": "", "prompt": prompt,
                           "target": target, "group_key": group_key,
                           "metadata": _metadata(raw, source_file, source_row, message_index)})
        return output

    instruction = _string(_value(raw, "instruction", mapping, field_schema))
    input_text = _string(_value(raw, "input", mapping, field_schema))
    context = _string(_value(raw, "context", mapping, field_schema))
    target = _string(_value(raw, "target", mapping, field_schema))
    raw_text = _string(_value(raw, "text", mapping, field_schema))
    label = _value(raw, "label", mapping, field_schema)
    system = _string(_value(raw, "system", mapping, field_schema))
    task_type = _string(_value(raw, "task_type", mapping, field_schema)).casefold().replace("-", "_").replace(" ", "_")

    if task_type in PRETRAIN_TASKS:
        text_parts = []
        for part in (input_text, context, target, raw_text):
            if part and part not in text_parts:
                text_parts.append(part)
        text = _append_field_block("\n\n".join(text_parts), extra_fields)
        if text:
            return [{"record_id": record_id, "task_type": task_type, "split": split,
                     "objective": "domain" if task_type in {"domain_pretrain", "domain"} else "pretraining",
                     "text": text, "prompt": "", "target": "", "group_key": group_key,
                     "metadata": _metadata(raw, source_file, source_row)}]

    if target:
        is_summary_target = any(_key(field) in {"summary", "abstract"} and _string(value) == target
                                for field, value in raw.items())
        if not instruction:
            instruction = {
                "classification": "Classify the input and return its label.",
                "classify": "Classify the input and return its label.",
                "summarization": "Summarize the following text.",
                "translation": "Translate the input into the requested target language.",
            }.get(task_type, "Summarize the following text." if is_summary_target else "")
        prompt = input_text
        if instruction and (not prompt or prompt != instruction):
            prompt = f"Instruction: {instruction}" + (f"\nInput: {prompt}" if prompt else "")
        elif instruction:
            prompt = f"Instruction: {instruction}"
        if context and context not in prompt:
            prompt = (prompt + "\n" if prompt else "") + "Context: " + context
        if system:
            prompt = f"System: {system}\n" + prompt
        if not prompt:
            prompt = "Respond to the following prompt."
        prompt = _append_field_block(prompt, extra_fields)
        objective = "domain" if task_type in {"domain_pretrain", "domain", "continued_pretraining"} else "instruction"
        return [{"record_id": record_id, "task_type": task_type or "instruction", "split": split,
                 "objective": objective, "text": "", "prompt": prompt, "target": target,
                 "group_key": group_key, "metadata": _metadata(raw, source_file, source_row)}]

    label_text = _string(label)
    if label_text and (input_text or context or raw_text):
        text_value = input_text or context or raw_text
        prompt = f"Classify the following text and return its label.\nText: {text_value}\nLabel:"
        prompt = _append_field_block(prompt, extra_fields)
        return [{"record_id": record_id, "task_type": "classification", "split": split,
                 "objective": "instruction", "text": "", "prompt": prompt, "target": label_text,
                 "group_key": group_key, "metadata": _metadata(raw, source_file, source_row)}]

    text = _append_field_block(raw_text or context or input_text, extra_fields)
    if text:
        objective = "domain" if task_type in {"domain_pretrain", "domain"} else "pretraining"
        return [{"record_id": record_id, "task_type": task_type or "pretrain", "split": split,
                 "objective": objective, "text": text, "prompt": "", "target": "",
                 "group_key": group_key, "metadata": _metadata(raw, source_file, source_row)}]
    return []


def _metadata(raw: dict, source_file: str, source_row, turn_index=None) -> dict:
    excluded = {"_rama_source_file", "_rama_source_group", "_rama_source_row", "_rama_source_namespace", "_rama_split_hint"}
    # Keep source-specific metadata while avoiding another copy of long text.
    text_fields = {_key(alias) for aliases in ALIASES.values() for alias in aliases}
    extras = {("tags" if _key(key) in {"thinker", "thinkers"} else key): value for key, value in raw.items()
              if key not in excluded and _key(key) not in text_fields and _key(key) not in _REMOVED_FIELD_KEYS
              and not isinstance(value, (dict, list))}
    metadata = {**extras, "source_file": source_file,
                "source_group": str(raw.get("_rama_source_group", source_file)), "source_row": source_row}
    if turn_index is not None:
        metadata["message_index"] = turn_index
    return metadata


def _assign_splits(records: list[dict], seed: int, validation_fraction: float,
                   test_fraction: float, has_explicit_splits: bool) -> None:
    if not 0 <= validation_fraction < 1 or not 0 <= test_fraction < 1 or validation_fraction + test_fraction >= 1:
        raise ValueError("Validation and test fractions must be non-negative and sum to less than 1.")
    groups: dict[str, list[dict]] = {}
    for item in records:
        groups.setdefault(item["group_key"], []).append(item)

    fixed_splits = {}
    for key, group in groups.items():
        labels = {item["split"] for item in group if item.get("split")}
        if len(labels) > 1:
            raise ValueError(f"Records from the same source group have conflicting splits: {key} -> {sorted(labels)}.")
        if labels:
            fixed_splits[key] = next(iter(labels))
            for item in group:
                item["split"] = fixed_splits[key]

    keys = [key for key in groups if key not in fixed_splits]
    if not keys:
        return

    random.Random(seed).shuffle(keys)
    if not has_explicit_splits:
        n = len(keys)
        if n < 3 or validation_fraction + test_fraction == 0:
            validation_count = test_count = 0
        else:
            validation_count = max(1, round(n * validation_fraction)) if validation_fraction else 0
            test_count = max(1, round(n * test_fraction)) if test_fraction else 0
            while validation_count + test_count >= n:
                if test_count >= validation_count and test_count:
                    test_count -= 1
                elif validation_count:
                    validation_count -= 1
                else:
                    break
    elif len(groups) < 3 or validation_fraction + test_fraction == 0:
        validation_count = test_count = 0
    else:
        # Preserve caller-supplied splits while using the configured fractions
        # for otherwise-unlabeled source groups in a mixed corpus.
        n = len(groups)
        target_validation = max(1, round(n * validation_fraction)) if validation_fraction else 0
        target_test = max(1, round(n * test_fraction)) if test_fraction else 0
        assigned_validation = sum(split == "validation" for split in fixed_splits.values())
        assigned_test = sum(split == "test" for split in fixed_splits.values())
        validation_count = max(0, target_validation - assigned_validation)
        test_count = max(0, target_test - assigned_test)
        available = len(keys) - (1 if not any(split == "train" for split in fixed_splits.values()) else 0)
        validation_count = min(validation_count, available)
        test_count = min(test_count, max(0, available - validation_count))

    validation_groups = set(keys[:validation_count])
    test_groups = set(keys[validation_count:validation_count + test_count])
    for item in records:
        key = item["group_key"]
        if key in fixed_splits:
            item["split"] = fixed_splits[key]
        else:
            item["split"] = "validation" if key in validation_groups else "test" if key in test_groups else "train"


def load_normalized_dataset(source: str | Path | Iterable[str | Path], mapping: dict[str, str] | None = None,
                            seed: int = 17, validation_fraction: float = 0.05,
                            test_fraction: float = 0.05,
                            field_schema: dict | str | Path | None = None,
                            train_only_sources: Iterable[str | Path] = ()) -> tuple[list[dict], dict]:
    if mapping is not None and (not isinstance(mapping, dict) or
                                any(not isinstance(key, str) or not isinstance(value, str)
                                    for key, value in mapping.items())):
        raise ValueError("Field mapping must be a JSON object with string field names and string source columns.")
    if mapping:
        unknown = sorted(set(mapping) - (set(ALIASES) | {"task_type"}))
        if unknown:
            raise ValueError(f"Unknown Rama mapping fields: {', '.join(unknown)}.")
    normalized_field_schema = load_field_schema(field_schema)
    raw_records, files = read_dataset(source, train_only_sources=train_only_sources)
    normalized = []
    explicit_splits = False
    skipped = 0
    seen = set()
    for index, raw in enumerate(raw_records, 1):
        outputs = normalize_record(raw, index, mapping, normalized_field_schema)
        if not outputs:
            skipped += 1
            continue
        for item in outputs:
            if item.get("split"):
                explicit_splits = True
            rid = item["record_id"]
            if rid in seen:
                raise ValueError(f"Duplicate normalized record_id {rid!r}; source IDs must be unique.")
            seen.add(rid)
            normalized.append(item)
    if not normalized:
        raise ValueError("Dataset contains no usable text, instruction/answer, label, or conversation examples.")
    _assign_splits(normalized, seed, validation_fraction, test_fraction, explicit_splits)
    return normalized, {"source_files": files, "source_rows": len(raw_records), "normalized_records": len(normalized),
                       "source_groups": sorted({str(raw.get("_rama_source_group", raw.get("_rama_source_file", "unknown source")))
                                                 for raw in raw_records}),
                       "skipped_rows": skipped, "explicit_split_labels": explicit_splits,
                       "field_mapping": mapping or {},
                       "field_schema": normalized_field_schema,
                       "split_counts": {split: sum(item["split"] == split for item in normalized)
                                        for split in ("train", "validation", "test")}}


def source_digest(files: list[str]) -> str:
    hasher = hashlib.sha256()
    for name in files:
        path = Path(name)
        file_hasher = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                file_hasher.update(chunk)
        if len(files) == 1:
            return file_hasher.hexdigest()
        hasher.update(path.name.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(file_hasher.digest())
    return hasher.hexdigest()
