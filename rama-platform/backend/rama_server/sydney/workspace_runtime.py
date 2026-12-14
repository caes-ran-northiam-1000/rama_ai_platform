"""Sydney workspace runtime — real Rama service bindings.

Wires the vendored workspace reference services to live Rama primitives:

- parser: ``rag.parsers.parse_file`` (sandboxed binary parsers, timeouts)
- chunking/indexing: ``rag.index.chunk_sections`` + ``KnowledgeIndex.add_chunks``
- embeddings: ``ModelManager.embed``
- generation: ``ModelManager.complete`` (shared daemon — never a personal model)
- retrieval: ``KnowledgeIndex.bm25`` / ``vector`` over project collections
- projects: ``ProjectService`` (SQLite, user-scoped)
- export/speech: vendored services (Markdown always; PDF/DOCX need renderers)
"""
from __future__ import annotations

from ..data_paths import layout_path, store_path
import asyncio
import os
import hashlib
import json
import logging
import tempfile
from pathlib import Path
from typing import Any
from collections.abc import Mapping

from ..rag.index import build_embedding_text, chunk_sections, enforce_embedding_cap, sha256_file
from .workspace.services.projects_service import ProjectService
from .workspace.export.chat_export_service import ChatExportService

try:
    from fpdf import FPDF as _FPDF
    _HAS_FPDF = True
except Exception:  # noqa: BLE001
    _HAS_FPDF = False
try:
    import docx as _docx
    _HAS_DOCX = True
except Exception:  # noqa: BLE001
    _HAS_DOCX = False


def _chat_lines(chat: Mapping[str, Any]) -> list[tuple[str, str]]:
    out = [("title", str(chat.get("title") or "Rama Chat"))]
    for m in chat.get("messages") or []:
        role = str(m.get("role") or "unknown")
        text = str(m.get("content") or m.get("text") or "")
        if text.strip():
            out.append((role, text.strip()))
    return out


