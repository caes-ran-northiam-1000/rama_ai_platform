"""Curriculum service — learning paths built from knowledge collections
and web sources (Rama v4 "Personal Knowledge Curriculum / Learning Studio",
``docs/v4/packages/master_v4/16_ROADMAP``).

A *learning path* is a sequenced set of modules derived from a topic →
prerequisite graph:

- topics are declared explicitly via ``topics=[{id, title, prerequisites}]``
  or auto-derived (one topic per source document / web source);
- prerequisites are topologically sequenced (Kahn's algorithm); cycles fall
  back to declaration order with a warning recorded on the path;
- each topic expands into modules of type ``read`` (intro/source material),
  ``doc`` (one per underlying document), ``exercise`` (prompt stub grounded
  in the topic sources) and ``checkpoint`` (module-completion assessment).

Progress is tracked per user in ``lc_progress``; a module moves
``not_started → in_progress → completed`` and path completion is derived
(never stored as a lie — ``status`` is recomputed on read).

The service is storage-agnostic about the knowledge corpus: pass a
``knowledge`` object implementing ``visible_collections(user_id)`` and
``list_documents(collection_id)`` (the v3 ``KnowledgeIndex`` API), or pass
pre-resolved ``documents``/``web_sources`` directly.
"""
from __future__ import annotations

import re
from typing import Any
from collections.abc import Iterable, Mapping, Sequence

from ._common import (LearningService, WRITER_ROLES, actor_id, dumps, loads,
                      new_id, utcnow)

MODULE_TYPES = frozenset({"read", "doc", "exercise", "checkpoint"})
MODULE_STATUS = frozenset({"not_started", "in_progress", "completed",
                           "skipped"})
_PATH_STATUS = frozenset({"draft", "active", "completed", "archived"})

DDL = """
CREATE TABLE IF NOT EXISTS lc_paths (
    path_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    org_id TEXT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    pack_id TEXT,
    topic_graph_json TEXT NOT NULL DEFAULT '[]',
    source_manifest_json TEXT NOT NULL DEFAULT '[]',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lc_paths_owner ON lc_paths(owner_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_lc_paths_org ON lc_paths(org_id);

CREATE TABLE IF NOT EXISTS lc_modules (
    module_id TEXT PRIMARY KEY,
    path_id TEXT NOT NULL REFERENCES lc_paths(path_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    topic_id TEXT NOT NULL,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    body_json TEXT NOT NULL DEFAULT '{}',
    prerequisites_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lc_modules_path ON lc_modules(path_id, seq);

CREATE TABLE IF NOT EXISTS lc_progress (
    path_id TEXT NOT NULL,
    module_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'not_started',
    score REAL,
    notes TEXT NOT NULL DEFAULT '',
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (path_id, module_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_lc_progress_user ON lc_progress(user_id, path_id);
"""


class CurriculumError(Exception):
    """Base error for the curriculum slice."""


class PathNotFoundError(CurriculumError, LookupError):
    pass


class CurriculumAccessError(CurriculumError, PermissionError):
    pass


