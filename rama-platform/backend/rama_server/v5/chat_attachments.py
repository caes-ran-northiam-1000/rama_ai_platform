"""Owner-scoped storage for original chat attachment files."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024
USER_ATTACHMENT_MAX_BYTES = 250 * 1024 * 1024
_ATTACHMENT_ID = re.compile(r"^att_[a-f0-9]{32}$")
_VIDEO_NOTE_ID = re.compile(r"^vnote_[a-f0-9]{32}$")
_EXTRACTED_TEXT_MAX = 100_000
_VIDEO_NOTES_LOCK = threading.RLock()


class AttachmentNotFound(ValueError):
    """The attachment is absent or does not belong to the requested user."""


class ChatAttachmentStore:
    def __init__(self, accounts: Any):
        self._accounts = accounts

    def _root(self, user_id: str) -> Path:
        user_dir = self._accounts._user_directory(user_id).resolve()
        root = user_dir / "attachments"
        if root.is_symlink():
            raise ValueError("Attachment storage is not a regular directory.")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not root.resolve().is_relative_to(user_dir):
            raise ValueError("Attachment storage escaped the account directory.")
        return root

    def _directory(self, user_id: str, attachment_id: str) -> Path:
        if not _ATTACHMENT_ID.fullmatch(attachment_id):
            raise AttachmentNotFound("Attachment not found.")
        root = self._root(user_id)
        directory = root / attachment_id
        if directory.is_symlink() or not directory.is_dir():
            raise AttachmentNotFound("Attachment not found.")
        if not directory.resolve().is_relative_to(root.resolve()):
            raise AttachmentNotFound("Attachment not found.")
        return directory

    @staticmethod
    def _safe_name(filename: str) -> str:
        name = Path((filename or "attachment").replace("\\", "/")).name
        name = "".join(char for char in name if char.isprintable() and char not in "/\\")
        return name[:255] or "attachment"

    @staticmethod
    def _media_type(filename: str) -> str:
        return mimetypes.guess_type(filename, strict=False)[0] or "application/octet-stream"

    @staticmethod
    def _write_json(path: Path, value: dict[str, Any]) -> None:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)

    def create(self, user_id: str, filename: str, data: bytes) -> dict[str, Any]:
        if not data:
            raise ValueError("The attachment is empty.")
        if len(data) > ATTACHMENT_MAX_BYTES:
            raise ValueError("Attachment exceeds the 25 MB limit.")

        root = self._root(user_id)
        used = sum(
            item.stat().st_size
            for entry in root.iterdir()
            if entry.is_dir() and not entry.is_symlink()
            for item in [entry / "original.bin"]
            if item.is_file() and not item.is_symlink()
        )
        if used + len(data) > USER_ATTACHMENT_MAX_BYTES:
            raise ValueError("Attachment storage for this account is full.")

        attachment_id = f"att_{uuid.uuid4().hex}"
        directory = root / attachment_id
        directory.mkdir(mode=0o700)
        name = self._safe_name(filename)
        record: dict[str, Any] = {
            "attachment_id": attachment_id,
            "name": name,
            "media_type": self._media_type(name),
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "uploaded_at": int(time.time() * 1000),
            "conversation_ids": [],
        }
        try:
            original = directory / "original.bin"
            original.write_bytes(data)
            os.chmod(original, 0o600)
            self._write_json(directory / "meta.json", record)
        except OSError:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return self.public(record)

    def _record(self, user_id: str, attachment_id: str) -> tuple[dict[str, Any], Path]:
        directory = self._directory(user_id, attachment_id)
        try:
            record = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
            original = directory / "original.bin"
            if (not isinstance(record, dict)
                    or record.get("attachment_id") != attachment_id
                    or original.is_symlink()
                    or not original.is_file()):
                raise AttachmentNotFound("Attachment not found.")
        except (OSError, json.JSONDecodeError):
            raise AttachmentNotFound("Attachment not found.") from None
        return record, original

    @staticmethod
    def public(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["attachment_id"],
            "name": record["name"],
            "media_type": record["media_type"],
            "size": int(record["size"]),
            "sha256": record["sha256"],
            "uploaded_at": record["uploaded_at"],
        }

    def get(self, user_id: str, attachment_id: str) -> dict[str, Any]:
        record, _ = self._record(user_id, attachment_id)
        return self.public(record)

    def list(self, user_id: str, limit: int = 500,
             offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        root = self._root(user_id)
        limit = max(1, min(int(limit), 1000))
        offset = max(0, int(offset))
        items = []
        for directory in root.iterdir():
            if (directory.is_symlink() or not directory.is_dir()
                    or not _ATTACHMENT_ID.fullmatch(directory.name)):
                continue
            try:
                record, _ = self._record(user_id, directory.name)
                item = self.public(record)
            except (KeyError, TypeError, ValueError):
                continue
            linked = record.get("conversation_ids")
            item["conversation_ids"] = sorted(
                conversation_id for conversation_id in linked
                if isinstance(conversation_id, str)
            ) if isinstance(linked, list) else []
            items.append(item)
        items.sort(key=lambda item: (-int(item.get("uploaded_at") or 0), item["id"]))
        return items[offset:offset + limit], len(items)

    def read(self, user_id: str, attachment_id: str) -> tuple[dict[str, Any], bytes]:
        record, original = self._record(user_id, attachment_id)
        data = original.read_bytes()
        if len(data) != int(record["size"]) or len(data) > ATTACHMENT_MAX_BYTES:
            raise AttachmentNotFound("Attachment not found.")
        return self.public(record), data

    def content_path(self, user_id: str, attachment_id: str) -> tuple[dict[str, Any], Path]:
        record, path = self._record(user_id, attachment_id)
        return self.public(record), path

    def extract_text(self, user_id: str, attachment_id: str) -> dict[str, Any]:
        record, data = self.read(user_id, attachment_id)
        from .media import extract_document_text

        result = extract_document_text(data, record["name"])
        if result.get("status") == "ok":
            directory = self._directory(user_id, attachment_id)
            text = str(result.get("text") or "")[:_EXTRACTED_TEXT_MAX]
            extracted = directory / "extracted.txt"
            temporary = directory / "extracted.tmp"
            temporary.write_text(text, encoding="utf-8")
            os.chmod(temporary, 0o600)
            os.replace(temporary, extracted)
            result["text"] = text
            result["persisted"] = True
        return result

    def cached_text(self, user_id: str, attachment_id: str) -> str | None:
        directory = self._directory(user_id, attachment_id)
        path = directory / "extracted.txt"
        if path.is_symlink() or not path.is_file():
            return None
        return path.read_text(encoding="utf-8")[:_EXTRACTED_TEXT_MAX]

    def list_video_notes(self, user_id: str, attachment_id: str) -> list[dict[str, Any]]:
        directory = self._directory(user_id, attachment_id)
        path = directory / "video-notes.json"
        if path.is_symlink():
            raise AttachmentNotFound("Attachment not found.")
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        items = raw.get("notes") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            return []
        return [item for item in items if isinstance(item, dict)
                and isinstance(item.get("id"), str)
                and _VIDEO_NOTE_ID.fullmatch(item["id"])
                and isinstance(item.get("timestamp"), (int, float))
                and isinstance(item.get("text"), str)]

    def create_video_note(self, user_id: str, attachment_id: str,
                          timestamp: float, text: str) -> dict[str, Any]:
        with _VIDEO_NOTES_LOCK:
            notes = self.list_video_notes(user_id, attachment_id)
            if len(notes) >= 2000:
                raise ValueError("This attachment already has the maximum number of notes.")
            note = {"id": f"vnote_{uuid.uuid4().hex}",
                    "timestamp": float(timestamp), "text": text}
            notes.append(note)
            self._write_json(self._directory(user_id, attachment_id) / "video-notes.json",
                             {"notes": notes})
            return note

    def delete_video_note(self, user_id: str, attachment_id: str,
                          note_id: str) -> bool:
        if not _VIDEO_NOTE_ID.fullmatch(note_id):
            return False
        with _VIDEO_NOTES_LOCK:
            notes = self.list_video_notes(user_id, attachment_id)
            kept = [note for note in notes if note["id"] != note_id]
            if len(kept) == len(notes):
                return False
            self._write_json(self._directory(user_id, attachment_id) / "video-notes.json",
                             {"notes": kept})
            return True

    def link_to_conversation(self, user_id: str, attachment_id: str,
                             conversation_id: str) -> None:
        record, _ = self._record(user_id, attachment_id)
        linked = record.get("conversation_ids")
        ids = set(linked) if isinstance(linked, list) else set()
        ids.add(conversation_id)
        record["conversation_ids"] = sorted(ids)
        self._write_json(self._directory(user_id, attachment_id) / "meta.json", record)

    def delete(self, user_id: str, attachment_id: str) -> None:
        directory = self._directory(user_id, attachment_id)
        shutil.rmtree(directory)

    def delete_unlinked(self, user_id: str, attachment_id: str) -> None:
        record, _ = self._record(user_id, attachment_id)
        if record.get("conversation_ids"):
            raise ValueError("An attachment used in a conversation cannot be removed.")
        self.delete(user_id, attachment_id)

    def unlink_conversation(self, user_id: str, attachment_ids: list[str],
                            conversation_id: str) -> None:
        for attachment_id in attachment_ids:
            try:
                record, _ = self._record(user_id, attachment_id)
            except AttachmentNotFound:
                continue
            linked = record.get("conversation_ids")
            ids = set(linked) if isinstance(linked, list) else set()
            if conversation_id not in ids:
                continue
            ids.remove(conversation_id)
            if not ids:
                self.delete(user_id, attachment_id)
                continue
            record["conversation_ids"] = sorted(ids)
            self._write_json(
                self._directory(user_id, attachment_id) / "meta.json", record)

