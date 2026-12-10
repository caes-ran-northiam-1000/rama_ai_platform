"""Project service for Sydney Workspace.

A project groups chats, documents, summaries, notes, and exports for one user.
The default implementation uses SQLite and per-user filesystem storage.

The implementation agent must adapt the database schema and storage paths to
Rama's existing account/user-data conventions.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Mapping

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sydney_projects (
    project_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0,
    visibility TEXT NOT NULL DEFAULT 'private',
    org_id TEXT,
    updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sydney_project_chats (
    project_id TEXT NOT NULL,
    chat_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (project_id, chat_id)
);
CREATE TABLE IF NOT EXISTS sydney_project_documents (
    document_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    page_count INTEGER,
    language TEXT,
    created_at TEXT NOT NULL,
    metadata TEXT DEFAULT '{}',
    created_by TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sydney_project_collections (
    project_id TEXT NOT NULL,
    collection_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (project_id, collection_id)
);
CREATE TABLE IF NOT EXISTS sydney_project_tasks (
    task_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'todo',
    owner TEXT NOT NULL DEFAULT '',
    due_date TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sydney_project_decisions (
    decision_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sydney_project_risks (
    risk_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    likelihood TEXT NOT NULL DEFAULT 'medium',
    severity TEXT NOT NULL DEFAULT 'medium',
    mitigation TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sydney_project_milestones (
    milestone_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    target_date TEXT,
    done INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sydney_projects_user
ON sydney_projects(user_id, archived, updated_at);
CREATE INDEX IF NOT EXISTS idx_sydney_projects_org
ON sydney_projects(org_id, visibility) WHERE visibility = 'org';
CREATE INDEX IF NOT EXISTS idx_sydney_project_documents
ON sydney_project_documents(project_id, status);
CREATE TABLE IF NOT EXISTS sydney_summaries (
    summary_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    style TEXT,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sydney_summaries_user
ON sydney_summaries(user_id, created_at);
CREATE TABLE IF NOT EXISTS sydney_export_artifacts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    format TEXT NOT NULL,
    path TEXT NOT NULL,
    bytes INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ready',
    last_accessed_at TEXT,
    audit TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_sydney_export_artifacts_user
ON sydney_export_artifacts(user_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_sydney_export_artifacts_name
ON sydney_export_artifacts(user_id, name, created_at);
"""


