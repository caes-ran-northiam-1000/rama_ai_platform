"""Canonical content documents — RG-00 Plan 11 (RG-E/RG-H foundation).

Durable, owner-scoped store for ordered ``ContentBlock`` documents —
the same canonical representation the chat stream produces and the
shared renderer consumes. One document = one ordered block sequence +
metadata; every save is a new immutable revision so history survives.

Domain ownership: THIS service owns content documents only. It does
not own conversations, sources, research reports or project files —
those keep their existing owners. A document may *reference* a project
(scope) or producing conversation/mission via metadata, never copy
their state.

Authz is enforced by the router (owner-or-project via ProjectService);
the service stores ``owner_user_id`` (personal scope) or
``project_id`` + ``scope_user_id`` (project scope, mirroring the
mission service convention) and never trusts client-supplied identity.
"""
from __future__ import annotations

from ...data_paths import store_path
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from .protocol import (MAX_BLOCKS, ContentBlock, ContentValidationError)

SCHEMA_VERSION = "v5.content/1"
MAX_DOCUMENT_BLOCKS = MAX_BLOCKS
MAX_TITLE = 300

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v5_content_documents (
    document_id   TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    scope_type    TEXT NOT NULL DEFAULT 'personal',
    owner_user_id TEXT,
    project_id    TEXT,
    scope_user_id TEXT,
    revision      INTEGER NOT NULL DEFAULT 1,
    schema_version TEXT NOT NULL,
    blocks_json   TEXT NOT NULL,
    meta_json     TEXT NOT NULL DEFAULT '{}',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v5cd_owner
    ON v5_content_documents(owner_user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_v5cd_project
    ON v5_content_documents(project_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS v5_content_revisions (
    document_id   TEXT NOT NULL,
    revision      INTEGER NOT NULL,
    title         TEXT NOT NULL,
    blocks_json   TEXT NOT NULL,
    meta_json     TEXT NOT NULL DEFAULT '{}',
    saved_at      REAL NOT NULL,
    PRIMARY KEY (document_id, revision)
);
CREATE INDEX IF NOT EXISTS idx_v5cr_doc
    ON v5_content_revisions(document_id, revision DESC);
"""


def _utcnow() -> float:
    return time.time()


def validate_blocks(raw: Iterable[Mapping[str, Any]] | None
                    ) -> list[ContentBlock]:
    """Validate + normalize a client-supplied block list.

    Each entry must deserialize through ``ContentBlock.from_dict`` —
    unknown types degrade to ``unknown`` (never crash), oversized text
    truncates with ``truncated=True``. Rejects non-list input and lists
    beyond ``MAX_DOCUMENT_BLOCKS``.
    """
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ContentValidationError("blocks must be a list")
    if len(raw) > MAX_DOCUMENT_BLOCKS:
        raise ContentValidationError(
            f"too many blocks (max {MAX_DOCUMENT_BLOCKS})")
    out: list[ContentBlock] = []
    for i, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise ContentValidationError(f"block {i} must be an object")
        try:
            out.append(ContentBlock.from_dict(item))
        except Exception as exc:  # noqa: BLE001
            raise ContentValidationError(
                f"block {i} invalid: {exc}") from exc
    return out


class ContentDocumentService:
    """SQLite-backed canonical document store (one file per data_root)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.path), timeout=5.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA journal_mode=WAL")
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------ helpers

    @staticmethod
    def _row_doc(r: sqlite3.Row, *, with_blocks: bool = True) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "document_id": r["document_id"],
            "title": r["title"],
            "scope_type": r["scope_type"],
            "project_id": r["project_id"],
            "revision": r["revision"],
            "schema_version": r["schema_version"],
            "meta": json.loads(r["meta_json"] or "{}"),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "block_count": 0,
        }
        if with_blocks:
            try:
                blocks = json.loads(r["blocks_json"] or "[]")
            except Exception:  # noqa: BLE001
                blocks = []
            doc["blocks"] = blocks
            doc["block_count"] = len(blocks)
        else:
            try:
                doc["block_count"] = len(json.loads(r["blocks_json"] or "[]"))
            except Exception:  # noqa: BLE001
                doc["block_count"] = 0
        return doc

    # -------------------------------------------------------------- CRUD

    def create(self, *, title: str, blocks: list[ContentBlock],
               owner_user_id: str | None = None,
               project_id: str | None = None,
               scope_user_id: str | None = None,
               meta: Mapping[str, Any] | None = None,
               document_id: str | None = None) -> dict[str, Any]:
        """Create a document. Exactly one scope: personal (owner) or
        project (project_id + scope_user_id = project owner/scope id)."""
        title = (title or "").strip()[:MAX_TITLE] or "Untitled"
        if project_id:
            scope_type = "project"
            if not scope_user_id:
                raise ValueError("project documents require scope_user_id")
        else:
            scope_type = "personal"
            if not owner_user_id:
                raise ValueError("personal documents require owner_user_id")
            project_id = None
        did = document_id or f"doc-{uuid.uuid4().hex[:12]}"
        now = _utcnow()
        blocks_json = json.dumps([b.to_dict() for b in blocks],
                                 ensure_ascii=False)
        meta_json = json.dumps(dict(meta or {}), ensure_ascii=False,
                               default=str)
        with self._lock:
            self._conn.execute(
                "INSERT INTO v5_content_documents (document_id, title,"
                " scope_type, owner_user_id, project_id, scope_user_id,"
                " revision, schema_version, blocks_json, meta_json,"
                " created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (did, title, scope_type, owner_user_id, project_id,
                 scope_user_id, 1, SCHEMA_VERSION, blocks_json, meta_json,
                 now, now))
            self._conn.commit()
        return self.get(did, include_blocks=True)

    def get(self, document_id: str, *,
            include_blocks: bool = True) -> dict[str, Any]:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM v5_content_documents WHERE document_id=?",
                (document_id,)).fetchone()
        if r is None:
            raise KeyError(document_id)
        return self._row_doc(r, with_blocks=include_blocks)

    def save(self, document_id: str, *, title: str | None = None,
             blocks: list[ContentBlock] | None = None,
             meta: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Save a new revision. ``blocks=None`` keeps existing blocks;
        ``meta`` merges into existing metadata."""
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM v5_content_documents WHERE document_id=?",
                (document_id,)).fetchone()
            if r is None:
                raise KeyError(document_id)
            new_title = (title or "").strip()[:MAX_TITLE] \
                if title is not None else r["title"]
            blocks_json = None
            if blocks is not None:
                blocks_json = json.dumps([b.to_dict() for b in blocks],
                                         ensure_ascii=False)
            merged_meta = json.loads(r["meta_json"] or "{}")
            if meta:
                merged_meta.update(dict(meta))
            # snapshot the CURRENT state as a revision row before overwrite
            self._conn.execute(
                "INSERT OR REPLACE INTO v5_content_revisions"
                " (document_id, revision, title, blocks_json, meta_json,"
                " saved_at) VALUES (?,?,?,?,?,?)",
                (document_id, r["revision"], r["title"], r["blocks_json"],
                 r["meta_json"], _utcnow()))
            self._conn.execute(
                "UPDATE v5_content_documents SET title=?,"
                " blocks_json=COALESCE(?, blocks_json),"
                " meta_json=?, revision=revision+1, updated_at=?"
                " WHERE document_id=?",
                (new_title, blocks_json,
                 json.dumps(merged_meta, ensure_ascii=False, default=str),
                 _utcnow(), document_id))
            self._conn.commit()
        return self.get(document_id, include_blocks=True)

    def list_documents(self, *, owner_user_id: str | None = None,
                       project_ids: Iterable[str] | None = None,
                       include_all: bool = False,
                       project_id: str | None = None,
                       limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """Authorized listing — same semantics as mission listing:
        personal docs by ``owner_user_id``; project docs restricted to
        the caller-supplied authorized ``project_ids`` set."""
        limit = max(1, min(int(limit or 50), 200))
        offset = max(0, int(offset or 0))
        where: list[str] = []
        args: list[Any] = []
        if not include_all:
            conds = []
            if owner_user_id:
                conds.append(
                    "(scope_type='personal' AND owner_user_id=?)")
                args.append(owner_user_id)
            ids = [str(x) for x in (project_ids or [])]
            if ids:
                marks = ",".join("?" for _ in ids)
                conds.append(f"(scope_type='project' AND project_id IN ({marks}))")
                args.extend(ids)
            if not conds:
                return {"items": [], "has_more": False}
            where.append("(" + " OR ".join(conds) + ")")
        if project_id:
            where.append("project_id = ?")
            args.append(str(project_id))
        sql = "SELECT * FROM v5_content_documents"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY updated_at DESC, document_id DESC"
        # bounded scan — same fetchmany pattern as mission listing;
        # document sets are small but stay bounded anyway
        batch = 200
        rows: list[sqlite3.Row] = []
        cur = self._conn.execute(sql, args)
        while len(rows) < offset + limit + 1:
            chunk = cur.fetchmany(batch)
            if not chunk:
                break
            rows.extend(chunk)
        page = rows[offset:offset + limit]
        has_more = len(rows) > offset + limit
        with self._lock:
            pass
        items = [self._row_doc(r, with_blocks=False) for r in page]
        return {"items": items, "has_more": has_more,
                "next_offset": offset + limit if has_more else None}

    def list_revisions(self, document_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT revision, title, saved_at FROM v5_content_revisions"
                " WHERE document_id=? ORDER BY revision DESC",
                (document_id,)).fetchall()
        return [{"revision": r["revision"], "title": r["title"],
                 "saved_at": r["saved_at"]} for r in rows]

    def get_revision(self, document_id: str,
                     revision: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM v5_content_revisions"
                " WHERE document_id=? AND revision=?",
                (document_id, revision)).fetchone()
            current = self._conn.execute(
                "SELECT * FROM v5_content_documents WHERE document_id=?",
                (document_id,)).fetchone()
        if row is None or current is None:
            return None
        blocks = json.loads(row["blocks_json"] or "[]")
        return {
            "document_id": document_id,
            "title": row["title"],
            "scope_type": current["scope_type"],
            "project_id": current["project_id"],
            "revision": row["revision"],
            "schema_version": current["schema_version"],
            "meta": json.loads(row["meta_json"] or "{}"),
            "created_at": current["created_at"],
            "updated_at": row["saved_at"],
            "block_count": len(blocks),
            "blocks": blocks,
        }

    def restore(self, document_id: str, revision: int) -> dict[str, Any]:
        """Restore a past revision as a NEW revision (history preserved)."""
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM v5_content_revisions"
                " WHERE document_id=? AND revision=?",
                (document_id, revision)).fetchone()
            if r is None:
                raise KeyError(f"{document_id}@{revision}")
            cur = self._conn.execute(
                "SELECT revision FROM v5_content_documents"
                " WHERE document_id=?", (document_id,)).fetchone()
            new_rev = (cur["revision"] if cur else 0) + 1
            self._conn.execute(
                "UPDATE v5_content_documents SET title=?, blocks_json=?,"
                " meta_json=?, revision=?, updated_at=? WHERE document_id=?",
                (r["title"], r["blocks_json"], r["meta_json"], new_rev,
                 _utcnow(), document_id))
            self._conn.execute(
                "INSERT OR REPLACE INTO v5_content_revisions"
                " (document_id, revision, title, blocks_json, meta_json,"
                " saved_at) VALUES (?,?,?,?,?,?)",
                (document_id, new_rev, r["title"], r["blocks_json"],
                 r["meta_json"], _utcnow()))
            self._conn.commit()
        return self.get(document_id, include_blocks=True)

    def delete(self, document_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM v5_content_documents WHERE document_id=?",
                (document_id,))
            self._conn.commit()
            return cur.rowcount > 0


# ---------------------------------------------------------------------------
# export — canonical blocks -> markdown / html / plain text
# ---------------------------------------------------------------------------

def _esc(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _block_markdown(b: Mapping[str, Any]) -> str:
    t = str(b.get("type") or "markdown")
    text = str(b.get("text") or "")
    data = b.get("data") or {}
    if t == "table":
        cols = data.get("columns") or []
        rows = data.get("rows") or []
        if not cols and rows:
            cols = rows[0]
            rows = rows[1:]
        if cols:
            out = ["| " + " | ".join(str(c) for c in cols) + " |",
                   "|" + "---|" * len(cols)]
            for r in rows:
                cells = r if isinstance(r, list) else [r]
                out.append("| " + " | ".join(str(c) for c in cells) + " |")
            return "\n".join(out)
        return text
    if t == "code":
        lang = str(data.get("lang") or "")
        return f"```{lang}\n{text}\n```"
    if t in ("mermaid", "chart", "math", "ascii", "diff"):
        return f"```{t}\n{text}\n```"
    return text


def _block_html(b: Mapping[str, Any]) -> str:
    t = str(b.get("type") or "markdown")
    text = str(b.get("text") or "")
    data = b.get("data") or {}
    if t == "table":
        cols = data.get("columns") or []
        rows = data.get("rows") or []
        if not cols and rows:
            cols = rows[0]
            rows = rows[1:]
        head = "".join(f"<th>{_esc(str(c))}</th>" for c in cols)
        body = "".join(
            "<tr>" + "".join(
                f"<td>{_esc(str(c))}</td>"
                for c in (r if isinstance(r, list) else [r])) + "</tr>"
            for r in rows)
        return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
    if t in ("code", "mermaid", "chart", "math", "ascii", "diff"):
        cls = f' class="lang-{_esc(str(data.get("lang") or t))}"'
        return f"<pre><code{cls}>{_esc(text)}</code></pre>"
    if t == "image":
        src = str(data.get("src") or data.get("url") or "")
        alt = _esc(str(data.get("alt") or data.get("caption") or "image"))
        if src:
            return f'<figure><img src="{_esc(src)}" alt="{alt}"/></figure>'
    if t == "divider":
        return "<hr/>"
    # markdown-family: escape is wrong for real markdown; emit as <pre>
    # only for non-markdown text blocks — markdown text is emitted raw
    # into an HTML fragment the caller should treat as trusted-source
    # content (documents are user-owned, not model output).
    if t in ("markdown", "heading", "paragraph", "callout", "list",
             "footnote", "citation", "sources", "warning"):
        return f"<div class='rb-md'>{text}</div>"
    return f"<pre>{_esc(text)}</pre>" if text else ""


def export_document(doc: Mapping[str, Any], fmt: str) -> tuple[bytes, str]:
    """Render a document dict to ``(bytes, media_type)``.

    Formats: ``markdown`` | ``html`` | ``text``. Blocks render in order;
    unknown/unsupported types fall back to their text. HTML output is a
    standalone fragment — the caller wraps it.
    """
    fmt = (fmt or "markdown").lower()
    blocks = doc.get("blocks") or []
    title = str(doc.get("title") or "Untitled")
    if fmt == "markdown":
        parts = [f"# {title}", ""]
        parts += [_block_markdown(b) for b in blocks]
        return ("\n\n".join(p for p in parts if p) + "\n").encode(), \
            "text/markdown; charset=utf-8"
    if fmt == "html":
        body = "\n".join(_block_html(b) for b in blocks)
        html = ("<!doctype html><html><head><meta charset='utf-8'>"
                f"<title>{_esc(title)}</title></head><body>"
                f"<h1>{_esc(title)}</h1>{body}</body></html>")
        return html.encode(), "text/html; charset=utf-8"
    if fmt == "text":
        parts = [title, ""]
        parts += [str(b.get("text") or "") for b in blocks]
        return ("\n\n".join(p for p in parts if p) + "\n").encode(), \
            "text/plain; charset=utf-8"
    if fmt in ("pdf", "docx", "xlsx"):
        return _export_rich(doc, fmt)
    raise ValueError(f"unsupported export format: {fmt}")


# ---------------------------------------------------------------------------
# RG-H — production exports: PDF / DOCX / XLSX from canonical blocks.
# Deps already installed: fpdf2, python-docx, openpyxl.
# ---------------------------------------------------------------------------

def _blocks_of(doc: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [b for b in (doc.get("blocks") or []) if isinstance(b, Mapping)]


def _table_parts(b: Mapping[str, Any]) -> tuple[list[str], list[list]]:
    data = b.get("data") or {}
    cols = [str(c) for c in (data.get("columns") or [])]
    rows = data.get("rows") or []
    norm = [list(r) if isinstance(r, (list, tuple)) else [r] for r in rows]
    if not cols and norm:
        cols, norm = [str(c) for c in norm[0]], norm[1:]
    return cols, norm


def _excel_safe_chunks(value: Any, limit: int = 32_767) -> list[str]:
    """Split text at Excel's per-cell limit without dropping any content."""
    text = str(value if value is not None else "")
    if not text:
        return [""]
    return [text[i:i + limit] for i in range(0, len(text), limit)]


def _excel_rows(cells: list[Any], width: int) -> list[list[str]]:
    """Represent overlong table cells on continuation rows losslessly."""
    chunks = [_excel_safe_chunks(c) for c in cells[:width]]
    chunks.extend([ [""] for _ in range(width - len(chunks)) ])
    height = max((len(c) for c in chunks), default=1)
    return [[chunks[col][row] if row < len(chunks[col]) else ""
             for col in range(width)] for row in range(height)]


def _export_pdf(doc: Mapping[str, Any]) -> tuple[bytes, str]:
    import io
    from pathlib import Path
    from xml.sax.saxutils import escape
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (LongTable, Paragraph,
                                    SimpleDocTemplate, Spacer, TableStyle)

    font_name = "RamaNotoSansDevanagari"
    if font_name not in pdfmetrics.getRegisteredFontNames():
        font_path = (Path(__file__).resolve().parents[2] /
                     "assets" / "fonts" /
                     "NotoSansDevanagari.ttf")
        pdfmetrics.registerFont(TTFont(font_name, str(font_path), shapable=True))
        pdfmetrics.registerFontFamily(font_name, normal=font_name,
                                      bold=font_name, italic=font_name,
                                      boldItalic=font_name)

    buffer = io.BytesIO()
    story = []
    styles = getSampleStyleSheet()
    body = ParagraphStyle("RamaBody", parent=styles["BodyText"],
                          fontName=font_name, fontSize=9, leading=12,
                          spaceAfter=5, wordWrap="CJK", shaping=1)
    heading = ParagraphStyle("RamaHeading", parent=styles["Heading2"],
                             fontName=font_name, wordWrap="CJK", shaping=1)
    code_style = ParagraphStyle("RamaCode", parent=body,
                                fontName=font_name, fontSize=7, leading=9,
                                shaping=1)
    title_style = ParagraphStyle("RamaTitle", parent=styles["Title"],
                                 fontName=font_name, shaping=1)
    story.append(Paragraph(escape(str(doc.get("title") or "Untitled")),
                           title_style))
    story.append(Spacer(1, 6))
    wide_tables = any(
        str(block.get("type") or "") == "table"
        and len(_table_parts(block)[0]) > 5
        for block in _blocks_of(doc)
    )
    page_size = landscape(A4) if wide_tables else A4
    for b in _blocks_of(doc):
        t = str(b.get("type") or "")
        text = str(b.get("text") or "")
        if t == "table":
            cols, rows = _table_parts(b)
            if cols:
                cell_style = ParagraphStyle(
                    f"RamaTableCell{len(story)}", fontName=font_name,
                    fontSize=7, leading=8, alignment=TA_LEFT, wordWrap="CJK",
                    shaping=1)
                head_style = ParagraphStyle(
                    f"RamaTableHead{len(story)}", parent=cell_style,
                    fontName=font_name)
                table_data = [[Paragraph(escape(str(c)), head_style)
                               for c in cols]]
                for row in rows:
                    values = list(row) if isinstance(row, (list, tuple)) else [row]
                    values.extend([""] * max(0, len(cols) - len(values)))
                    table_data.append([
                        Paragraph(escape(str(value if value is not None else "")),
                                  cell_style)
                        for value in values[:len(cols)]
                    ])
                long_table = LongTable(
                    table_data,
                    colWidths=[(page_size[0] - 28 * mm) / len(cols)] * len(cols),
                    repeatRows=1,
                    splitByRow=1,
                )
                long_table.setStyle(TableStyle([
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#777777")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EDF3")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ]))
                story.extend([long_table, Spacer(1, 6)])
                continue
        if t in ("code", "mermaid", "chart", "math", "ascii", "diff"):
            code_text = escape(text or " ").replace(" ", "&#160;")
            story.append(Paragraph(code_text.replace("\n", "<br/>"),
                                   code_style))
            story.append(Spacer(1, 4))
            continue
        if t == "heading":
            story.append(Paragraph(escape(text or " "), heading))
            continue
        if t in ("image", "gallery", "audio", "video", "document",
                 "chart", "map", "widget"):
            story.append(Paragraph(escape(f"[{t}: {text or 'media block'}]"),
                                   body))
            continue
        story.append(Paragraph(escape(text or " ").replace("\n", "<br/>"), body))
    SimpleDocTemplate(
        buffer, pagesize=page_size,
        leftMargin=14 * mm, rightMargin=14 * mm,
        topMargin=14 * mm, bottomMargin=14 * mm,
    ).build(story)
    return buffer.getvalue(), "application/pdf"


def _export_docx(doc: Mapping[str, Any]) -> tuple[bytes, str]:
    import io
    from docx import Document
    from docx.shared import Pt
    d = Document()
    d.add_heading(str(doc.get("title") or "Untitled"), level=0)
    for b in _blocks_of(doc):
        t = str(b.get("type") or "")
        text = str(b.get("text") or "")
        data = b.get("data") or {}
        if t == "table":
            cols, rows = _table_parts(b)
            if cols:
                tbl = d.add_table(rows=1 + len(rows),
                                  cols=max(1, len(cols)))
                for j, c in enumerate(cols):
                    tbl.rows[0].cells[j].text = str(c)
                for i, r in enumerate(rows):
                    cells = r if isinstance(r, list) else [r]
                    for j, c in enumerate(cells[:len(cols)]):
                        tbl.rows[i + 1].cells[j].text = str(c)
                continue
        if t == "heading":
            lvl = min(6, max(1, int(data.get("level") or 1) + 1))
            d.add_heading(text or " ", level=lvl)
            continue
        if t in ("code", "mermaid", "chart", "math", "ascii", "diff"):
            p = d.add_paragraph()
            run = p.add_run(text or " ")
            run.font.name = "Courier New"
            run.font.size = Pt(9)
            continue
        if t in ("image", "gallery", "audio", "video", "document",
                 "chart", "map", "widget"):
            d.add_paragraph(f"[{t}: {text or 'media block'}]")
            continue
        style = "List Bullet" if t == "list" else "Normal"
        for para in (text or " ").split("\n") or [""]:
            d.add_paragraph(para, style=style)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue(), \
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _export_xlsx(doc: Mapping[str, Any]) -> tuple[bytes, str]:
    import io
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = "Document"
    # Title row
    title_chunks = _excel_safe_chunks(doc.get("title") or "Untitled")
    for chunk in title_chunks:
        ws.append([chunk])
    ws["A1"].font = ws["A1"].font.copy(bold=True)
    # Tabular content -> "Tables" sheet; everything else -> "Content" sheet
    tables = [b for b in _blocks_of(doc)
              if str(b.get("type")) in ("table", "data_grid")]
    other = [b for b in _blocks_of(doc)
             if str(b.get("type")) not in ("table", "data_grid")]
    if tables:
        tws = wb.create_sheet("Tables")
        for b in tables:
            cols, rows = _table_parts(b)
            if cols:
                tws.append([_excel_safe_chunks(c)[0] for c in cols])
                for row in rows:
                    cells = row if isinstance(row, list) else [row]
                    for continuation in _excel_rows(cells, len(cols)):
                        tws.append(continuation)
            else:
                for chunk in _excel_safe_chunks(b.get("text") or ""):
                    tws.append([chunk])
        for i in range(1, 17):
            tws.column_dimensions[get_column_letter(i)].width = 18
    # Non-tabular content as readable rows — honest text representation,
    # structured types noted explicitly rather than silently dropped.
    for b in other:
        t = str(b.get("type") or "")
        text = str(b.get("text") or "")
        if t in ("image", "gallery", "audio", "video", "document",
                 "chart", "map", "widget"):
            for chunk in _excel_safe_chunks(f"[{t}: {text or 'media block'}]"):
                ws.append([chunk])
        else:
            for chunk in _excel_safe_chunks(text or " "):
                ws.append([chunk])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), \
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _export_rich(doc: Mapping[str, Any],
                 fmt: str) -> tuple[bytes, str]:
    if fmt == "pdf":
        return _export_pdf(doc)
    if fmt == "docx":
        return _export_docx(doc)
    if fmt == "xlsx":
        return _export_xlsx(doc)
    raise ValueError(f"unsupported export format: {fmt}")


def shared_document_service(app_state: Any) -> ContentDocumentService:
    """Lazily build + cache the service on ``app_state`` (data_root)."""
    svc = getattr(app_state, "v5_content_document_service", None)
    if svc is not None:
        return svc
    data_root = getattr(getattr(app_state, "settings", None),
                        "data_root", None)
    path = (store_path(data_root, "v5", "v5_content_documents.sqlite3")
            if data_root else ":memory:")
    svc = ContentDocumentService(path)
    app_state.v5_content_document_service = svc
    return svc


__all__ = ["ContentDocumentService", "ContentValidationError",
           "export_document", "shared_document_service",
           "validate_blocks"]