class CurriculumService(LearningService):
    """Actor-first learning-path builder + progress tracker."""

    DDL = DDL

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _slug(text: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
        return slug[:60] or "topic"

    def _visible_collections(self, actor: Mapping[str, Any]) -> list[dict]:
        """Collections the actor may use as curriculum sources."""
        uid = actor_id(actor)
        if self.knowledge is None:
            return []
        try:
            return list(self.knowledge.visible_collections(uid) or [])
        except TypeError:  # signature without user_id
            return list(self.knowledge.visible_collections() or [])

    def _collection_docs(self, collection_id: str) -> list[dict]:
        docs = self.knowledge.list_documents(collection_id) or []
        return [d for d in docs
                if str(d.get("status", "ready")).lower() in
                ("ready", "indexed", "complete", "ok", "")]

    def _can_read(self, path: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        uid = actor_id(actor)
        if path["owner_id"] == uid:
            return True
        org = path.get("org_id")
        return org is not None and org == actor.get("org_id")

    def _can_write(self, path: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        return path["owner_id"] == actor_id(actor) or (
            actor.get("role") in WRITER_ROLES
            and path.get("org_id") is not None
            and path.get("org_id") == actor.get("org_id"))

    def _get_path_row(self, conn, path_id: str):
        row = conn.execute("SELECT * FROM lc_paths WHERE path_id=?",
                           (path_id,)).fetchone()
        if row is None:
            raise PathNotFoundError(f"Learning path {path_id} was not found.")
        return row

    # --------------------------------------------------------------- build
    def build_path(self, actor: Mapping[str, Any], *,
                   title: str,
                   collection_ids: Sequence[str] | None = None,
                   web_sources: Sequence[Mapping[str, Any]] | None = None,
                   documents: Sequence[Mapping[str, Any]] | None = None,
                   topics: Sequence[Mapping[str, Any]] | None = None,
                   pack: Mapping[str, Any] | None = None,
                   description: str = "",
                   path_id: str | None = None) -> dict[str, Any]:
        """Build + persist a learning path.

        ``collection_ids`` are expanded through ``self.knowledge`` into
        document sources; ``web_sources`` are ``{title, url, description?}``
        entries; ``documents`` accepts pre-resolved source dicts
        (``{document_id?, collection_id?, title/name, kind?, url?}``).
        ``topics`` optionally declares ``{id?, title, prerequisites?}``;
        otherwise one topic is derived per source.
        """
        uid = actor_id(actor)
        title = (title or "").strip()
        if not title:
            raise ValueError("Path title is required.")

        sources = self._gather_sources(actor, collection_ids, web_sources,
                                       documents)
        if not sources:
            raise ValueError("A learning path needs at least one source "
                             "(collection document or web source).")

        topic_list, order, warnings = self._plan_topics(sources, topics)
        # ``pack`` may be a raw manifest or a DomainPackService.get_pack()
        # row (which nests the manifest under "manifest").
        pack_manifest = pack
        if isinstance(pack, Mapping) and isinstance(
                pack.get("manifest"), Mapping):
            pack_manifest = {**pack["manifest"],
                             "id": pack.get("id") or pack["manifest"].get("id"),
                             "pack_id": pack.get("pack_id")}
        pack_id = (pack_manifest or {}).get("id") or (
            pack_manifest or {}).get("pack_id")
        now = utcnow()
        pid = path_id or new_id("path")

        modules = self._expand_modules(pid, topic_list, order,
                                       pack_manifest, sources)

        with self._lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO lc_paths (path_id, owner_id, org_id, title,"
                " description, status, pack_id, topic_graph_json,"
                " source_manifest_json, warnings_json, created_at,"
                " updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, uid, actor.get("org_id"), title, description[:2000],
                 "active", pack_id, dumps(topic_list), dumps(sources),
                 dumps(warnings), now, now))
            for m in modules:
                conn.execute(
                    "INSERT INTO lc_modules (module_id, path_id, seq,"
                    " topic_id, type, title, body_json, prerequisites_json,"
                    " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (m["module_id"], pid, m["seq"], m["topic_id"], m["type"],
                     m["title"], dumps(m["body"]),
                     dumps(m["prerequisites"]), now))
        return self.get_path(actor, pid)

    # ------------------------------------------------------- source gathering
    def _gather_sources(self, actor, collection_ids, web_sources,
                        documents) -> list[dict[str, Any]]:
        sources: list[dict[str, Any]] = []
        visible = {c.get("collection_id"): c
                   for c in self._visible_collections(actor)}
        for cid in collection_ids or []:
            col = visible.get(cid)
            if col is None:
                # collection may still exist but be invisible — skip silently
                # rather than leak its existence via error text.
                continue
            for doc in self._collection_docs(cid):
                sources.append({
                    "kind": "collection_document",
                    "collection_id": cid,
                    "collection_name": col.get("name"),
                    "document_id": doc.get("document_id"),
                    "title": doc.get("name") or doc.get("title") or "Document",
                    "doc_kind": doc.get("kind"),
                    "url": doc.get("url"),
                })
        for ws in web_sources or []:
            url = str((ws or {}).get("url") or "").strip()
            if not url:
                continue
            sources.append({
                "kind": "web_source",
                "title": str(ws.get("title") or url)[:300],
                "url": url,
                "description": str(ws.get("description") or "")[:1000],
            })
        for doc in documents or []:
            title = str(doc.get("title") or doc.get("name") or "Document")
            sources.append({
                "kind": "document",
                "document_id": doc.get("document_id"),
                "collection_id": doc.get("collection_id"),
                "title": title[:300],
                "doc_kind": doc.get("kind"),
                "url": doc.get("url"),
            })
        return sources

    # --------------------------------------------------------- topic planning
    def _plan_topics(self, sources, topics):
        """Return (topic_list, order, warnings).

        ``order`` is the topologically sorted topic-id list. Explicit topics
        may carry ``prerequisites`` (topic ids or indices); without topics,
        each source becomes its own topic in declaration order.
        """
        warnings: list[str] = []
        if topics:
            topic_list = []
            seen = set()
            for i, t in enumerate(topics):
                tid = str(t.get("id") or self._slug(str(t.get("title") or i)))
                if tid in seen:
                    warnings.append(f"duplicate topic id {tid!r} renamed")
                    tid = f"{tid}-{i}"
                seen.add(tid)
                topic_list.append({
                    "id": tid,
                    "title": str(t.get("title") or tid)[:300],
                    "prerequisites": [str(p) for p in
                                      (t.get("prerequisites") or [])],
                    "source_indexes": list(t.get("source_indexes") or []),
                })
            order, cycle = self._topo_sort(topic_list)
            if cycle:
                warnings.append(
                    "prerequisite cycle detected; remaining topics appended "
                    "in declaration order")
            # distribute sources across topics when none claim them
            if topic_list and not any(t["source_indexes"]
                                      for t in topic_list):
                for i, idx in enumerate(range(len(sources))):
                    topic_list[i % len(topic_list)]["source_indexes"].append(idx)
            return topic_list, order, warnings

        topic_list = [{
            "id": f"t{i}",
            "title": s["title"],
            "prerequisites": [],
            "source_indexes": [i],
        } for i, s in enumerate(sources)]
        return topic_list, [t["id"] for t in topic_list], warnings

    @staticmethod
    def _topo_sort(topic_list: list[dict]) -> tuple[list[str], bool]:
        ids = [t["id"] for t in topic_list]
        known = set(ids)
        indeg = {tid: 0 for tid in ids}
        adj: dict[str, list[str]] = {tid: [] for tid in ids}
        for t in topic_list:
            for pre in t["prerequisites"]:
                if pre in known and pre != t["id"]:
                    adj[pre].append(t["id"])
                    indeg[t["id"]] += 1
        queue = [tid for tid in ids if indeg[tid] == 0]
        order: list[str] = []
        while queue:
            # stable: preserve declaration order among ready nodes
            queue.sort(key=ids.index)
            node = queue.pop(0)
            order.append(node)
            for nxt in adj[node]:
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    queue.append(nxt)
        cyclic = len(order) != len(ids)
        if cyclic:
            order.extend(tid for tid in ids if tid not in set(order))
        return order, cyclic

    # ----------------------------------------------------------- module plan
    def _expand_modules(self, path_id, topic_list, order, pack, sources):
        """Expand the ordered topic graph into typed modules."""
        templates = ((pack or {}).get("learning") or {}).get(
            "module_templates") or {}
        modules: list[dict] = []
        seq = 0
        topics_by_id = {t["id"]: t for t in topic_list}
        for tid in order:
            topic = topics_by_id[tid]
            idxs = topic.get("source_indexes") or []
            topic_sources = [sources[i] for i in idxs
                             if isinstance(i, int) and 0 <= i < len(sources)]
            prereqs = [p for p in topic.get("prerequisites") if p in topics_by_id]

            def add(mtype, title, body, module_prereqs=()):
                nonlocal seq
                if mtype not in MODULE_TYPES:
                    mtype = "read"
                seq += 1
                modules.append({
                    "module_id": new_id("mod"),
                    "path_id": path_id,
                    "seq": seq,
                    "topic_id": tid,
                    "type": mtype,
                    "title": title[:300],
                    "body": body,
                    "prerequisites": list(module_prereqs),
                })

            # read module — intro over the topic's sources
            read_body = {
                "summary": f"Introduction to {topic['title']}.",
                "sources": topic_sources,
            }
            if templates.get("read"):
                read_body["template"] = templates["read"]
            add("read", f"Read: {topic['title']}", read_body)

            # doc modules — one per source document/web source
            for src in topic_sources:
                body = {"source": src}
                if src.get("kind") == "web_source":
                    body["instructions"] = (
                        "Open the source, extract the key claims, and note "
                        "anything that contradicts the topic intro.")
                elif templates.get("doc"):
                    body["template"] = templates["doc"]
                add("doc", f"Source: {src['title']}", body)

            # exercise + checkpoint
            ex_body = {"prompt": templates.get("exercise_prompt") or
                       f"Explain {topic['title']} in your own words, citing "
                       f"the sources you reviewed."}
            if templates.get("exercise"):
                ex_body["template"] = templates["exercise"]
            add("exercise", f"Exercise: {topic['title']}", ex_body)

            cp_body = {"kind": "checkpoint",
                       "eval_hints": ((pack or {}).get("learning") or {})
                       .get("eval_hints") or {}}
            if templates.get("checkpoint"):
                cp_body["template"] = templates["checkpoint"]
            add("checkpoint", f"Checkpoint: {topic['title']}", cp_body,
                module_prereqs=prereqs)
        return modules

    # ---------------------------------------------------------------- reads
    def get_path(self, actor: Mapping[str, Any], path_id: str,
                 *, include_progress: bool = True) -> dict[str, Any]:
        """Full path: metadata + ordered modules + per-user progress."""
        uid = actor_id(actor)
        with self.connect() as conn:
            row = self._get_path_row(conn, path_id)
            path = self._path_to_dict(row)
            if not self._can_read(path, actor):
                raise PathNotFoundError(
                    f"Learning path {path_id} was not found.")
            cur = conn.execute(
                "SELECT * FROM lc_modules WHERE path_id=? ORDER BY seq",
                (path_id,))
            modules = [self._module_to_dict(r) for r in cur.fetchall()]
            if include_progress:
                cur = conn.execute(
                    "SELECT * FROM lc_progress WHERE path_id=? AND user_id=?",
                    (path_id, uid))
                prog = {r["module_id"]: self._progress_to_dict(r)
                        for r in cur.fetchall()}
            else:
                prog = {}
        for m in modules:
            m["progress"] = prog.get(m["module_id"],
                                     {"status": "not_started"})
        path["modules"] = modules
        path["progress"] = self._summarize(modules)
        return path

    def list_paths(self, actor: Mapping[str, Any], *,
                   status: str | None = None,
                   limit: int = 100) -> list[dict[str, Any]]:
        """Paths visible to the actor (own + same-org), with progress summary."""
        uid = actor_id(actor)
        org = actor.get("org_id")
        clauses = ["(owner_id=? OR (org_id IS NOT NULL AND org_id=?))"]
        params: list[Any] = [uid, org]
        if status:
            if status not in _PATH_STATUS:
                raise ValueError(f"status must be one of {sorted(_PATH_STATUS)}")
            clauses.append("status=?")
            params.append(status)
        params.append(max(1, min(limit, 500)))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM lc_paths WHERE {' AND '.join(clauses)}"
                " ORDER BY updated_at DESC LIMIT ?", params).fetchall()
            out = []
            for r in rows:
                p = self._path_to_dict(r)
                mods = conn.execute(
                    "SELECT module_id FROM lc_modules WHERE path_id=?",
                    (p["path_id"],)).fetchall()
                done = conn.execute(
                    "SELECT COUNT(*) c FROM lc_progress WHERE path_id=? AND"
                    " user_id=? AND status='completed'",
                    (p["path_id"], uid)).fetchone()["c"]
                total = len(mods)
                p["progress"] = {"total": total, "completed": done,
                                 "percent": round(100.0 * done / total, 1)
                                 if total else 0.0}
                out.append(p)
        return out

    # -------------------------------------------------------------- progress
    def start_module(self, actor: Mapping[str, Any], path_id: str,
                     module_id: str) -> dict[str, Any]:
        return self._set_module(actor, path_id, module_id, "in_progress")

    def complete_module(self, actor: Mapping[str, Any], path_id: str,
                        module_id: str, *, score: float | None = None,
                        notes: str = "") -> dict[str, Any]:
        return self._set_module(actor, path_id, module_id, "completed",
                                score=score, notes=notes)

    def skip_module(self, actor: Mapping[str, Any], path_id: str,
                    module_id: str) -> dict[str, Any]:
        return self._set_module(actor, path_id, module_id, "skipped")

    def _set_module(self, actor, path_id, module_id, status, *,
                    score=None, notes="") -> dict[str, Any]:
        if status not in MODULE_STATUS:
            raise ValueError(f"status must be one of {sorted(MODULE_STATUS)}")
        uid = actor_id(actor)
        now = utcnow()
        with self._lock, self.connect() as conn:
            row = self._get_path_row(conn, path_id)
            path = self._path_to_dict(row)
            if not self._can_read(path, actor):
                raise PathNotFoundError(f"Learning path {path_id} was not found.")
            mod = conn.execute(
                "SELECT module_id FROM lc_modules WHERE module_id=? AND"
                " path_id=?", (module_id, path_id)).fetchone()
            if mod is None:
                raise PathNotFoundError(
                    f"Module {module_id} was not found in path {path_id}.")
            existing = conn.execute(
                "SELECT * FROM lc_progress WHERE path_id=? AND module_id=?"
                " AND user_id=?", (path_id, module_id, uid)).fetchone()
            started = (existing["started_at"] if existing else None) or now
            completed = now if status == "completed" else (
                existing["completed_at"] if existing else None)
            conn.execute(
                "INSERT INTO lc_progress (path_id, module_id, user_id,"
                " status, score, notes, started_at, completed_at,"
                " updated_at) VALUES (?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(path_id, module_id, user_id) DO UPDATE SET"
                " status=excluded.status, score=excluded.score,"
                " notes=excluded.notes, started_at=excluded.started_at,"
                " completed_at=excluded.completed_at,"
                " updated_at=excluded.updated_at",
                (path_id, module_id, uid, status, score,
                 (notes or "")[:2000], started, completed, now))
            conn.execute("UPDATE lc_paths SET updated_at=? WHERE path_id=?",
                         (now, path_id))
        return self.get_path(actor, path_id, include_progress=False) | {
            "updated_module": {"module_id": module_id, "status": status,
                               "score": score}}

    def progress(self, actor: Mapping[str, Any], path_id: str) -> dict[str, Any]:
        """Progress summary for the actor on one path."""
        path = self.get_path(actor, path_id)
        return path["progress"] | {
            "path_id": path_id,
            "title": path["title"],
            "modules": [{"module_id": m["module_id"], "seq": m["seq"],
                         "type": m["type"], "title": m["title"],
                         "status": m["progress"]["status"],
                         "score": m["progress"].get("score")}
                        for m in path["modules"]]}

    def archive(self, actor: Mapping[str, Any], path_id: str) -> dict[str, Any]:
        uid = actor_id(actor)
        now = utcnow()
        with self._lock, self.connect() as conn:
            row = self._get_path_row(conn, path_id)
            path = self._path_to_dict(row)
            if not self._can_write(path, actor):
                raise CurriculumAccessError(
                    "Actor may not modify this learning path.")
            conn.execute("UPDATE lc_paths SET status='archived', updated_at=?"
                         " WHERE path_id=?", (now, path_id))
        path["status"] = "archived"
        path["updated_at"] = now
        return path

    # ------------------------------------------------------------------ init
    def __init__(self, db_path: str | Path | None = None,
                 knowledge: Any | None = None):
        self.knowledge = knowledge
        super().__init__(db_path)

    # ------------------------------------------------------------ serializers
    @staticmethod
    def _path_to_dict(row) -> dict[str, Any]:
        d = dict(row)
        d["topic_graph"] = loads(d.pop("topic_graph_json", "[]"), [])
        d["source_manifest"] = loads(d.pop("source_manifest_json", "[]"), [])
        d["warnings"] = loads(d.pop("warnings_json", "[]"), [])
        return d

    @staticmethod
    def _module_to_dict(row) -> dict[str, Any]:
        d = dict(row)
        d["body"] = loads(d.pop("body_json", "{}"), {})
        d["prerequisites"] = loads(d.pop("prerequisites_json", "[]"), [])
        return d

    @staticmethod
    def _progress_to_dict(row) -> dict[str, Any]:
        d = dict(row)
        d["score"] = float(d["score"]) if d.get("score") is not None else None
        return d

    @staticmethod
    def _summarize(modules: list[dict]) -> dict[str, Any]:
        total = len(modules)
        done = sum(1 for m in modules
                   if m["progress"].get("status") == "completed")
        active = sum(1 for m in modules
                     if m["progress"].get("status") == "in_progress")
        return {"total": total, "completed": done, "in_progress": active,
                "percent": round(100.0 * done / total, 1) if total else 0.0,
                "by_type": {t: sum(1 for m in modules if m["type"] == t)
                            for t in sorted(MODULE_TYPES)}}


# convenience for callers that want an explicit iterable of sources
SourceIterable = Iterable[Mapping[str, Any]]