@dataclass(frozen=True)
class Project:
    project_id: str
    user_id: str
    title: str
    description: str
    created_at: str
    updated_at: str
    archived: bool
    instructions: str = ""
    visibility: str = "private"
    org_id: str | None = None
    objective: str = ""
    status: str = "planning"
    next_milestone: str = ""
    key_questions: list[str] | None = None
    updated_by: str = ""

    def as_dict(self) -> dict:
        return {
            "project_id": self.project_id,
            "user_id": self.user_id,
            "title": self.title,
            "description": self.description,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "archived": self.archived,
            "instructions": self.instructions,
            "visibility": self.visibility,
            "org_id": self.org_id,
            "objective": self.objective,
            "status": self.status,
            "next_milestone": self.next_milestone,
            "key_questions": list(self.key_questions or []),
        }


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class ProjectService:
    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
        self._connection.execute("PRAGMA busy_timeout=10000")
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(_SCHEMA)
        self._connection.commit()
        self._migrate()
        # Lazy read connection to the sibling orgs registry
        # (``sydney_orgs.sqlite3`` in the same data root). ``False`` = unavailable.
        self._orgs_db: sqlite3.Connection | bool | None = None

    def _migrate(self) -> None:
        cols = {r[1] for r in self._connection.execute("PRAGMA table_info(sydney_projects)")}
        if "notes" not in cols:
            self._connection.execute("ALTER TABLE sydney_projects ADD COLUMN notes TEXT DEFAULT ''")
        if "instructions" not in cols:
            self._connection.execute("ALTER TABLE sydney_projects ADD COLUMN instructions TEXT DEFAULT ''")
        if "conflict_pin" not in cols:
            self._connection.execute("ALTER TABLE sydney_projects ADD COLUMN conflict_pin TEXT")
        if "visibility" not in cols:
            self._connection.execute(
                "ALTER TABLE sydney_projects ADD COLUMN visibility TEXT NOT NULL DEFAULT 'private'")
        if "org_id" not in cols:
            self._connection.execute("ALTER TABLE sydney_projects ADD COLUMN org_id TEXT")
        if "objective" not in cols:
            self._connection.execute("ALTER TABLE sydney_projects ADD COLUMN objective TEXT DEFAULT ''")
        if "status" not in cols:
            self._connection.execute("ALTER TABLE sydney_projects ADD COLUMN status TEXT NOT NULL DEFAULT 'planning'")
        if "next_milestone" not in cols:
            self._connection.execute("ALTER TABLE sydney_projects ADD COLUMN next_milestone TEXT DEFAULT ''")
        if "key_questions" not in cols:
            self._connection.execute("ALTER TABLE sydney_projects ADD COLUMN key_questions TEXT DEFAULT '[]'")
        actor_columns = {
            "sydney_projects": ("updated_by",),
            "sydney_project_documents": ("created_by", "updated_by"),
            "sydney_project_tasks": ("created_by", "updated_by"),
            "sydney_project_decisions": ("created_by", "updated_by"),
            "sydney_project_risks": ("created_by", "updated_by"),
            "sydney_project_milestones": ("created_by", "updated_by"),
            "sydney_summaries": ("created_by",),
        }
        for table, names in actor_columns.items():
            columns = {
                row[1] for row in self._connection.execute(
                    f"PRAGMA table_info({table})")
            }
            for name in names:
                if name not in columns:
                    self._connection.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        doc_cols = {r[1] for r in self._connection.execute("PRAGMA table_info(sydney_project_documents)")}
        if "version" not in doc_cols:
            self._connection.execute("ALTER TABLE sydney_project_documents ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        if "knowledge_document_id" not in doc_cols:
            self._connection.execute("ALTER TABLE sydney_project_documents ADD COLUMN knowledge_document_id TEXT")
        if "updated_at" not in doc_cols:
            self._connection.execute("ALTER TABLE sydney_project_documents ADD COLUMN updated_at TEXT")
        self._connection.commit()

    # -- org sharing (sydney_orgs_v1) ------------------------------------------
    #
    # ``sydney_projects`` stays user-owned (``user_id`` = owner). A project may
    # additionally carry ``visibility='org'`` + ``org_id``; org members then get
    # READ access and org owners/admins get WRITE access. Membership is resolved
    # against the sibling ``sydney_orgs.sqlite3`` registry (same data root) —
    # the service stays flag-agnostic; routers gate the feature flag.

    def _orgs_connection(self) -> sqlite3.Connection | None:
        """Lazy connection to the orgs registry DB; None when unavailable."""
        if self._orgs_db is False:
            # the orgs DB may appear later (first org API call) — re-check
            if not (self.path.parent / "sydney_orgs.sqlite3").is_file():
                return None
            self._orgs_db = None
        if self._orgs_db is None:
            path = self.path.parent / "sydney_orgs.sqlite3"
            if not path.is_file():
                self._orgs_db = False
                return None
            try:
                conn = sqlite3.connect(str(path), check_same_thread=False)
                conn.execute("PRAGMA busy_timeout=10000")
                conn.row_factory = sqlite3.Row
            except sqlite3.Error:
                self._orgs_db = False
                return None
            self._orgs_db = conn
        return self._orgs_db  # type: ignore[return-value]

    def _org_role(self, org_id: str | None, user_id: str) -> str | None:
        """Caller's role in ``org_id`` (owner/admin/member), None if not a member."""
        if not org_id:
            return None
        conn = self._orgs_connection()
        if conn is None:
            return None
        try:
            row = conn.execute(
                "SELECT role FROM sydney_org_members WHERE org_id=? AND user_id=?",
                (org_id, user_id)).fetchone()
        except sqlite3.Error:
            return None
        return str(row["role"]) if row else None

    def _member_org_ids(self, user_id: str) -> list[str]:
        conn = self._orgs_connection()
        if conn is None:
            return []
        try:
            rows = conn.execute(
                "SELECT org_id FROM sydney_org_members WHERE user_id=?",
                (user_id,)).fetchall()
        except sqlite3.Error:
            return []
        return [str(r["org_id"]) for r in rows]

    def project_access(self, project_id: str, user_id: str) -> dict | None:
        """Org-share access for a NON-owner caller.

        Returns ``{"owner_id", "org_id", "role"}`` when ``user_id`` is a member
        of the project's org and the project is org-visible; ``None`` otherwise
        (missing project, private, non-member — all 404-safe).
        """
        row = self._connection.execute(
            "SELECT user_id, visibility, org_id FROM sydney_projects "
            "WHERE project_id=?", (project_id,)).fetchone()
        if row is None or row["user_id"] == user_id:
            return None
        keys = row.keys()
        visibility = row["visibility"] if "visibility" in keys else "private"
        org_id = row["org_id"] if "org_id" in keys else None
        if visibility != "org" or not org_id:
            return None
        role = self._org_role(org_id, user_id)
        if role is None:
            return None
        return {"project_id": project_id, "owner_id": row["user_id"],
                "org_id": org_id, "role": role}

    @staticmethod
    def _to_project(row: sqlite3.Row) -> Project:
        keys = row.keys()
        try:
            key_questions = json.loads(row["key_questions"]) if "key_questions" in keys else []
        except (json.JSONDecodeError, TypeError):
            key_questions = []
        if not isinstance(key_questions, list):
            key_questions = []
        return Project(
            project_id=row["project_id"],
            user_id=row["user_id"],
            title=row["title"],
            description=row["description"] or "",
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            archived=bool(row["archived"]),
            instructions=row["instructions"] if "instructions" in keys else "",
            visibility=(row["visibility"] if "visibility" in keys else "private") or "private",
            org_id=row["org_id"] if "org_id" in keys else None,
            objective=row["objective"] if "objective" in keys else "",
            status=(row["status"] if "status" in keys else "planning") or "planning",
            next_milestone=row["next_milestone"] if "next_milestone" in keys else "",
            key_questions=[str(q) for q in key_questions if isinstance(q, str)],
            updated_by=(row["updated_by"] if "updated_by" in keys else "") or "",
        )

    # -- collection references (B1) -------------------------------------------

    def list_collection_refs(self, project_id: str, user_id: str) -> list[str]:
        """All knowledge-collection ids referenced by the project (stored set)."""
        self.get_project(project_id, user_id)
        rows = self._connection.execute(
            "SELECT collection_id FROM sydney_project_collections "
            "WHERE project_id = ? AND user_id = ? ORDER BY added_at",
            (project_id, user_id)).fetchall()
        return [r["collection_id"] for r in rows]

    def set_collection_refs(self, project_id: str, user_id: str,
                            collection_ids: list[str]) -> list[str]:
        """Replace the project's referenced collection set (caller validates ACLs)."""
        self.get_project(project_id, user_id)
        now = utc_now()
        with self._connection:
            self._connection.execute(
                "DELETE FROM sydney_project_collections WHERE project_id = ?",
                (project_id,))
            for cid in dict.fromkeys(collection_ids):
                self._connection.execute(
                    "INSERT OR IGNORE INTO sydney_project_collections "
                    "(project_id, collection_id, user_id, added_at) VALUES (?,?,?,?)",
                    (project_id, cid, user_id, now))
        return self.list_collection_refs(project_id, user_id)

    # -- chat -> project lookup (B2) ------------------------------------------

    def get_chat_project(self, chat_id: str, user_id: str) -> dict | None:
        """Return {project_id, title} for a chat linked to one of the user's projects."""
        row = self._connection.execute(
            "SELECT pc.project_id AS project_id, p.title AS title "
            "FROM sydney_project_chats pc "
            "JOIN sydney_projects p ON p.project_id = pc.project_id "
            "WHERE pc.chat_id = ? AND pc.user_id = ? AND p.user_id = ?",
            (chat_id, user_id, user_id)).fetchone()
        return {"project_id": row["project_id"], "title": row["title"]} if row else None

    # -- project instructions (B8) ---------------------------------------------

    def get_instructions(self, project_id: str, user_id: str) -> str:
        row = self._connection.execute(
            "SELECT instructions FROM sydney_projects WHERE project_id=? AND user_id=?",
            (project_id, user_id)).fetchone()
        if row is None:
            raise KeyError("project not found")
        return row["instructions"] or ""

    # -- conflict pin (B8) ------------------------------------------------------

    def get_conflict_pin(self, project_id: str, user_id: str) -> str | None:
        row = self._connection.execute(
            "SELECT conflict_pin FROM sydney_projects WHERE project_id=? AND user_id=?",
            (project_id, user_id)).fetchone()
        if row is None:
            raise KeyError("project not found")
        return row["conflict_pin"]

    def set_conflict_pin(self, project_id: str, user_id: str,
                         document_id: str | None,
                         actor_id: str | None = None) -> str | None:
        self.get_project(project_id, user_id)
        if document_id is not None:
            doc = self.get_project_document(document_id, user_id)
            if doc["project_id"] != project_id:
                raise KeyError("document not found in project")
        self._connection.execute(
            "UPDATE sydney_projects SET conflict_pin=?, updated_at=?, updated_by=? "
            "WHERE project_id=?",
            (document_id, utc_now(), actor_id or user_id, project_id))
        self._connection.commit()
        return document_id

    # -- document metadata helpers ----------------------------------------------

    def get_project_document(self, document_id: str, user_id: str) -> dict:
        row = self._connection.execute(
            "SELECT * FROM sydney_project_documents WHERE document_id=? AND user_id=?",
            (document_id, user_id)).fetchone()
        if row is None:
            raise KeyError("document not found")
        return dict(row)

    def document_by_knowledge_id(self, knowledge_document_id: str) -> dict | None:
        row = self._connection.execute(
            "SELECT * FROM sydney_project_documents WHERE knowledge_document_id=?",
            (knowledge_document_id,)).fetchone()
        return dict(row) if row else None

    def get_notes(self, project_id: str, user_id: str) -> str:
        row = self._connection.execute(
            "SELECT notes FROM sydney_projects WHERE project_id=? AND user_id=?",
            (project_id, user_id)).fetchone()
        if row is None:
            raise KeyError("project not found")
        return row["notes"] or ""

    def set_notes(self, project_id: str, user_id: str, notes: str,
                  actor_id: str | None = None) -> str:
        self.get_project(project_id, user_id)
        self._connection.execute(
            "UPDATE sydney_projects SET notes=?, updated_at=?, updated_by=? "
            "WHERE project_id=?",
            (notes, utc_now(), actor_id or user_id, project_id))
        self._connection.commit()
        return notes

    def create_project(
        self,
        user_id: str,
        title: str,
        description: str = "",
        org_id: str | None = None,
        visibility: str | None = None,
        objective: str = "",
        status: str = "planning",
        next_milestone: str = "",
        key_questions: list[str] | None = None,
    ) -> Project:
        if not user_id:
            raise ValueError("user_id is required")
        title = (title or "").strip()
        if not title:
            raise ValueError("project title is required")
        vis = (visibility or ("org" if org_id else "private")).strip().lower()
        if vis not in ("private", "org"):
            raise ValueError("visibility must be 'private' or 'org'")
        if vis == "org":
            if not org_id:
                raise ValueError("org_id is required for org visibility")
            # membership required; KeyError keeps non-membership 404-safe
            if self._org_role(org_id, user_id) is None:
                raise KeyError("organization not found")
        else:
            org_id = None
        status = (status or "planning").strip().lower()
        if status not in ("planning", "active", "review", "done"):
            raise ValueError("status must be planning, active, review, or done")
        clean_questions = [str(q).strip()[:500] for q in (key_questions or []) if str(q).strip()]
        now = utc_now()
        project_id = str(uuid.uuid4())
        self._connection.execute(
            """
            INSERT INTO sydney_projects
            (project_id, user_id, title, description, created_at, updated_at,
             archived, visibility, org_id, objective, status, next_milestone,
             key_questions)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)
            """,
            (project_id, user_id, title, description.strip(), now, now,
             vis, org_id, objective.strip(), status,
             next_milestone.strip(), json.dumps(clean_questions)),
        )
        self._connection.commit()
        return self.get_project(project_id, user_id)

    def get_project(self, project_id: str, user_id: str) -> Project:
        row = self._connection.execute(
            """
            SELECT * FROM sydney_projects
            WHERE project_id = ? AND user_id = ?
            """,
            (project_id, user_id),
        ).fetchone()
        if row is None:
            raise KeyError("project not found")
        return self._to_project(row)

    def list_projects(self, user_id: str, include_archived: bool = False,
                      scope: str = "mine") -> list[Project]:
        """List projects visible to ``user_id``.

        ``scope='mine'`` (default): owned projects only — unchanged legacy
        behavior. ``scope='org'``: org-visible projects in orgs the caller
        belongs to. ``scope='all'``: owned + org-visible.
        """
        scope = (scope or "mine").strip().lower()
        if scope not in ("mine", "org", "all"):
            raise ValueError("scope must be 'mine', 'org', or 'all'")
        org_ids = self._member_org_ids(user_id) if scope in ("org", "all") else []
        if scope == "mine" or (scope == "org" and not org_ids):
            if scope == "org":
                return []
            where, args = "user_id = ?", [user_id]
        elif scope == "org":
            marks = ",".join("?" for _ in org_ids)
            where = f"visibility = 'org' AND org_id IN ({marks})"
            args = list(org_ids)
        else:  # all
            if org_ids:
                marks = ",".join("?" for _ in org_ids)
                where = (f"(user_id = ? OR (visibility = 'org' "
                         f"AND org_id IN ({marks})))")
                args = [user_id, *org_ids]
            else:
                where, args = "user_id = ?", [user_id]
        query = f"SELECT * FROM sydney_projects WHERE {where}"
        if not include_archived:
            query += " AND archived = 0"
        query += " ORDER BY updated_at DESC"
        rows = self._connection.execute(query, args).fetchall()
        return [self._to_project(row) for row in rows]

    def list_org_projects(self, org_id: str,
                          include_archived: bool = False) -> list[Project]:
        """Org-visible projects shared to ``org_id`` (any owner)."""
        query = ("SELECT * FROM sydney_projects "
                 "WHERE org_id = ? AND visibility = 'org'")
        args: list = [org_id]
        if not include_archived:
            query += " AND archived = 0"
        query += " ORDER BY updated_at DESC"
        rows = self._connection.execute(query, args).fetchall()
        return [self._to_project(row) for row in rows]

    def update_project(self, project_id: str, user_id: str,
                       title: str | None = None, description: str | None = None,
                       instructions: str | None = None,
                       objective: str | None = None,
                       status: str | None = None,
                       next_milestone: str | None = None,
                       key_questions: list[str] | None = None,
                       actor_id: str | None = None) -> Project:
        project = self.get_project(project_id, user_id)
        t = (title or project.title).strip()
        if not t:
            raise ValueError("project title is required")
        d = project.description if description is None else description.strip()
        ins = project.instructions if instructions is None else instructions.strip()[:20000]
        obj = project.objective if objective is None else objective.strip()
        new_status = project.status if status is None else status.strip().lower()
        if new_status not in ("planning", "active", "review", "done"):
            raise ValueError("status must be planning, active, review, or done")
        next_m = project.next_milestone if next_milestone is None else next_milestone.strip()
        questions = (
            list(project.key_questions or [])
            if key_questions is None
            else [str(q).strip()[:500] for q in key_questions if str(q).strip()]
        )
        self._connection.execute(
            """
            UPDATE sydney_projects
            SET title=?, description=?, instructions=?, objective=?, status=?,
                next_milestone=?, key_questions=?, updated_at=?, updated_by=?
            WHERE project_id=? AND user_id=?
            """,
            (t, d, ins, obj, new_status, next_m,
             json.dumps(questions), utc_now(), actor_id or user_id, project_id, user_id))
        self._connection.commit()
        return self.get_project(project_id, user_id)

    def set_archived(self, project_id: str, user_id: str, archived: bool,
                     actor_id: str | None = None) -> None:
        self.get_project(project_id, user_id)
        with self._connection:
            self._connection.execute(
                "UPDATE sydney_projects SET archived = ?, updated_at = ?, updated_by = ? "
                "WHERE project_id = ?",
                (1 if archived else 0, utc_now(), actor_id or user_id, project_id))
        self._connection.commit()

    def add_chat(self, project_id: str, user_id: str, chat_id: str) -> None:
        self.get_project(project_id, user_id)
        self._connection.execute(
            """
            INSERT OR IGNORE INTO sydney_project_chats
            (project_id, chat_id, user_id, added_at)
            VALUES (?, ?, ?, ?)
            """,
            (project_id, chat_id, user_id, utc_now()),
        )
        self._connection.commit()

    def list_chats(self, project_id: str, user_id: str) -> list[str]:
        self.get_project(project_id, user_id)
        rows = self._connection.execute(
            """
            SELECT chat_id FROM sydney_project_chats
            WHERE project_id = ? AND user_id = ?
            ORDER BY added_at ASC
            """,
            (project_id, user_id),
        ).fetchall()
        return [row["chat_id"] for row in rows]

    def add_document(
        self,
        project_id: str,
        user_id: str,
        filename: str,
        media_type: str,
        size_bytes: int,
        sha256: str,
        metadata: Mapping[str, Any] | None = None,
        actor_id: str | None = None,
    ) -> str:
        self.get_project(project_id, user_id)
        document_id = str(uuid.uuid4())
        actor = actor_id or user_id
        now = utc_now()
        self._connection.execute(
            """
            INSERT INTO sydney_project_documents
            (document_id, project_id, user_id, filename, media_type, size_bytes,
             sha256, status, created_at, metadata, created_by, updated_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'uploaded', ?, ?, ?, ?)
            """,
            (
                document_id,
                project_id,
                user_id,
                filename,
                media_type,
                size_bytes,
                sha256,
                now,
                json.dumps(dict(metadata or {}), ensure_ascii=False),
                actor,
                actor,
            ),
        )
        self._connection.commit()
        return document_id

    def list_documents(self, project_id: str, user_id: str) -> list[dict]:
        self.get_project(project_id, user_id)
        rows = self._connection.execute(
            """
            SELECT document_id, project_id, filename, media_type, size_bytes,
                   status, page_count, language, created_at, metadata
            FROM sydney_project_documents
            WHERE project_id = ? AND user_id = ? AND status != 'deleted'
            ORDER BY created_at DESC
            """,
            (project_id, user_id),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["metadata"] = json.loads(d.get("metadata") or "{}")
            except (TypeError, json.JSONDecodeError):
                d["metadata"] = {}
            out.append(d)
        return out

    def project_stats(self, project_id: str, user_id: str) -> dict:
        """Aggregate dashboard stats for one project (user-scoped)."""
        project = self.get_project(project_id, user_id)
        doc_rows = self._connection.execute(
            """
            SELECT status, created_at FROM sydney_project_documents
            WHERE project_id = ? AND user_id = ? AND status != 'deleted'
            """,
            (project_id, user_id),
        ).fetchall()
        chat_count = self._connection.execute(
            """
            SELECT COUNT(*) FROM sydney_project_chats
            WHERE project_id = ? AND user_id = ?
            """,
            (project_id, user_id),
        ).fetchone()[0]
        sum_row = self._connection.execute(
            """
            SELECT COUNT(*) AS n, MAX(created_at) AS last
            FROM sydney_summaries
            WHERE project_id = ? AND user_id = ?
            """,
            (project_id, user_id),
        ).fetchone()
        timestamps = [project.updated_at] + [r["created_at"] for r in doc_rows]
        if sum_row["last"]:
            timestamps.append(sum_row["last"])
        return {
            "project_id": project_id,
            "document_count": len(doc_rows),
            "indexed_count": sum(
                1 for r in doc_rows if r["status"] in ("ready", "indexed")),
            "chat_count": int(chat_count),
            "summary_count": int(sum_row["n"]),
            "last_activity": max(timestamps) if timestamps else project.updated_at,
        }

    def save_summary(self, document_id: str, project_id: str, user_id: str,
                     kind: str, content: str, style: str | None = None,
                     actor_id: str | None = None) -> str:
        sid = str(uuid.uuid4())
        self._connection.execute(
            "INSERT INTO sydney_summaries (summary_id, document_id, project_id,"
            " user_id, kind, style, content, created_at, created_by)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, document_id, project_id, user_id, kind, style, content,
             utc_now(), actor_id or user_id))
        self._connection.commit()
        return sid

    def list_summaries(self, user_id: str, project_id: str | None = None,
                       document_id: str | None = None) -> list[dict]:
        q = ("SELECT summary_id, document_id, project_id, kind, style,"
             " substr(content,1,4000) AS content, created_at"
             " FROM sydney_summaries WHERE user_id = ?")
        args: list = [user_id]
        if project_id:
            q += " AND project_id = ?"; args.append(project_id)
        if document_id:
            q += " AND document_id = ?"; args.append(document_id)
        q += " ORDER BY created_at DESC LIMIT 200"
        return [dict(r) for r in self._connection.execute(q, args).fetchall()]

    def update_document_status(
        self,
        document_id: str,
        user_id: str,
        status: str,
        page_count: int | None = None,
        language: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        actor_id: str | None = None,
    ) -> None:
        allowed = {"uploaded", "parsing", "ready", "indexed", "failed", "deleted"}
        if status not in allowed:
            raise ValueError("invalid document status")
        values = (
            status, page_count, language,
            json.dumps(dict(metadata or {}), ensure_ascii=False),
            utc_now(),
        )
        if actor_id is None:
            cursor = self._connection.execute(
                """
                UPDATE sydney_project_documents
                SET status = ?, page_count = ?, language = ?, metadata = ?, updated_at = ?
                WHERE document_id = ? AND user_id = ?
                """,
                (*values, document_id, user_id),
            )
        else:
            cursor = self._connection.execute(
                """
                UPDATE sydney_project_documents
                SET status = ?, page_count = ?, language = ?, metadata = ?,
                    updated_at = ?, updated_by = ?
                WHERE document_id = ? AND user_id = ?
                """,
                (*values, actor_id, document_id, user_id),
            )
        self._connection.commit()
        if cursor.rowcount != 1:
            raise KeyError("document not found")

    def mark_document_indexed(self, document_id: str, user_id: str,
                              knowledge_document_id: str,
                              actor_id: str | None = None) -> None:
        """Record successful chunk indexing: status + knowledge doc link."""
        if actor_id is None:
            cursor = self._connection.execute(
                """
                UPDATE sydney_project_documents
                SET status = 'indexed', knowledge_document_id = ?, updated_at = ?
                WHERE document_id = ? AND user_id = ?
                """,
                (knowledge_document_id, utc_now(), document_id, user_id),
            )
        else:
            cursor = self._connection.execute(
                """
                UPDATE sydney_project_documents
                SET status = 'indexed', knowledge_document_id = ?, updated_at = ?,
                    updated_by = ?
                WHERE document_id = ? AND user_id = ?
                """,
                (knowledge_document_id, utc_now(), actor_id, document_id, user_id),
            )
        self._connection.commit()
        if cursor.rowcount != 1:
            raise KeyError("document not found")

    def bump_document_version(self, document_id: str, user_id: str,
                              actor_id: str | None = None) -> int:
        row = self.get_project_document(document_id, user_id)
        version = int(row.get("version") or 1) + 1
        self._connection.execute(
            "UPDATE sydney_project_documents SET version = ?, updated_at = ?, "
            "updated_by = ? WHERE document_id = ? AND user_id = ?",
            (version, utc_now(), actor_id or user_id, document_id, user_id))
        self._connection.commit()
        return version

    # -- durable project work --------------------------------------------------

    def create_task(self, project_id: str, user_id: str, title: str,
                    owner: str = "", due_date: str | None = None, *,
                    actor_id: str | None = None) -> dict:
        self.get_project(project_id, user_id)
        title = (title or "").strip()
        if not title:
            raise ValueError("task title is required")
        now = utc_now()
        task_id = str(uuid.uuid4())
        actor = actor_id or user_id
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO sydney_project_tasks
                (task_id, project_id, user_id, title, status, owner, due_date,
                 created_at, updated_at, created_by, updated_by)
                VALUES (?, ?, ?, ?, 'todo', ?, ?, ?, ?, ?, ?)
                """,
                (task_id, project_id, user_id, title, owner.strip()[:200],
                 due_date, now, now, actor, actor))
        return self.get_task(project_id, user_id, task_id)

    def list_tasks(self, project_id: str, user_id: str) -> list[dict]:
        self.get_project(project_id, user_id)
        rows = self._connection.execute(
            """
            SELECT * FROM sydney_project_tasks
            WHERE project_id=? ORDER BY created_at DESC
            """, (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_task(self, project_id: str, user_id: str, task_id: str) -> dict:
        self.get_project(project_id, user_id)
        row = self._connection.execute(
            "SELECT * FROM sydney_project_tasks WHERE project_id=? AND task_id=?",
            (project_id, task_id)).fetchone()
        if row is None:
            raise KeyError("task not found")
        return dict(row)

    def update_task(self, project_id: str, user_id: str, task_id: str,
                    status: str | None = None, title: str | None = None,
                    owner: str | None = None, due_date: str | None = None, *,
                    actor_id: str | None = None) -> dict:
        task = self.get_task(project_id, user_id, task_id)
        new_status = task["status"] if status is None else status.strip().lower()
        if new_status not in ("todo", "doing", "done"):
            raise ValueError("task status must be todo, doing, or done")
        new_title = task["title"] if title is None else title.strip()
        if not new_title:
            raise ValueError("task title is required")
        new_owner = task["owner"] if owner is None else owner.strip()
        new_due = task["due_date"] if due_date is None else due_date
        with self._connection:
            self._connection.execute(
                """
                UPDATE sydney_project_tasks
                SET title=?, status=?, owner=?, due_date=?, updated_at=?, updated_by=?
                WHERE project_id=? AND task_id=?
                """,
                (new_title, new_status, new_owner[:200], new_due,
                 utc_now(), actor_id or user_id, project_id, task_id))
        return self.get_task(project_id, user_id, task_id)

    def create_decision(self, project_id: str, user_id: str, title: str,
                        rationale: str = "", *,
                        actor_id: str | None = None) -> dict:
        self.get_project(project_id, user_id)
        title = (title or "").strip()
        if not title:
            raise ValueError("decision title is required")
        now = utc_now()
        decision_id = str(uuid.uuid4())
        actor = actor_id or user_id
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO sydney_project_decisions
                (decision_id, project_id, user_id, title, rationale, status,
                 created_at, updated_at, created_by, updated_by)
                VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)
                """,
                (decision_id, project_id, user_id, title,
                 rationale.strip()[:20000], now, now, actor, actor))
        return self.get_decision(project_id, user_id, decision_id)

    def list_decisions(self, project_id: str, user_id: str) -> list[dict]:
        self.get_project(project_id, user_id)
        rows = self._connection.execute(
            "SELECT * FROM sydney_project_decisions WHERE project_id=? ORDER BY created_at DESC",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_decision(self, project_id: str, user_id: str, decision_id: str) -> dict:
        self.get_project(project_id, user_id)
        row = self._connection.execute(
            "SELECT * FROM sydney_project_decisions WHERE project_id=? AND decision_id=?",
            (project_id, decision_id)).fetchone()
        if row is None:
            raise KeyError("decision not found")
        return dict(row)

    def update_decision(self, project_id: str, user_id: str, decision_id: str,
                        status: str | None = None,
                        title: str | None = None,
                        rationale: str | None = None, *,
                        actor_id: str | None = None) -> dict:
        decision = self.get_decision(project_id, user_id, decision_id)
        new_status = decision["status"] if status is None else status.strip().lower()
        if new_status not in ("open", "decided", "superseded"):
            raise ValueError("decision status must be open, decided, or superseded")
        new_title = decision["title"] if title is None else title.strip()
        if not new_title:
            raise ValueError("decision title is required")
        new_rationale = decision["rationale"] if rationale is None else rationale.strip()
        with self._connection:
            self._connection.execute(
                """
                UPDATE sydney_project_decisions
                SET title=?, rationale=?, status=?, updated_at=?, updated_by=?
                WHERE project_id=? AND decision_id=?
                """,
                (new_title, new_rationale[:20000], new_status, utc_now(),
                 actor_id or user_id,
                 project_id, decision_id))
        return self.get_decision(project_id, user_id, decision_id)

    def create_risk(self, project_id: str, user_id: str, title: str,
                    likelihood: str = "medium", severity: str = "medium",
                    mitigation: str = "", *,
                    actor_id: str | None = None) -> dict:
        self.get_project(project_id, user_id)
        title = (title or "").strip()
        if not title:
            raise ValueError("risk title is required")
        likelihood = likelihood.strip().lower()
        severity = severity.strip().lower()
        if likelihood not in ("low", "medium", "high"):
            raise ValueError("likelihood must be low, medium, or high")
        if severity not in ("low", "medium", "high"):
            raise ValueError("severity must be low, medium, or high")
        now = utc_now()
        risk_id = str(uuid.uuid4())
        actor = actor_id or user_id
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO sydney_project_risks
                (risk_id, project_id, user_id, title, likelihood, severity,
                 mitigation, status, created_at, updated_at, created_by, updated_by)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)
                """,
                (risk_id, project_id, user_id, title, likelihood, severity,
                 mitigation.strip()[:20000], now, now, actor, actor))
        return self.get_risk(project_id, user_id, risk_id)

    def list_risks(self, project_id: str, user_id: str) -> list[dict]:
        self.get_project(project_id, user_id)
        rows = self._connection.execute(
            "SELECT * FROM sydney_project_risks WHERE project_id=? ORDER BY created_at DESC",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_risk(self, project_id: str, user_id: str, risk_id: str) -> dict:
        self.get_project(project_id, user_id)
        row = self._connection.execute(
            "SELECT * FROM sydney_project_risks WHERE project_id=? AND risk_id=?",
            (project_id, risk_id)).fetchone()
        if row is None:
            raise KeyError("risk not found")
        return dict(row)

    def update_risk(self, project_id: str, user_id: str, risk_id: str,
                    status: str | None = None, title: str | None = None,
                    likelihood: str | None = None, severity: str | None = None,
                    mitigation: str | None = None, *,
                    actor_id: str | None = None) -> dict:
        risk = self.get_risk(project_id, user_id, risk_id)
        new_status = risk["status"] if status is None else status.strip().lower()
        if new_status not in ("open", "mitigating", "accepted", "closed"):
            raise ValueError("risk status must be open, mitigating, accepted, or closed")
        new_title = risk["title"] if title is None else title.strip()
        if not new_title:
            raise ValueError("risk title is required")
        new_likelihood = risk["likelihood"] if likelihood is None else likelihood.strip().lower()
        new_severity = risk["severity"] if severity is None else severity.strip().lower()
        if new_likelihood not in ("low", "medium", "high"):
            raise ValueError("likelihood must be low, medium, or high")
        if new_severity not in ("low", "medium", "high"):
            raise ValueError("severity must be low, medium, or high")
        new_mitigation = risk["mitigation"] if mitigation is None else mitigation.strip()
        with self._connection:
            self._connection.execute(
                """
                UPDATE sydney_project_risks
                SET title=?, likelihood=?, severity=?, mitigation=?, status=?,
                    updated_at=?, updated_by=?
                WHERE project_id=? AND risk_id=?
                """,
                (new_title, new_likelihood, new_severity, new_mitigation[:20000],
                 new_status, utc_now(), actor_id or user_id, project_id, risk_id))
        return self.get_risk(project_id, user_id, risk_id)

    def create_milestone(self, project_id: str, user_id: str, title: str,
                         target_date: str | None = None, *,
                         actor_id: str | None = None) -> dict:
        self.get_project(project_id, user_id)
        title = (title or "").strip()
        if not title:
            raise ValueError("milestone title is required")
        now = utc_now()
        milestone_id = str(uuid.uuid4())
        actor = actor_id or user_id
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO sydney_project_milestones
                (milestone_id, project_id, user_id, title, target_date, done,
                 created_at, updated_at, created_by, updated_by)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (milestone_id, project_id, user_id, title, target_date, now, now,
                 actor, actor))
        return self.get_milestone(project_id, user_id, milestone_id)

    def list_milestones(self, project_id: str, user_id: str) -> list[dict]:
        self.get_project(project_id, user_id)
        rows = self._connection.execute(
            "SELECT * FROM sydney_project_milestones WHERE project_id=? ORDER BY created_at DESC",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_milestone(self, project_id: str, user_id: str, milestone_id: str) -> dict:
        self.get_project(project_id, user_id)
        row = self._connection.execute(
            "SELECT * FROM sydney_project_milestones WHERE project_id=? AND milestone_id=?",
            (project_id, milestone_id)).fetchone()
        if row is None:
            raise KeyError("milestone not found")
        return dict(row)

    def update_milestone(self, project_id: str, user_id: str, milestone_id: str,
                         title: str | None = None,
                         target_date: str | None = None,
                         done: bool | None = None, *,
                         actor_id: str | None = None) -> dict:
        milestone = self.get_milestone(project_id, user_id, milestone_id)
        new_title = milestone["title"] if title is None else title.strip()
        if not new_title:
            raise ValueError("milestone title is required")
        new_date = milestone["target_date"] if target_date is None else target_date
        new_done = bool(milestone["done"]) if done is None else bool(done)
        with self._connection:
            self._connection.execute(
                """
                UPDATE sydney_project_milestones
                SET title=?, target_date=?, done=?, updated_at=?, updated_by=?
                WHERE project_id=? AND milestone_id=?
                """,
                (new_title, new_date, 1 if new_done else 0, utc_now(),
                 actor_id or user_id,
                 project_id, milestone_id))
        return self.get_milestone(project_id, user_id, milestone_id)

    def list_project_activity(self, project_id: str, user_id: str,
                              limit: int = 200) -> list[dict]:
        self.get_project(project_id, user_id)
        events: list[dict] = []
        project = self.get_project(project_id, user_id)
        events.append({
            "ts": project.created_at,
            "actor": user_id,
            "action": "project.created",
            "detail": project.project_id,
        })
        if project.updated_at != project.created_at:
            events.append({
                "ts": project.updated_at,
                "actor": project.updated_by or project.user_id,
                "action": "project.updated",
                "detail": project.project_id,
            })
        specs = (
            ("sydney_project_tasks", "task_id", "title", "status", "task"),
            ("sydney_project_decisions", "decision_id", "title", "status", "decision"),
            ("sydney_project_risks", "risk_id", "title", "status", "risk"),
            ("sydney_project_milestones", "milestone_id", "title", "done", "milestone"),
        )
        for table, id_col, title_col, state_col, domain in specs:
            rows = self._connection.execute(
                f"SELECT * FROM {table} WHERE project_id=? ORDER BY updated_at DESC",
                (project_id,)).fetchall()
            for row in rows:
                events.append({
                    "ts": row["created_at"],
                    "actor": row["created_by"] or row["user_id"],
                    "action": f"{domain}.created",
                    "detail": str(row[id_col]),
                })
                if row["updated_at"] != row["created_at"]:
                    action = f"{domain}.completed" if domain == "milestone" and row["done"] else f"{domain}.updated"
                    events.append({
                        "ts": row["updated_at"],
                        "actor": row["updated_by"] or row["user_id"],
                        "action": action,
                        "detail": str(row[id_col]),
                    })
        events.sort(key=lambda event: event["ts"], reverse=True)
        return events[:limit]

    def delete_project(self, project_id: str, user_id: str) -> dict:
        self.get_project(project_id, user_id)
        with self._connection:
            chats = self._connection.execute(
                "SELECT COUNT(*) FROM sydney_project_chats WHERE project_id = ?",
                (project_id,),
            ).fetchone()[0]
            documents = self._connection.execute(
                "SELECT COUNT(*) FROM sydney_project_documents WHERE project_id = ?",
                (project_id,),
            ).fetchone()[0]
            for table in (
                "sydney_project_tasks",
                "sydney_project_decisions",
                "sydney_project_risks",
                "sydney_project_milestones",
                "sydney_project_collections",
                "sydney_project_chats",
            ):
                self._connection.execute(
                    f"DELETE FROM {table} WHERE project_id = ?", (project_id,))
            self._connection.execute(
                "DELETE FROM sydney_project_documents WHERE project_id = ?", (project_id,)
            )
            self._connection.execute(
                "DELETE FROM sydney_summaries WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            )
            self._connection.execute(
                "DELETE FROM sydney_projects WHERE project_id = ?", (project_id,)
            )
        return {
            "project_id": project_id,
            "chats_removed": chats,
            "documents_removed": documents,
        }

    def close(self) -> None:
        self._connection.close()
