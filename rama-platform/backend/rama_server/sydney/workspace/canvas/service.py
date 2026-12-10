"""Per-project canvas document storage for Sydney Workspace.

The canvas is a single JSON document per project — a list of typed items
(questions, claims, evidence, notes, tasks, deliverables) that researchers
accumulate while working a project. It is stored as a JSON blob in the
``sydney_project_canvas`` table inside the same SQLite database as the
projects service (``sydney_projects.sqlite3``), created additively so
existing databases migrate cleanly.

All access is user-scoped: every read/write first verifies project
ownership through the injected ``ProjectService`` (404-safe).
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Mapping

#: Allowed canvas item types.
ITEM_TYPES = frozenset(
    {"question", "claim", "evidence", "note", "task", "deliverable"})

MAX_ITEMS = 500
MAX_TEXT_CHARS = 20_000
MAX_REFS = 100
MAX_EVIDENCE_IDS = 100
MAX_EVIDENCE_LINKS = 200
MAX_NOTE_CHARS = 2_000
MAX_COMMENTS = 100
MAX_COMMENT_CHARS = 2_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sydney_project_canvas (
    project_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    data TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sydney_project_canvas_user
ON sydney_project_canvas(user_id, updated_at);
"""


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _iso_to_epoch(ts: Any) -> float:
    """Best-effort ISO-8601 -> epoch seconds (returns 0.0 on failure)."""
    if isinstance(ts, (int, float)):
        return float(ts)
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


class CanvasValidationError(ValueError):
    """Raised when a canvas payload fails validation (-> HTTP 400)."""


class CanvasPermissionError(PermissionError):
    """Raised when a canvas action is forbidden (-> HTTP 403)."""