def _render_chat_pdf(chat: Mapping[str, Any], output_path) -> str:
    pdf = _FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("helvetica", "B", 16)
    pdf.multi_cell(0, 9, str(chat.get("title") or "Rama Chat").encode("latin-1", "replace").decode("latin-1"))
    pdf.set_font("helvetica", "", 11)
    for role, text in _chat_lines(chat)[1:]:
        pdf.set_font("helvetica", "B", 11)
        pdf.cell(0, 7, role.capitalize().encode("latin-1", "replace").decode("latin-1"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("helvetica", "", 10)
        pdf.multi_cell(0, 5, text.encode("latin-1", "replace").decode("latin-1"))
        pdf.ln(2)
    path = str(output_path)
    pdf.output(path)
    return path


def _render_chat_docx(chat: Mapping[str, Any], output_path) -> str:
    d = _docx.Document()
    d.add_heading(str(chat.get("title") or "Rama Chat"), level=1)
    for role, text in _chat_lines(chat)[1:]:
        d.add_heading(role.capitalize(), level=2)
        for para in text.split("\n"):
            d.add_paragraph(para)
    path = str(output_path)
    d.save(path)
    return path
from .workspace.speech.speech_service import SpeechService

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
ALLOWED_EXTENSIONS = {
    ".pdf", ".md", ".markdown", ".txt", ".docx", ".epub",
    ".csv", ".json", ".jsonl",
}
_SUMMARY_STYLES = {"executive", "detailed", "sectioned", "critical"}
TREATY_DISCLAIMER = (
    "This is an analytical review of the supplied text, not legal advice. "
    "Consult a qualified professional for decisions."
)


def _sections_text(sections: list[dict]) -> str:
    parts = []
    for s in sections:
        text = str(s.get("text") or s.get("content") or "").strip()
        if text:
            heading = str(s.get("heading") or s.get("title") or "").strip()
            parts.append(f"## {heading}\n{text}" if heading else text)
    return "\n\n".join(parts)


class WorkspaceRuntime:
    def __init__(self, app_state_proxy: Any, data_root: Any,
                 flags: Mapping[str, bool] | None = None) -> None:
        self.index = app_state_proxy.index
        self.models = app_state_proxy.models
        self.accounts = app_state_proxy.accounts
        # back-reference to RamaSydneyRuntime for job-queue lookups (may be a
        # plain object in tests — getattr keeps this defensive)
        self._sydney = getattr(app_state_proxy, "_runtime", None)
        self.data_root = Path(data_root)
        self.flags = dict(flags or {})
        self.doc_dir = layout_path(self.data_root, "sydney/documents", "sydney_documents")
        self.doc_dir.mkdir(parents=True, exist_ok=True)
        self.projects = ProjectService(store_path(
            self.data_root, "sydney", "sydney_projects.sqlite3"))
        self.exporter = ChatExportService(
            pdf_renderer=_render_chat_pdf if _HAS_FPDF else None,
            docx_renderer=_render_chat_docx if _HAS_DOCX else None)
        self.speech = SpeechService()
        from .workspace.export.artifacts import ExportArtifactService
        self.artifacts = ExportArtifactService(
            self.projects,
            exports_root=layout_path(self.data_root, "sydney/exports", "sydney_exports"),
            ttl_days=float(os.environ.get("SYDNEY_EXPORT_TTL_DAYS", "7")))
        self._project_collections: dict[str, str] = {}

    # -- documents ------------------------------------------------------------

    def validate_upload(self, filename: str, size: int) -> str:
        suffix = Path(filename or "").suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise ValueError(f"unsupported file type: {suffix or '(none)'}")
        if size <= 0:
            raise ValueError("empty file")
        if size > MAX_UPLOAD_BYTES:
            raise ValueError(f"file exceeds {MAX_UPLOAD_BYTES // (1024*1024)} MB limit")
        return suffix

    def parse_upload(self, document_id: str, filename: str, content: bytes) -> dict:
        """Parse uploaded bytes via the real Rama parser pipeline."""
        from ..rag.parsers import parse_file, ParseError
        suffix = self.validate_upload(filename, len(content))
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(content)
            tmp_path = Path(tmp.name)
        try:
            kind, sections = parse_file(tmp_path, filename)
        except ParseError as exc:
            raise ValueError(str(exc)) from exc
        finally:
            tmp_path.unlink(missing_ok=True)
        text = _sections_text(sections)
        if not text.strip():
            raise ValueError(
                "no extractable text; OCR is required for scanned documents")
        parsed = {
            "document_id": document_id,
            "filename": filename,
            "kind": kind,
            "media_type": suffix,
            "text": text,
            "sha256": hashlib.sha256(content).hexdigest(),
            "size": len(content),
        }
        self._save_parsed(document_id, parsed)
        return {"document_id": document_id, "filename": filename,
                "kind": kind, "chars": len(text), "status": "parsed"}

    def _parse_file_cancellable(self, path: Path, filename: str, ctx) -> tuple:
        """``parse_file`` on a worker thread, polling ``ctx`` for cancel.

        Plain ``parse_file`` is a single blocking call; wrapping it in
        ``asyncio.to_thread`` + a poll loop lets a cooperative cancel land
        mid-parse instead of only before/after the whole parse.
        """
        from ..rag.parsers import parse_file
        if ctx is None:
            return parse_file(path, filename)

        async def _run() -> tuple:
            task = asyncio.ensure_future(
                asyncio.to_thread(parse_file, path, filename))
            while not task.done():
                ctx.raise_if_cancelled()
                await asyncio.sleep(0.05)
            return await task

        return asyncio.run(_run())

    def parse_document_path(self, document_id: str, filename: str, path,
                            user_id: str, ctx=None) -> dict:
        """Durable parse stage: parse a file on disk into ``parsed.json``.

        Same output contract as :meth:`parse_upload` but reads from a path so
        the ``sydney.parse_document`` job can run off the request thread. The
        caller (job handler) owns document status transitions.
        """
        from ..rag.parsers import ParseError
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"source file missing: {path}")
        size = p.stat().st_size
        suffix = self.validate_upload(filename, size)
        # ownership: the project document row must exist for this user
        self.projects.get_project_document(document_id, user_id)
        if ctx is not None:
            ctx.raise_if_cancelled()
            ctx.set_progress("parsing", 0.2)
        try:
            kind, sections = self._parse_file_cancellable(p, filename, ctx)
        except ParseError as exc:
            raise ValueError(str(exc)) from exc
        text = _sections_text(sections)
        if not text.strip():
            raise ValueError(
                "no extractable text; OCR is required for scanned documents")
        if ctx is not None:
            ctx.raise_if_cancelled()
            ctx.set_progress("parsed", 0.6)
        parsed = {
            "document_id": document_id,
            "filename": filename,
            "kind": kind,
            "media_type": suffix,
            "text": text,
            "sha256": sha256_file(p),
            "size": size,
        }
        self._save_parsed(document_id, parsed)
        return {"document_id": document_id, "filename": filename,
                "kind": kind, "chars": len(text), "status": "parsed"}

    def _parsed_path(self, document_id: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in document_id)
        return self.doc_dir / f"{safe}.json"

    def _save_parsed(self, document_id: str, parsed: Mapping[str, Any]) -> None:
        self._parsed_path(document_id).write_text(
            json.dumps(parsed, ensure_ascii=False), encoding="utf-8")

    def _load_parsed(self, document_id: str, user_id: str | None = None) -> dict:
        path = self._parsed_path(document_id)
        if not path.is_file():
            raise KeyError("document not found")
        data = json.loads(path.read_text(encoding="utf-8"))
        # ownership: document must belong to a project owned by the user
        if user_id is not None:
            owner = self._document_owner(document_id)
            if owner is not None and owner != user_id:
                raise KeyError("document not found")
        return data

    def _document_project(self, document_id: str) -> str | None:
        row = self.projects._connection.execute(  # noqa: SLF001
            "SELECT project_id FROM sydney_project_documents WHERE document_id=?",
            (document_id,)).fetchone()
        return row["project_id"] if row else None

    def get_notes(self, project_id: str, user_id: str) -> str:
        return self.projects.get_notes(project_id, user_id)

    def set_notes(self, project_id: str, user_id: str, notes: str,
                  actor_id: str | None = None) -> str:
        return self.projects.set_notes(
            project_id, user_id, notes, actor_id=actor_id)

    def document_chunks(self, document_id: str, user_id: str,
                        limit: int = 200) -> list[dict]:
        """Indexed chunks for a project document (knowledge index)."""
        doc = self._load_parsed(document_id, user_id)
        kdoc = doc.get("knowledge_document_id")
        if not kdoc or not self.index:
            return []
        with self.index.connect() as c:
            rows = c.execute(
                "SELECT chunk_id, ord, page, heading, substr(text,1,600) AS text,"
                " meta FROM chunks WHERE document_id=? ORDER BY ord LIMIT ?",
                (kdoc, limit)).fetchall()
        return [dict(r) for r in rows]

    def list_summaries(self, user_id: str, project_id: str | None = None,
                       document_id: str | None = None) -> list[dict]:
        return self.projects.list_summaries(user_id, project_id, document_id)

    def project_stats(self, project_id: str, user_id: str) -> dict:
        """Project dashboard stats; adds chunk_count from the knowledge index."""
        stats = self.projects.project_stats(project_id, user_id)
        if self.index is None:
            return stats
        try:
            kdoc_ids: list[str] = []
            for doc in self.projects.list_documents(project_id, user_id):
                try:
                    parsed = self._load_parsed(doc["document_id"])
                except Exception:  # noqa: BLE001 - unparsed docs have no chunks
                    continue
                kdoc = parsed.get("knowledge_document_id")
                if kdoc:
                    kdoc_ids.append(str(kdoc))
            if kdoc_ids:
                marks = ",".join("?" for _ in kdoc_ids)
                with self.index.connect() as c:
                    row = c.execute(
                        f"SELECT COUNT(*) FROM chunks WHERE document_id IN ({marks})",
                        kdoc_ids).fetchone()
                stats["chunk_count"] = int(row[0])
            else:
                stats["chunk_count"] = 0
        except Exception:  # noqa: BLE001 - stats must never break the dashboard
            log.warning("project chunk_count unavailable", exc_info=True)
        return stats

    def _document_owner(self, document_id: str) -> str | None:
        row = self.projects._connection.execute(  # noqa: SLF001 - same package
            "SELECT user_id FROM sydney_project_documents WHERE document_id=?",
            (document_id,)).fetchone()
        return row["user_id"] if row else None

    def read_document(self, document_id: str, user_id: str) -> dict:
        """Return parsed text + metadata for the document reader UI."""
        doc = self._load_parsed(document_id, user_id)
        text = doc.get("text") or ""
        elements = []
        remaining = 200_000
        for index, section in enumerate(doc.get("sections") or []):
            if remaining <= 0:
                break
            if not isinstance(section, dict):
                continue
            section_text = str(section.get("text") or "").strip()
            if not section_text:
                continue
            bounded = section_text[:remaining]
            elements.append({
                "id": f"section-{index + 1}", "type": "text",
                "page": section.get("page"), "text": bounded,
            })
            remaining -= len(bounded)
        return {
            "document_id": document_id,
            "filename": doc.get("filename"),
            "kind": doc.get("kind"),
            "chars": len(text),
            "sections": len(doc.get("sections") or []),
            "text": text[:200_000],
            "truncated": len(text) > 200_000,
            "elements": elements,
        }

    _DOC_STAGES = {
        "uploaded": ("uploaded", 0.1),
        "parsing": ("parsing", 0.3),
        "ready": ("parsed", 0.6),
        "indexed": ("indexed", 1.0),
        "failed": ("failed", 0.0),
        "deleted": ("failed", 0.0),
    }

    def _doc_job(self, document_id: str, kind: str):
        """Latest queued/running durable job for a workspace document, if any."""
        rt = self._sydney
        if rt is None or not getattr(rt, "flags", {}).get("sydney_jobs_v1"):
            return None
        try:
            jobs = rt.jobs
            if jobs is None:
                return None
            for job in jobs.store.list_jobs(kind=kind, limit=200):
                if (job.payload.get("document_id") == document_id
                        and job.status in ("queued", "running")):
                    return job
        except Exception:  # noqa: BLE001 - status must never break on jobs
            log.debug("document job lookup failed", exc_info=True)
        return None

    def document_status(self, document_id: str, user_id: str) -> dict:
        """Normalized indexing progress for one sydney project document."""
        row = self.projects.get_project_document(document_id, user_id)
        status = str(row.get("status") or "uploaded")
        stage, progress = self._DOC_STAGES.get(status, ("uploaded", 0.1))
        error = None
        job = None
        # a live durable job means indexing/parsing is in flight even though
        # the document row still says 'ready'/'parsing'
        if stage not in ("indexed",):
            job = (self._doc_job(document_id, "sydney.index_document")
                   or self._doc_job(document_id, "sydney.parse_document"))
            if job is not None and job.status in ("queued", "running"):
                stage = "indexing" if job.kind == "sydney.index_document" else "parsing"
                progress = job.progress if job.progress is not None else 0.5
        kdoc = row.get("knowledge_document_id")
        if not kdoc:
            try:
                parsed = self._load_parsed(document_id, user_id)
                kdoc = parsed.get("knowledge_document_id")
            except Exception:  # noqa: BLE001
                kdoc = None
        # a parsed doc with indexed chunks is effectively indexed even if the
        # status column still says 'ready' (pre-mark_document_indexed rows)
        if stage == "parsed" and kdoc and self.index is not None:
            try:
                with self.index.connect() as c:
                    n = c.execute(
                        "SELECT COUNT(*) FROM chunks WHERE document_id=?",
                        (kdoc,)).fetchone()[0]
                if n:
                    stage, progress = "indexed", 1.0
            except Exception:  # noqa: BLE001
                pass
        if status == "deleted":
            error = "document deleted"
        elif status == "failed":
            error = "document processing failed"
        return {"document_id": document_id, "status": status, "stage": stage,
                "progress": progress, "error": error,
                "knowledge_document_id": kdoc,
                "version": int(row.get("version") or 1),
                "job": job.as_dict() if job is not None else None}

    # -- generation -----------------------------------------------------------

    async def _generate(self, prompt: str, max_tokens: int = 1200) -> str:
        from ..llm.base import ChatMessage, GenParams
        params = GenParams(temperature=0.3, max_new_tokens=max_tokens)
        return await self.models.complete(
            [ChatMessage("user", prompt)], params)

    async def _summarize_text(self, filename: str, text: str, style: str,
                              max_words: int, ctx=None) -> tuple[str, int]:
        """Shared summarize prompt logic; returns (summary, section_count)."""
        sections = [text[i:i + 12000] for i in range(0, len(text), 12000)] or [""]
        parts = []
        for i, chunk in enumerate(sections[:8], start=1):
            if ctx is not None:
                ctx.raise_if_cancelled()
                ctx.set_progress("summarizing", round(i / max(len(sections[:8]), 1), 3))
            prompt = (
                f"Summarize section {i} of the document '{filename}' "
                f"({style} style, ~{max_words} words total budget).\n"
                "Identify purpose, central claims, key evidence, definitions, "
                "limitations, unresolved questions. Do not invent facts.\n\n"
                f"TEXT:\n{chunk}")
            parts.append(await self._generate(prompt, max_tokens=900))
        summary = "\n\n".join(parts) if len(parts) > 1 else parts[0]
        return summary, len(parts)

    def summarize(self, document_id: str, user_id: str, style: str,
                  max_words: int, ctx=None,
                  actor_id: str | None = None) -> dict:
        if style not in _SUMMARY_STYLES:
            raise ValueError("unsupported summary style")
        doc = self._load_parsed(document_id, user_id)
        summary, n_sections = asyncio.run(
            self._summarize_text(doc["filename"], doc["text"], style, max_words,
                                 ctx=ctx))
        proj = self._document_project(document_id)
        if proj:
            self.projects.save_summary(document_id, proj, user_id,
                                       "summary", summary, style,
                                       actor_id=actor_id)
        return {"document_id": document_id, "style": style,
                "summary": summary, "sections": n_sections,
                "disclaimer": "Machine-generated summary; verify against the source."}

    async def _treaty_text(self, filename: str, text: str) -> str:
        """Shared treaty-analysis prompt logic."""
        prompt = (
            "Analyze the following legal or policy document.\n"
            "Identify, where present:\n"
            "- Title, parties, effective dates, and duration\n"
            "- Definitions\n"
            "- Rights and obligations\n"
            "- Decision-making and amendment procedures\n"
            "- Dispute-resolution mechanisms\n"
            "- Exceptions, reservations, and termination provisions\n"
            "- Potential ambiguities, conflicts, and gaps\n"
            "- Questions requiring legal or domain-specific review\n\n"
            "Cite clause/article/section/page references only when present in "
            "the supplied text. Do not provide legal advice.\n\n"
            f"DOCUMENT TEXT:\n{text[:48000]}")
        return await self._generate(prompt, max_tokens=2000)

    def analyze_treaty(self, document_id: str, user_id: str) -> dict:
        doc = self._load_parsed(document_id, user_id)
        analysis = asyncio.run(self._treaty_text(doc["filename"], doc["text"]))
        proj = self._document_project(document_id)
        if proj:
            self.projects.save_summary(document_id, proj, user_id,
                                       "treaty_analysis", analysis)
        return {"document_id": document_id, "analysis": analysis,
                "disclaimer": TREATY_DISCLAIMER}

    # -- library (knowledge-store) documents ----------------------------------

    def _library_document_text(self, document_id: str, user_id: str) -> tuple[dict, str]:
        """Resolve a knowledge-store document to (doc_row, extracted text).

        Ownership mirrors /api/knowledge: personal collections are visible only
        to their owner; global collections (owner_id NULL) are readable by all.
        Raises KeyError for missing/foreign docs (404 semantics).
        """
        if self.index is None:
            raise KeyError("knowledge index unavailable")
        kdoc = self.index.get_document(document_id)
        if not kdoc:
            raise KeyError("document not found")
        col = self.index.get_collection(kdoc["collection_id"])
        owner = col.get("owner_id") if col else None
        if owner is not None and owner != user_id:
            raise KeyError("document not found")
        with self.index.connect() as c:
            rows = c.execute(
                "SELECT text FROM chunks WHERE document_id=? ORDER BY ord",
                (document_id,)).fetchall()
        text = "\n\n".join(str(r["text"]) for r in rows).strip()
        if not text:
            raise KeyError("document has no extracted text")
        return kdoc, text[:200_000]

    def library_summarize(self, document_id: str, user_id: str,
                          style: str, max_words: int) -> dict:
        if style not in _SUMMARY_STYLES:
            raise ValueError("unsupported summary style")
        kdoc, text = self._library_document_text(document_id, user_id)
        summary, n_sections = asyncio.run(
            self._summarize_text(kdoc.get("name") or document_id, text,
                                 style, max_words))
        return {"document_id": document_id, "name": kdoc.get("name"),
                "style": style, "summary": summary, "sections": n_sections,
                "disclaimer": "Machine-generated summary; verify against the source."}

    def library_treaty_analysis(self, document_id: str, user_id: str) -> dict:
        kdoc, text = self._library_document_text(document_id, user_id)
        analysis = asyncio.run(
            self._treaty_text(kdoc.get("name") or document_id, text))
        return {"document_id": document_id, "name": kdoc.get("name"),
                "analysis": analysis, "disclaimer": TREATY_DISCLAIMER}

    # -- project Q&A -----------------------------------------------------------

    def _project_collection(self, project_id: str, user_id: str) -> str | None:
        """Lazily create a per-project knowledge collection."""
        key = f"{user_id}:{project_id}"
        if key in self._project_collections:
            return self._project_collections[key]
        for col in self.index.visible_collections(user_id):
            if col.get("name") == f"project:{project_id}":
                self._project_collections[key] = col["collection_id"]
                return col["collection_id"]
        col = self.index.create_collection(
            f"project:{project_id}", user_id,
            f"Sydney project documents for {project_id}")
        self._project_collections[key] = col["collection_id"]
        return col["collection_id"]

    _INDEX_EMBED_BATCH = 128

    async def _embed_chunks(self, texts: list[str], ctx=None) -> list[list[float]]:
        """Embed chunk texts in batches with cancel checks + progress."""
        out: list[list[float]] = []
        total = len(texts)
        for i in range(0, total, self._INDEX_EMBED_BATCH):
            if ctx is not None:
                ctx.raise_if_cancelled()
            part = texts[i:i + self._INDEX_EMBED_BATCH]
            vecs = await self.models.embed(part)
            if not vecs or len(vecs) != len(part):
                raise RuntimeError("embedding backend failed")
            out.extend(vecs)
            if ctx is not None:
                ctx.set_progress(
                    "embedding",
                    round(0.3 + 0.5 * min(i + self._INDEX_EMBED_BATCH, total)
                          / max(total, 1), 3))
        return out

    def index_document_chunks(self, document_id: str, user_id: str,
                              project_id: str, ctx=None,
                              actor_id: str | None = None) -> dict:
        """Chunk + embed a parsed document into its project collection."""
        doc = self._load_parsed(document_id, user_id)
        cid = self._project_collection(project_id, user_id)
        # chunks FK-reference the knowledge `documents` table — create/reuse
        # a knowledge document row for this sydney document.
        kdoc_id = doc.get("knowledge_document_id")
        if not kdoc_id:
            try:
                row = self.index.create_document(
                    cid, doc.get("filename") or document_id,
                    doc.get("kind") or "text",
                    doc.get("sha256") or hashlib.sha256(
                        doc["text"].encode()).hexdigest(),
                    int(doc.get("size") or len(doc["text"])), user_id)
                kdoc_id = row["document_id"]
            except ValueError:
                with self.index.connect() as c:
                    existing = c.execute(
                        "SELECT document_id FROM documents WHERE collection_id=? "
                        "AND sha256=? AND status='ready'",
                        (cid, doc.get("sha256") or "")).fetchone()
                if existing is None:
                    raise
                kdoc_id = existing["document_id"]
            doc["knowledge_document_id"] = kdoc_id
            self._save_parsed(document_id, doc)
        kind = doc.get("kind") or "text"
        sections = [{"heading": "", "text": doc["text"][i:i + 6000]}
                    for i in range(0, len(doc["text"]), 6000)]
        chunks = enforce_embedding_cap(chunk_sections(sections))
        if not chunks:
            raise ValueError("document produced no indexable chunks")
        if ctx is not None:
            ctx.set_progress("chunked", 0.3)
        vecs = None
        try:
            texts = [build_embedding_text(c) for c in chunks]
            vecs = asyncio.run(self._embed_chunks(texts, ctx=ctx))
        except Exception:  # noqa: BLE001 - lexical-only fallback is acceptable
            if ctx is not None and getattr(ctx, "is_cancelled", lambda: False)():
                raise  # cancellation is not an embedding failure
            log.warning("project document embedding failed; indexing lexically")
        if ctx is not None:
            ctx.raise_if_cancelled()
            ctx.set_progress("indexing", 0.9)
        model = ""
        if vecs:
            try:
                model = str(self.models.status().get("embedding_model") or "default")
            except Exception:  # noqa: BLE001
                model = "default"
        n = self.index.add_chunks(kdoc_id, cid, chunks, len(sections),
                                  vecs, model or None)
        try:
            self.projects.mark_document_indexed(
                document_id, user_id, kdoc_id, actor_id=actor_id)
        except Exception:  # noqa: BLE001 - index succeeded; status is best-effort
            log.warning("could not mark sydney document indexed", exc_info=True)
        if ctx is not None:
            ctx.set_progress("indexed", 1.0)
        return {"document_id": document_id, "knowledge_document_id": kdoc_id,
                "chunks": n, "collection_id": cid, "embedded": bool(vecs)}

    def _referenced_collections(self, project_id: str, user_id: str) -> list[str]:
        """Knowledge collections referenced by the project that the user can read."""
        if not self.flags.get("sydney_project_refs_v1") or self.index is None:
            return []
        try:
            refs = self.projects.list_collection_refs(project_id, user_id)
        except KeyError:
            return []
        if not refs:
            return []
        visible = {c["collection_id"]
                   for c in self.index.visible_collections(user_id)}
        return [cid for cid in refs if cid in visible]

    def _conflict_pin_kdoc(self, project_id: str, user_id: str) -> str | None:
        """Knowledge document id of the project's pinned conflict source."""
        if not self.flags.get("sydney_conflict_pins_v1"):
            return None
        try:
            pin = self.projects.get_conflict_pin(project_id, user_id)
        except KeyError:
            return None
        if not pin:
            return None
        try:
            parsed = self._load_parsed(pin, user_id)
        except Exception:  # noqa: BLE001
            return None
        return parsed.get("knowledge_document_id")

    def _freshness_for_kdoc(self, knowledge_document_id: str) -> dict | None:
        """Version/hash/staleness for a sydney document backing a knowledge doc."""
        if not self.flags.get("sydney_doc_freshness_v1") or self.index is None:
            return None
        try:
            sdoc = self.projects.document_by_knowledge_id(knowledge_document_id)
        except Exception:  # noqa: BLE001
            return None
        if not sdoc:
            return None
        stale = False
        try:
            kdoc = self.index.get_document(knowledge_document_id)
            parsed_path = self._parsed_path(sdoc["document_id"])
            if kdoc and parsed_path.is_file():
                stale = parsed_path.stat().st_mtime > float(kdoc.get("created_at") or 0)
        except Exception:  # noqa: BLE001
            pass
        return {"document_id": sdoc["document_id"],
                "version": int(sdoc.get("version") or 1),
                "sha256": sdoc.get("sha256"),
                "status": sdoc.get("status"),
                "stale": bool(stale)}

    def ask(self, project_id: str, user_id: str, question: str,
            document_ids: list[str] | None = None,
            conversation_context: str = "") -> dict:
        cid = self._project_collection(project_id, user_id)
        scope = [c for c in [cid, *self._referenced_collections(project_id, user_id)] if c]
        # scope retrieval to project + referenced collections
        recs = self.index.bm25(question, scope, limit=12) if scope else []
        pinned_kdoc = self._conflict_pin_kdoc(project_id, user_id)
        if not recs:
            # fall back to parsed document text for small libraries
            docs = []
            for did in (document_ids or []):
                try:
                    docs.append(self._load_parsed(did, user_id))
                except Exception:  # noqa: BLE001
                    continue
            if not docs:
                return {"answer": "No indexed project documents matched.",
                        "sources": [], "grounded": False}
            context = "\n\n".join(
                f"[{d['document_id']}] {d['filename']}:\n{d['text'][:8000]}"
                for d in docs[:4])
            sources = [{"id": d["document_id"], "name": d["filename"]}
                       for d in docs[:4]]
        else:
            context = "\n\n".join(
                f"[{r.get('record_id') or r.get('chunk_id')}] "
                f"{r.get('document_name','')}: {r.get('text','')[:1500]}"
                for r in recs[:10])
            sources = []
            for r in recs[:10]:
                src = {"id": r.get("record_id") or r.get("chunk_id"),
                       "name": r.get("document_name", ""),
                       "page": r.get("page"), "heading": r.get("heading")}
                kdoc_id = r.get("document_id")
                if pinned_kdoc and kdoc_id == pinned_kdoc:
                    src["pinned"] = True
                fresh = self._freshness_for_kdoc(str(kdoc_id)) if kdoc_id else None
                if fresh:
                    src["freshness"] = fresh
                sources.append(src)
        prompt = (
            "Answer the question using ONLY the supplied project documents. "
            "Cite source IDs in brackets like [src_id]. If the documents do not "
            "answer it, say so.\n\n"
            + (f"CONTEXT:\n{conversation_context[:4000]}\n\n" if conversation_context else "")
            + f"DOCUMENTS:\n{context}\n\nQUESTION: {question}")
        if self.flags.get("sydney_project_instructions_v1"):
            try:
                instructions = self.projects.get_instructions(project_id, user_id)
            except KeyError:
                instructions = ""
            if instructions.strip():
                prompt = ("PROJECT INSTRUCTIONS (follow these unless they conflict "
                          "with the grounding rules):\n" + instructions.strip()
                          + "\n\n" + prompt)
        answer = asyncio.run(self._generate(prompt, max_tokens=1500))
        out = {"answer": answer, "sources": sources, "grounded": bool(sources)}
        if self.flags.get("sydney_conflict_pins_v1"):
            try:
                out["conflict_pin"] = self.projects.get_conflict_pin(project_id, user_id)
            except KeyError:
                out["conflict_pin"] = None
        return out

    # -- export / speech -------------------------------------------------------

    def export_chat(self, chat: Mapping[str, Any], fmt: str,
                    output_dir: Path) -> dict:
        output_dir.mkdir(parents=True, exist_ok=True)
        title = "".join(c if c.isalnum() or c in "-_" else "_"
                        for c in str(chat.get("title") or "chat"))[:60]
        if fmt == "md":
            path = self.exporter.export_chat_markdown(chat, output_dir / f"{title}.md")
        elif fmt in {"pdf", "docx"}:
            renderer = (self.exporter.pdf_renderer if fmt == "pdf"
                        else self.exporter.docx_renderer)
            if renderer is None:
                raise ValueError(
                    f"{fmt.upper()} export unavailable: no renderer configured; "
                    "use Markdown export")
            path = (self.exporter.export_chat_pdf(chat, output_dir / f"{title}.{fmt}")
                    if fmt == "pdf" else
                    self.exporter.export_chat_docx(chat, output_dir / f"{title}.{fmt}"))
        else:
            raise ValueError("unsupported export format")
        name = Path(path).name
        return {"format": fmt, "path": str(path), "bytes": path.stat().st_size,
                "name": name,
                "url": f"/api/sydney/workspace/exports/{name}"}

    def list_exports(self, user_id: str) -> list[dict]:
        d = layout_path(self.data_root, "sydney/exports", "sydney_exports") / user_id
        if not d.is_dir():
            return []
        return [{"name": f.name, "bytes": f.stat().st_size,
                 "modified": f.stat().st_mtime}
                for f in sorted(d.iterdir(), key=lambda x: -x.stat().st_mtime)[:100]]

    def export_project_zip(self, project_id: str, user_id: str,
                           load_chat) -> tuple[bytes, str]:
        """Project export: manifest + chat markdowns + doc metadata. ZIP bytes."""
        project = self.projects.get_project(project_id, user_id)
        chats = []
        for cid in self.projects.list_chats(project_id, user_id):
            try:
                chats.append(load_chat(cid))
            except Exception:  # noqa: BLE001 - skip unreadable chats
                continue
        docs = self.projects.list_documents(project_id, user_id)
        out_dir = layout_path(self.data_root, "sydney/exports", "sydney_exports") / user_id
        out_dir.mkdir(parents=True, exist_ok=True)
        zpath = out_dir / f"project_{project_id[:8]}.zip"
        self.exporter.export_project_zip(project.as_dict(), chats,
                                         [{k: v for k, v in d.items() if k != "metadata"}
                                          | {"metadata": d.get("metadata", {})}
                                          for d in docs], zpath)
        try:
            self.artifacts.register_artifact(
                user_id, zpath.name, "zip", zpath,
                bytes=zpath.stat().st_size)
        except Exception:  # noqa: BLE001 - artifact tracking must not break export
            pass
        return zpath.read_bytes(), zpath.name

    def read_aloud_plan(self, text: str, rate: float = 1.0) -> dict:
        plan = self.speech.plan_read_aloud(text, rate=rate)
        return plan.as_dict()

    def dictation_supported(self, user_agent: str) -> bool:
        return self.speech.dictation_supported(user_agent)