class CanvasService:
    """SQLite-backed canvas store, one row per project."""

    def __init__(self, database_path: str | Path, projects: Any) -> None:
        self.path = Path(database_path)
        self.projects = projects  # ProjectService — ownership checks
        self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(_SCHEMA)
        self._connection.commit()

    # -- internal helpers -----------------------------------------------------

    def _require_project(self, project_id: str, user_id: str) -> Any:
        """404-safe ownership check (raises KeyError); returns the project."""
        return self.projects.get_project(project_id, user_id)

    def _row(self, project_id: str, user_id: str) -> sqlite3.Row | None:
        return self._connection.execute(
            "SELECT * FROM sydney_project_canvas WHERE project_id=? AND user_id=?",
            (project_id, user_id)).fetchone()

    @staticmethod
    def _empty_doc() -> dict:
        return {"items": [], "updated_at": None}

    @staticmethod
    def _clean_str_list(value: Any, cap: int, field: str) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise CanvasValidationError(f"{field} must be a list")
        if len(value) > cap:
            raise CanvasValidationError(f"{field} exceeds {cap} entries")
        out: list[str] = []
        for entry in value:
            s = str(entry).strip()
            if s:
                out.append(s[:500])
        return out

    def _normalize_item(self, raw: Any, now: str,
                        prior: Mapping[str, Any] | None) -> dict:
        if not isinstance(raw, Mapping):
            raise CanvasValidationError("each canvas item must be an object")
        itype = str(raw.get("type") or "").strip().lower()
        if itype not in ITEM_TYPES:
            raise CanvasValidationError(
                f"invalid item type: {itype or '(missing)'}")
        text = raw.get("text")
        if text is not None and not isinstance(text, str):
            raise CanvasValidationError("item text must be a string")
        text = (text or "")[:MAX_TEXT_CHARS]
        status = raw.get("status")
        if status is not None and not isinstance(status, str):
            raise CanvasValidationError("item status must be a string")
        status = (status or "").strip()[:50] or None

        item_id = str(raw.get("id") or "").strip()[:100]
        if not item_id:
            item_id = f"item_{uuid.uuid4().hex[:12]}"
        prior_created = (prior or {}).get("created_at")
        created = (str(raw.get("created_at") or "").strip()
                   or (str(prior_created).strip() if prior_created else "")
                   or now)
        updated = str(raw.get("updated_at") or "").strip() or now

        # preserve evidence links + comments across full-document PUTs when
        # the client re-submits an item it does not own server-side state for
        evidence = raw.get("evidence")
        if evidence is None and prior is not None:
            evidence = prior.get("evidence")
        evidence = self._clean_evidence(evidence)
        comments = raw.get("comments")
        if comments is None and prior is not None:
            comments = prior.get("comments")
        comments = self._clean_comments(comments)

        return {
            "id": item_id,
            "type": itype,
            "text": text,
            "refs": self._clean_str_list(raw.get("refs"), MAX_REFS, "refs"),
            "evidence_ids": self._clean_str_list(
                raw.get("evidence_ids"), MAX_EVIDENCE_IDS, "evidence_ids"),
            "status": status,
            "created_at": created,
            "updated_at": updated,
            "evidence": evidence,
            "comments": comments,
        }

    @staticmethod
    def _clean_evidence(value: Any) -> list[dict]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise CanvasValidationError("item evidence must be a list")
        if len(value) > MAX_EVIDENCE_LINKS:
            raise CanvasValidationError(
                f"item evidence exceeds {MAX_EVIDENCE_LINKS} entries")
        out: list[dict] = []
        for entry in value:
            if not isinstance(entry, Mapping):
                raise CanvasValidationError(
                    "each evidence link must be an object")
            note = entry.get("note")
            out.append({
                "document_id": str(entry.get("document_id") or "")[:100] or None,
                "chunk_id": str(entry.get("chunk_id") or "")[:200] or None,
                "note": str(note)[:MAX_NOTE_CHARS] if note is not None else None,
                "created_at": str(entry.get("created_at") or "")[:64] or None,
            })
        return out

    @staticmethod
    def _clean_comments(value: Any) -> list[dict]:
        """Validate/sanitize the embedded ``comments`` list on an item."""
        if value is None:
            return []
        if not isinstance(value, list):
            raise CanvasValidationError("item comments must be a list")
        if len(value) > MAX_COMMENTS:
            raise CanvasValidationError(
                f"item comments exceed {MAX_COMMENTS} entries")
        out: list[dict] = []
        for entry in value:
            if not isinstance(entry, Mapping):
                raise CanvasValidationError("each comment must be an object")
            text = entry.get("text")
            if text is not None and not isinstance(text, str):
                raise CanvasValidationError("comment text must be a string")
            cid = str(entry.get("id") or "").strip()[:100]
            out.append({
                "id": cid or f"cmt_{uuid.uuid4().hex[:12]}",
                "user_id": str(entry.get("user_id") or "")[:100] or None,
                "author_name": str(entry.get("author_name") or "")[:200] or None,
                "text": (text or "")[:MAX_COMMENT_CHARS],
                "created_at": str(entry.get("created_at") or "")[:64] or None,
            })
        return out

    # -- document load/save helpers --------------------------------------------

    def _load_doc(self, project_id: str, user_id: str) -> dict:
        """Load the raw canvas document; KeyError when no canvas exists."""
        row = self._row(project_id, user_id)
        if row is None:
            raise KeyError("canvas item not found")
        try:
            data = json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            data = None
        return data if isinstance(data, dict) else self._empty_doc()

    def _save_doc(self, project_id: str, user_id: str, doc: dict) -> str:
        now = utc_now()
        doc["updated_at"] = now
        self._connection.execute(
            "UPDATE sydney_project_canvas SET data=?, updated_at=?"
            " WHERE project_id=? AND user_id=?",
            (json.dumps(doc, ensure_ascii=False), now, project_id, user_id))
        self._connection.commit()
        return now

    @staticmethod
    def _find_item(doc: Mapping[str, Any], item_id: str) -> dict | None:
        items = doc.get("items") if isinstance(doc.get("items"), list) else []
        return next((i for i in items
                     if isinstance(i, dict) and i.get("id") == item_id), None)

    @staticmethod
    def _item_view(item: Mapping[str, Any]) -> dict:
        view = dict(item)
        links = item.get("evidence") if isinstance(item.get("evidence"), list) else []
        view["evidence_count"] = len(links)
        return view

    # -- public API -----------------------------------------------------------

    def get_canvas(self, project_id: str, user_id: str) -> dict:
        """Return the stored document plus computed per-item fields."""
        self._require_project(project_id, user_id)
        row = self._row(project_id, user_id)
        doc = self._empty_doc()
        if row is not None:
            try:
                data = json.loads(row["data"])
                if isinstance(data, dict):
                    doc = data
            except (TypeError, json.JSONDecodeError):
                doc = self._empty_doc()
        items = doc.get("items") if isinstance(doc.get("items"), list) else []
        # best-effort staleness: flag items whose referenced project documents
        # were updated after the item, or whose docs are in a failed state
        doc_index = self._project_doc_index(project_id, user_id)
        out_items = []
        for item in items:
            if not isinstance(item, dict):
                continue
            view = dict(item)
            links = item.get("evidence") if isinstance(item.get("evidence"), list) else []
            view["evidence_count"] = len(links)
            view["stale"] = self._is_stale(item, doc_index)
            out_items.append(view)
        return {"project_id": project_id, "items": out_items,
                "updated_at": doc.get("updated_at") or
                (row["updated_at"] if row is not None else None)}

    def _project_doc_index(self, project_id: str, user_id: str) -> dict[str, dict]:
        try:
            docs = self.projects.list_documents(project_id, user_id)
        except Exception:  # noqa: BLE001 - staleness is best-effort
            return {}
        return {d.get("document_id"): d for d in docs if d.get("document_id")}

    @staticmethod
    def _is_stale(item: Mapping[str, Any], doc_index: Mapping[str, dict]) -> bool:
        if not doc_index:
            return False
        item_ts = _iso_to_epoch(item.get("updated_at"))
        refs = list(item.get("refs") or [])
        links = item.get("evidence") if isinstance(item.get("evidence"), list) else []
        for link in links:
            if isinstance(link, Mapping) and link.get("document_id"):
                refs.append(link["document_id"])
        for ref in refs:
            doc = doc_index.get(str(ref))
            if doc is None:
                continue
            if doc.get("status") == "failed":
                return True
            doc_ts = _iso_to_epoch(doc.get("updated_at") or doc.get("created_at"))
            if doc_ts and item_ts and doc_ts > item_ts:
                return True
        return False

    def put_canvas(self, project_id: str, user_id: str,
                   items: list[Any]) -> dict:
        """Replace the whole canvas document (validated, size-capped)."""
        self._require_project(project_id, user_id)
        if not isinstance(items, list):
            raise CanvasValidationError("items must be a list")
        if len(items) > MAX_ITEMS:
            raise CanvasValidationError(f"canvas exceeds {MAX_ITEMS} items")
        now = utc_now()
        # preserve created_at + evidence links for items that already exist
        prior = {i.get("id"): i for i in self.get_canvas(project_id, user_id)["items"]
                 if isinstance(i, Mapping) and i.get("id")}
        normalized = [self._normalize_item(raw, now, prior.get(
            str(raw.get("id") or "").strip()[:100] if isinstance(raw, Mapping) else ""))
            for raw in items]
        doc = {"items": normalized, "updated_at": now}
        self._connection.execute(
            "INSERT INTO sydney_project_canvas (project_id, user_id, data, updated_at)"
            " VALUES (?,?,?,?)"
            " ON CONFLICT(project_id) DO UPDATE SET"
            " user_id=excluded.user_id, data=excluded.data, updated_at=excluded.updated_at",
            (project_id, user_id, json.dumps(doc, ensure_ascii=False), now))
        self._connection.commit()
        return self.get_canvas(project_id, user_id)

    def add_claim_evidence(self, project_id: str, user_id: str,
                           claim_id: str, document_id: str | None,
                           chunk_id: str | None, note: str | None) -> dict:
        """Append an evidence link to a claim item; returns the updated claim."""
        self._require_project(project_id, user_id)
        if document_id:
            doc = self.projects.get_project_document(document_id, user_id)
            if doc.get("project_id") != project_id:
                raise KeyError("document not found in project")
        row = self._row(project_id, user_id)
        if row is None:
            raise KeyError("canvas item not found")
        try:
            doc = json.loads(row["data"])
        except (TypeError, json.JSONDecodeError):
            doc = self._empty_doc()
        items = doc.get("items") if isinstance(doc.get("items"), list) else []
        claim = next((i for i in items
                      if isinstance(i, dict) and i.get("id") == claim_id), None)
        if claim is None:
            raise KeyError("canvas item not found")
        if claim.get("type") != "claim":
            raise CanvasValidationError("target item is not a claim")
        links = claim.get("evidence")
        if not isinstance(links, list):
            links = []
            claim["evidence"] = links
        if len(links) >= MAX_EVIDENCE_LINKS:
            raise CanvasValidationError("claim evidence limit reached")
        link = {"document_id": document_id or None,
                "chunk_id": chunk_id or None,
                "note": (note or "")[:MAX_NOTE_CHARS] or None,
                "created_at": utc_now()}
        links.append(link)
        claim["updated_at"] = utc_now()
        now = utc_now()
        doc["updated_at"] = now
        self._connection.execute(
            "UPDATE sydney_project_canvas SET data=?, updated_at=?"
            " WHERE project_id=? AND user_id=?",
            (json.dumps(doc, ensure_ascii=False), now, project_id, user_id))
        self._connection.commit()
        view = dict(claim)
        view["evidence_count"] = len(links)
        return {"project_id": project_id, "claim_id": claim_id,
                "item": view, "updated_at": now}

    def add_item_comment(self, project_id: str, user_id: str, item_id: str,
                         text: Any, author_name: str | None = None,
                         actor_id: str | None = None) -> dict:
        """Append a comment to any canvas item (stored inside the item payload).

        ``user_id`` scopes the canvas row (the project owner's id for
        org-shared access); ``actor_id`` is the actual commenter recorded on
        the comment for attribution and delete-permission checks.
        """
        self._require_project(project_id, user_id)
        if not isinstance(text, str) or not text.strip():
            raise CanvasValidationError("comment text is required")
        text = text.strip()[:MAX_COMMENT_CHARS]
        doc = self._load_doc(project_id, user_id)
        item = self._find_item(doc, item_id)
        if item is None:
            raise KeyError("canvas item not found")
        comments = item.get("comments")
        if not isinstance(comments, list):
            comments = []
            item["comments"] = comments
        if len(comments) >= MAX_COMMENTS:
            raise CanvasValidationError("comment limit reached")
        comment = {
            "id": f"cmt_{uuid.uuid4().hex[:12]}",
            "user_id": str(actor_id or user_id)[:100] or None,
            "author_name": str(author_name or user_id)[:200],
            "text": text,
            "created_at": utc_now(),
        }
        comments.append(comment)
        item["updated_at"] = utc_now()
        now = self._save_doc(project_id, user_id, doc)
        return {"project_id": project_id, "item_id": item_id,
                "comment": comment, "item": self._item_view(item),
                "updated_at": now}

    def delete_item_comment(self, project_id: str, user_id: str, item_id: str,
                            comment_id: str) -> dict:
        """Delete a comment; allowed for its author or the project owner."""
        project = self._require_project(project_id, user_id)
        doc = self._load_doc(project_id, user_id)
        item = self._find_item(doc, item_id)
        if item is None:
            raise KeyError("canvas item not found")
        comments = item.get("comments")
        if not isinstance(comments, list):
            comments = []
        idx = next((i for i, c in enumerate(comments)
                    if isinstance(c, dict) and c.get("id") == comment_id), None)
        if idx is None:
            raise KeyError("comment not found")
        comment = comments[idx]
        owner_id = getattr(project, "user_id", None) or user_id
        if (str(comment.get("user_id") or "") != user_id
                and owner_id != user_id):
            raise CanvasPermissionError(
                "only the comment author or project owner can delete this comment")
        comments.pop(idx)
        item["updated_at"] = utc_now()
        now = self._save_doc(project_id, user_id, doc)
        return {"project_id": project_id, "item_id": item_id,
                "comment_id": comment_id, "deleted": True,
                "updated_at": now}
