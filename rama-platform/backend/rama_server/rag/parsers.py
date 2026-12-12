"""Document text extraction.

Untrusted binary formats (PDF, DOCX, EPUB, XLSX, PPTX, and ODF) are parsed in a
child process with a wall-clock timeout and a memory-light environment, so a
malicious or pathological file cannot hang or crash the API server.

Usage as worker: ``python -m rama_server.rag.parsers <path> <kind>`` prints one
JSON line ``{"ok": true, "sections": [{"text": ..., "page": n}, ...]}``.
"""
from __future__ import annotations

import csv
import html
import io
import json
import os
import posixpath
import re
import shutil
import stat
import tempfile
import subprocess
import sys
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
import zipfile
from pathlib import Path

MAX_TEXT_CHARS = 5_000_000
PARSE_TIMEOUT = 120
MAX_PDF_OCR_PAGES = 12
PDF_OCR_TIMEOUT = 8
MAX_DOCUMENT_ARCHIVE_ENTRIES = 5_000
MAX_DOCUMENT_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_DOCUMENT_XML_BYTES = 20 * 1024 * 1024

TEXT_KINDS = {".txt": "text", ".md": "text", ".markdown": "text", ".rst": "text",
              ".html": "html", ".htm": "html", ".csv": "csv", ".tsv": "tsv",
              ".json": "json", ".jsonl": "jsonl", ".ndjson": "jsonl", ".rtf": "rtf",
              # Source files are indexed as text, preserving their code for
              # retrieval; execution is never part of document ingestion.
              ".py": "text", ".pyi": "text", ".js": "text", ".jsx": "text",
              ".mjs": "text", ".cjs": "text", ".ts": "text", ".tsx": "text",
              ".java": "text", ".c": "text", ".h": "text", ".cc": "text",
              ".cpp": "text", ".hpp": "text", ".go": "text", ".rs": "text",
              ".sh": "text", ".bash": "text", ".zsh": "text", ".sql": "text",
              ".yaml": "text", ".yml": "text", ".toml": "text", ".xml": "text",
              ".css": "text", ".scss": "text", ".ini": "text", ".conf": "text",
              ".log": "text"}
BINARY_KINDS = {
    ".pdf": "pdf", ".docx": "docx", ".epub": "epub", ".xlsx": "xlsx",
    ".pptx": "pptx", ".odt": "odt", ".ods": "ods", ".odp": "odp",
    ".zip": "zip",
}
SUPPORTED_EXTENSIONS = sorted({*TEXT_KINDS, *BINARY_KINDS})

# magic-byte checks so the extension cannot lie about the content
_MAGIC = {
    "pdf": (b"%PDF-",), "docx": (b"PK\x03\x04",), "epub": (b"PK\x03\x04",),
    "xlsx": (b"PK\x03\x04",), "pptx": (b"PK\x03\x04",),
    "odt": (b"PK\x03\x04",), "ods": (b"PK\x03\x04",), "odp": (b"PK\x03\x04",),
    "zip": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
}


class ParseError(ValueError):
    pass


def kind_for(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    kind = TEXT_KINDS.get(ext) or BINARY_KINDS.get(ext)
    if not kind:
        raise ParseError(f"Unsupported file type '{ext}'. Supported: {', '.join(SUPPORTED_EXTENSIONS)}")
    return kind


_FILENAME_BOILERPLATE_RE = re.compile(
    r"(?i)(^|[^a-z0-9])(readme|changelog|license|licence|copying|notice|"
    r"authors|contributors|code_of_conduct|contributing)([^a-z0-9]|$)")


def is_boilerplate_filename(filename: str) -> bool:
    """Repo/meta files that are poor knowledge sources (README, LICENSE, …)."""
    name = Path(filename).name
    if name.lower() in {".ds_store", "thumbs.db", "desktop.ini", ".gitkeep"}:
        return True
    return bool(_FILENAME_BOILERPLATE_RE.search(name))


def sniff(path: Path, kind: str) -> None:
    prefixes = _MAGIC.get(kind)
    if not prefixes:
        head = path.read_bytes()[:4096]
        if b"\x00" in head:
            raise ParseError("File looks binary but has a text extension.")
        return
    with path.open("rb") as fh:
        head = fh.read(8)
    if not any(head.startswith(p) for p in prefixes):
        raise ParseError(f"File content does not match its .{kind} extension.")


# ---------------------------------------------------------------------------
# text formats (in-process; cheap and safe)
# ---------------------------------------------------------------------------

def _read_text(path: Path) -> str:
    raw = path.read_bytes()[: MAX_TEXT_CHARS * 2]
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


_DROP_TAGS = ("script", "style", "noscript", "template", "svg", "iframe",
              "form", "button", "select", "textarea")
# boilerplate heuristics: class/id fragments that mark nav/chrome/comments/ads
_BOILERPLATE_RE = re.compile(
    r"(?i)(nav|menu|footer|header|sidebar|side-bar|breadcrumb|pagination|"
    r"comment|advert|ads?-|social|share|related|newsletter|subscribe|"
    r"cookie|consent|popup|modal|toolbar|masthead|site-?header|site-?footer|"
    r"skip-?link|login|signin|search-?box|tag-?cloud|widget)")
_META_KEYS = ("description", "og:title", "og:description", "og:site_name",
              "og:url", "article:published_time", "article:modified_time",
              "author", "dc.date", "dcterms.date", "publishdate", "pubdate",
              "date", "keywords", "language")
_HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


def _html_soup(source: str):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(source, "html.parser")
    for tag in soup(_DROP_TAGS):
        tag.decompose()
    return soup


def _html_boilerplate(soup) -> None:
    """Remove navigation/chrome/boilerplate nodes in place (best-effort)."""
    for tag in soup.find_all(["nav", "header", "footer", "aside"]):
        tag.decompose()
    for el in soup.find_all(attrs={"role": re.compile(r"(?i)navigation|banner|contentinfo|complementary")}):
        el.decompose()
    for el in soup.find_all(class_=True):
        if _BOILERPLATE_RE.search(" ".join(el.get("class") or [])):
            el.decompose()
    for el in soup.find_all(id=True):
        if _BOILERPLATE_RE.search(str(el.get("id") or "")):
            el.decompose()


def _html_meta(soup) -> dict:
    """Title + standard metadata for HTML documents (honest: only present tags)."""
    meta: dict[str, str] = {}
    title_tag = soup.find("title")
    if title_tag and title_tag.get_text(strip=True):
        meta["title"] = title_tag.get_text(strip=True)[:500]
    metas: dict[str, str] = {}
    for m in soup.find_all("meta"):
        key = (m.get("property") or m.get("name") or m.get("itemprop") or "").strip().lower()
        content = (m.get("content") or "").strip()
        if key and content and key not in metas:
            metas[key] = content[:500]
    for key in _META_KEYS:
        if key in metas:
            meta[key.replace(":", "_").replace(".", "_")] = metas[key]
    # <time datetime> is the most reliable published-date signal on articles
    if "article_published_time" not in meta and "published_at" not in meta:
        for t in soup.find_all("time"):
            dt = (t.get("datetime") or t.get_text(strip=True) or "").strip()
            if dt:
                meta["published_at"] = dt[:100]
                break
    canon = soup.find("link", rel=lambda v: v and "canonical" in
                      (v if isinstance(v, list) else [v]))
    if canon and canon.get("href"):
        meta["source_url"] = str(canon["href"]).strip()[:1000]
    html_tag = soup.find("html")
    if html_tag and html_tag.get("lang"):
        meta["language"] = str(html_tag["lang"]).strip()[:20]
    return {k: v for k, v in meta.items() if v}


def _cell_text(cell) -> str:
    return re.sub(r"\s+", " ", cell.get_text(" ", strip=True))[:500]


def _html_table_lines(table) -> list[str]:
    """One <table> -> GFM pipe-table lines (header + separator + rows)."""
    rows = []
    for tr in table.find_all("tr"):
        cells = [_cell_text(td) for td in tr.find_all(["th", "td"])]
        if cells and any(cells):
            rows.append(cells)
    if len(rows) < 2:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    esc = lambda s: s.replace("|", "\\|")  # noqa: E731
    lines = ["| " + " | ".join(esc(c) for c in rows[0]) + " |",
             "|" + " --- |" * width]
    lines += ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows[1:]]
    return lines[:500]


def _html_structured_text(soup) -> str:
    """Emit markdown-flavoured text so structure.py can type blocks:
    # headings, pipe tables, - lists, blank-line paragraphs."""
    # prefer the article/main container when present
    root = (soup.find("article") or soup.find("main")
            or soup.find(attrs={"role": "main"}) or soup.body or soup)
    lines: list[str] = []
    para: list[str] = []

    def flush():
        if para:
            lines.append(" ".join(para).strip())
            para.clear()

    def walk(el):
        for child in el.children:
            name = getattr(child, "name", None)
            if name is None:
                txt = str(child).strip()
                if txt:
                    para.append(txt)
                continue
            if name in _DROP_TAGS or name in {"nav", "header", "footer", "aside"}:
                continue
            if name in _HEADING_TAGS:
                flush()
                txt = re.sub(r"\s+", " ", child.get_text(" ", strip=True))
                if txt:
                    lines.append("#" * _HEADING_TAGS[name] + " " + txt)
                continue
            if name == "table":
                flush()
                lines.extend(_html_table_lines(child))
                continue
            if name in {"ul", "ol"}:
                flush()
                for i, li in enumerate(child.find_all("li", recursive=False), 1):
                    txt = re.sub(r"\s+", " ", li.get_text(" ", strip=True))
                    if txt:
                        marker = f"{i}." if name == "ol" else "-"
                        lines.append(f"{marker} {txt}")
                continue
            if name in {"p", "div", "section", "article", "main", "blockquote",
                        "pre", "figure", "figcaption", "dl", "dt", "dd"}:
                flush()
                if name == "pre":
                    txt = child.get_text("\n", strip=True)
                    if txt:
                        lines.append("```\n" + txt[:20000] + "\n```")
                else:
                    walk(child)
                flush()
                continue
            # inline/other container: descend
            walk(child)
        flush()

    walk(root)
    out: list[str] = []
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if out and not ln.startswith(("#", "-", "|", "```")) and not out[-1].endswith("\n"):
            # keep paragraphs separated by a blank line for chunking
            if not ln.startswith(("#", "|")):
                pass
        out.append(ln)
    text = "\n\n".join(
        block for block in re.split(r"\n{2,}", "\n".join(out)) if block.strip())
    # collapse: headings/tables/lists get their own line; paragraphs separated
    return text[:MAX_TEXT_CHARS]


def _html_to_text(source: str, *, structured: bool = False) -> str:
    try:
        soup = _html_soup(source)
        _html_boilerplate(soup)
        if structured:
            return _html_structured_text(soup)
        return soup.get_text("\n")
    except ImportError:
        source = re.sub(r"(?is)<(script|style).*?</\1>", " ", source)
        return html.unescape(re.sub(r"<[^>]+>", " ", source))


def _html_extract(path: Path) -> list[dict]:
    """HTML kind: boilerplate-reduced, metadata-carrying sections."""
    text = _read_text(path)
    soup = _html_soup(text)
    meta = _html_meta(soup)
    body = _html_structured_text(soup)
    if not body.strip():
        body = soup.get_text("\n").strip()
    if not body.strip():
        raise ParseError("HTML contains no extractable text.")
    section: dict = {"text": body[:MAX_TEXT_CHARS]}
    if meta:
        section["document_meta"] = meta
    return [section]


def _flat(v, limit: int = 240) -> str:
    if v is None or v == "":
        return ""
    if isinstance(v, dict):
        parts = []
        for k, val in list(v.items())[:14]:
            s = _flat(val, 120)
            if s:
                parts.append(f"{k}={s}")
        return "; ".join(parts)[:limit]
    if isinstance(v, (list, tuple)):
        parts = []
        for item in list(v)[:10]:
            s = _flat(item, 120) if isinstance(item, (dict, list, tuple)) else str(item)
            if s:
                parts.append(s)
        return ", ".join(parts)[:limit]
    return re.sub(r"\s+", " ", str(v)).strip()[:limit]


def _first(lower: dict, keys: tuple[str, ...]):
    for k in keys:
        v = lower.get(k)
        if v not in (None, ""):
            return v
    return None


def _record_text(row: dict) -> tuple[str, dict]:
    """Schema-0 Q&A rows keep question/answer structure; other records become compact prose."""
    lower = {str(k).casefold(): v for k, v in row.items()}
    q = lower.get("question") or lower.get("instruction") or lower.get("prompt")
    a = lower.get("answer") or lower.get("correct_answer") or lower.get("response") or lower.get("text") \
        or lower.get("output") or lower.get("content")
    meta = {k: lower[k] for k in ("record_id", "topic", "tags", "source", "language") if lower.get(k)}
    # Retrieval prose is lossy by design; retain original names and values for
    # the RAG+ source-specific extension envelope.
    meta["source_record"] = row
    if q or a:
        text = (f"Q: {q}\n" if q else "") + (f"A: {a}" if a else "")
        retrieval = [str(q)]
        for k in ("question_variants", "tags", "aliases", "record_id", "topic", "domain", "subject"):
            s = _flat(lower.get(k), 300) if lower.get(k) not in (None, "") else ""
            if s:
                retrieval.append(s)
        meta["question"] = "; ".join(retrieval)[:800]
        meta["record_kind"] = "qa"
        return text.strip(), meta

    name_keys = ("label", "name", "title", "primary_designation", "object_id",
                 "record_id", "id", "question")
    type_keys = ("type", "object_type", "domain", "classification", "category", "kind")
    desc_keys = ("description", "summary", "notable", "role", "tldr_summary", "content")
    ev_keys = ("evidence_status", "evidence_label", "confidence", "status")
    name = _first(lower, name_keys)
    typ = _first(lower, type_keys)
    desc = _first(lower, desc_keys)
    aliases = _flat(lower.get("aliases"), 220)
    props = lower.get("properties") or lower.get("fields") or lower.get("attributes")
    evidence = _first(lower, ev_keys)
    source = lower.get("source") or lower.get("source_catalogues")

    lines: list[str] = []
    if name:
        lines.append(f"Name: {_flat(name, 220)}")
    if typ:
        lines.append(f"Type: {_flat(typ, 140)}")
    if aliases:
        lines.append(f"Aliases: {aliases}")
    if desc:
        lines.append(f"Description: {_flat(desc, 700)}")
    if props:
        lines.append(f"Properties: {_flat(props, 900)}")
    if evidence:
        lines.append(f"Evidence: {_flat(evidence, 140)}")
    if source:
        lines.append(f"Source: {_flat(source, 240)}")

    used = {k.casefold() for k in name_keys + type_keys + desc_keys + ev_keys}
    used |= {"aliases", "properties", "fields", "attributes", "source", "source_catalogues",
             "topic", "tags", "language", "record_index", "record_fields"}
    for k, v in row.items():
        if str(k).casefold() in used or v in (None, ""):
            continue
        s = _flat(v, 200)
        if s and len(s) < 260:
            lines.append(f"{k}: {s}")
        if len(lines) >= 18:
            break
    meta["record_kind"] = "entity" if (name and typ) or props else ("record" if len(row) > 3 else "text")
    retrieval = []
    for k in ("record_id", "id", "label", "name", "title", "primary_designation", "object_id",
              "type", "object_type", "domain", "classification", "category", "kind",
              "aliases", "tags", "keywords", "subject"):
        s = _flat(lower.get(k), 300) if lower.get(k) not in (None, "") else ""
        if s:
            retrieval.append(s)
    if retrieval:
        meta["question"] = "; ".join(retrieval)[:800]
    return "\n".join(lines).strip(), meta


_RTF_CTRL_SKIP = re.compile(r"\\(?:\*?[a-zA-Z]+-?\d* ?|\'[0-9a-fA-F]{2}|[{}\\])")


def _rtf_to_text(raw: str) -> str:
    """Minimal RTF -> plain text: drop control words/groups, decode \\'hh bytes."""
    # decode 'hh escapes first (cp1252-ish)
    def _hx(m):
        try:
            return bytes([int(m.group(1), 16)]).decode("cp1252", "replace")
        except Exception:
            return ""
    raw = re.sub(r"\\'([0-9a-fA-F]{2})", _hx, raw)
    # remove font/color/stylesheet groups crudely: drop everything in header before first \pard or body
    # strip control words and braces
    raw = re.sub(r"\{\\\*[^}]*}", " ", raw)          # {\*\...} destination groups
    raw = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", raw)       # control words
    raw = raw.replace("{", " ").replace("}", " ")
    return re.sub(r"[ \t]+", " ", raw).strip()


def _split_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    m = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", text, re.S)
    if not m:
        return {}, text
    try:
        import yaml
        meta = yaml.safe_load(m.group(1)) or {}
    except Exception:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), text[m.end():]


def _frontmatter_keywords(meta: dict) -> str:
    parts: list[str] = []
    for key in ("title", "record_type", "record_id", "domain", "subject", "language"):
        v = meta.get(key)
        s = _flat(v, 160) if v not in (None, "") else ""
        if s:
            parts.append(s)
    for key in ("alternative_titles", "aliases", "tags", "keywords", "subjects"):
        v = meta.get(key)
        s = _flat(v, 500) if v not in (None, "") else ""
        if s:
            parts.append(s)
    return "; ".join(parts)[:1200]


def parse_text_kind(path: Path, kind: str) -> list[dict]:
    text = _read_text(path)
    if kind == "text":
        meta, body = _split_frontmatter(text)
        if not meta:
            return [{"text": text[:MAX_TEXT_CHARS]}]
        keywords = _frontmatter_keywords(meta)
        body_text = body.strip()
        if not body_text and not keywords:
            return []
        return [{
            "text": (body_text or keywords)[:MAX_TEXT_CHARS],
            "record_kind": "document",
            "record_id": _flat(meta.get("record_id"), 120) or None,
            "topic": _flat(meta.get("record_type") or meta.get("domain"), 120) or None,
            "tags": _flat(meta.get("tags"), 300) or None,
            "heading": _flat(meta.get("title"), 200) or None,
            "question": keywords or None,
            "source_metadata": meta,
        }]
    if kind == "rtf":
        return [{"text": _rtf_to_text(text)[:MAX_TEXT_CHARS]}]
    if kind == "html":
        return _html_extract(path)
    if kind in {"csv", "tsv"}:
        reader = csv.DictReader(io.StringIO(text), delimiter="\t" if kind == "tsv" else ",")
        out = []
        columns = [str(name) for name in (reader.fieldnames or [])[:200]]
        for i, row in enumerate(reader):
            if i >= 200_000:
                break
            body, meta = _record_text(row)
            if body:
                out.append({"text": body, "record": True, "record_index": i + 1,
                            "record_fields": columns, **meta})
        return out
    if kind in {"json", "jsonl"}:
        rows: list = []
        if kind == "jsonl":
            # stream line-by-line: no whole-file size cap
            with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        try:
                            rows.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
        else:
            data = json.loads(text)
            if isinstance(data, list):
                rows = data
            elif isinstance(data, dict):
                rows = data.get("records") or data.get("data")
                if not isinstance(rows, list):
                    rows = None
                    for key in ("entities", "items", "results", "objects",
                                "nodes", "documents", "entries", "rows"):
                        v = data.get(key)
                        if isinstance(v, list):
                            rows = v
                            break
                if rows is None:
                    rows = [data]
            else:
                rows = []
        out = []
        for i, row in enumerate(rows[:200_000]):
            if isinstance(row, dict):
                body, meta = _record_text(row)
                if body:
                    out.append({"text": body, "record": True, "record_index": i + 1,
                                "record_fields": [str(k) for k in list(row.keys())[:200]], **meta})
            elif isinstance(row, str) and row.strip():
                out.append({"text": row, "record_index": i + 1, "source_record": row})
        return out
    raise ParseError(f"Unknown text kind {kind}")


# ---------------------------------------------------------------------------
# binary formats (worker process)
# ---------------------------------------------------------------------------

def _pdf(path: str) -> list[dict]:
    from pypdf import PdfReader
    reader = PdfReader(path)
    if reader.is_encrypted:
        try:
            if reader.decrypt("") == 0:
                raise ParseError("PDF is password protected.")
        except Exception as exc:
            raise ParseError("PDF is password protected.") from exc
    sections, blank_pages, total = [], [], 0
    raw_meta = reader.metadata
    document_meta = {}
    document_meta["page_count"] = len(reader.pages)
    if raw_meta:
        for target, names in {
            "title": ("title", "/Title"), "author": ("author", "/Author"),
            "subject": ("subject", "/Subject"), "creator": ("creator", "/Creator"),
        }.items():
            value = next((getattr(raw_meta, name.lstrip("/"), None)
                          for name in names if getattr(raw_meta, name.lstrip("/"), None)), None)
            if value:
                document_meta[target] = str(value)[:500]
    for number, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        if text.strip():
            sections.append({"text": text, "page": number,
                             **({"document_meta": document_meta} if number == 1 and document_meta else {})})
            total += len(text)
        else:
            blank_pages.append(number)
        if total > MAX_TEXT_CHARS:
            break
    ocr_notice = None
    if blank_pages:
        ocr_sections, ocr_notice = _ocr_scanned_pdf(path, blank_pages)
        remaining_chars = max(0, MAX_TEXT_CHARS - total)
        normalized_ocr = {}
        for number, text in ocr_sections.items():
            if remaining_chars <= 0:
                break
            normalized_ocr[number] = text[:remaining_chars]
            remaining_chars -= len(normalized_ocr[number])
        sections.extend({
            "text": text, "page": number,
            "document_meta": {
                **(document_meta if number == 1 else {}),
                "ocr_engine": "tesseract+pypdfium2",
            },
        } for number, text in normalized_ocr.items())
        sections.sort(key=lambda section: section.get("page", 0))
        if ocr_notice and sections:
            sections[0].setdefault("document_meta", {})["ocr_notice"] = ocr_notice
    if not sections:
        raise ParseError(ocr_notice or
                         "No extractable text (the PDF may be scanned images).")
    return sections


def _ocr_scanned_pdf(path: str, page_numbers: list[int]) -> tuple[dict[int, str], str | None]:
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return {}, ("Scanned PDF OCR requires the optional 'pdf-ocr' extra "
                    "(pypdfium2) and Tesseract on PATH.")
    tesseract = shutil.which("tesseract")
    if not tesseract:
        return {}, ("Scanned PDF OCR requires Tesseract on PATH; install it "
                    "and the optional 'pdf-ocr' extra.")

    try:
        document = pdfium.PdfDocument(path)
    except Exception as exc:
        raise ParseError("Scanned PDF pages could not be opened for OCR.") from exc
    output: dict[int, str] = {}
    notice = None
    try:
        for number in page_numbers[:MAX_PDF_OCR_PAGES]:
            page = document[number - 1]
            try:
                width, height = page.get_size()
                scale = min(1.5, 2400 / max(width, height))
                image = page.render(scale=scale).to_pil()
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                result = subprocess.run(
                    [tesseract, "stdin", "stdout", "--psm", "6"],
                    input=buffer.getvalue(), capture_output=True,
                    timeout=PDF_OCR_TIMEOUT, check=False)
                if result.returncode == 0:
                    text = result.stdout.decode("utf-8", "replace").strip()
                    if text:
                        output[number] = text[:MAX_TEXT_CHARS]
                    else:
                        notice = f"OCR found no text on PDF page {number}."
                else:
                    notice = f"Tesseract failed on PDF page {number}."
            except subprocess.TimeoutExpired:
                notice = f"OCR timed out on PDF page {number}."
            except Exception:
                notice = f"OCR failed on PDF page {number}."
            finally:
                page.close()
    finally:
        document.close()
    if len(page_numbers) > MAX_PDF_OCR_PAGES:
        notice = (f"OCR is limited to {MAX_PDF_OCR_PAGES} scanned pages per PDF; "
                  f"{len(page_numbers) - MAX_PDF_OCR_PAGES} pages were skipped.")
    return output, notice


def _docx(path: str) -> list[dict]:
    import docx
    document = docx.Document(path)
    sections: list[dict] = []
    current: list[str] = []
    heading = ""

    def flush():
        if current:
            sections.append({"text": "\n".join(current), **({"heading": heading} if heading else {})})
            current.clear()

    for block in document.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = docx.text.paragraph.Paragraph(block, document)
            text = para.text.strip()
            if not text:
                continue
            style = (para.style.name or "").casefold() if para.style is not None else ""
            if style.startswith("heading") or style == "title":
                flush()
                heading = text
                current.append(f"# {text}")
            else:
                current.append(text)
        elif tag == "tbl":
            table = docx.table.Table(block, document)
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    current.append(" | ".join(cells))
    flush()
    if not sections:
        raise ParseError("DOCX contains no text.")
    return sections


def _epub(path: str) -> list[dict]:
    from ebooklib import ITEM_DOCUMENT, epub
    book = epub.read_epub(path)
    out = []
    for n, item in enumerate(book.get_items_of_type(ITEM_DOCUMENT), start=1):
        text = _html_to_text(item.get_content().decode("utf-8", "ignore"))
        # epub keeps the plain-text path (no markdown structure emitted)
        if text.strip():
            out.append({"text": text, "page": n})
    if not out:
        raise ParseError("EPUB contains no text.")
    return out


def _xlsx(path: str) -> list[dict]:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        header = [str(h or f"col{i}") for i, h in enumerate(next(rows, []) or [])]
        for i, values in enumerate(rows):
            if i > 100_000:
                break
            body, meta = _record_text(dict(zip(header, values, strict=False)))
            if body:
                out.append({"text": body, "record": True, "heading": ws.title, **meta})
    return out


def _validate_document_archive(archive: zipfile.ZipFile) -> None:
    infos = archive.infolist()
    if (len(infos) > MAX_DOCUMENT_ARCHIVE_ENTRIES
            or sum(info.file_size for info in infos) > MAX_DOCUMENT_ARCHIVE_BYTES):
        raise ParseError("Office document exceeds safe archive limits.")


def _read_archive_xml(archive: zipfile.ZipFile, name: str) -> ET.Element:
    info = archive.getinfo(name)
    if info.file_size > MAX_DOCUMENT_XML_BYTES:
        raise ParseError("Office document contains an oversized XML part.")
    try:
        return ET.fromstring(archive.read(name))
    except DefusedXmlException as exc:
        raise ParseError("Office document contains unsafe XML.") from exc


_ODF_NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
}
MAX_ODF_ROWS = 10_000
MAX_ODF_COLUMNS = 256
MAX_ARCHIVE_MEMBERS = 100
MAX_ARCHIVE_MEMBER_BYTES = 25 * 1024 * 1024


def _read_odf_root(path: str, expected_mimetype: str) -> ET.Element:
    try:
        with zipfile.ZipFile(path) as archive:
            _validate_document_archive(archive)
            mimetype_info = archive.getinfo("mimetype")
            if mimetype_info.file_size > 128:
                raise ParseError("OpenDocument package has an invalid mimetype entry.")
            mimetype = archive.read(mimetype_info).decode("ascii").strip()
            if mimetype != expected_mimetype:
                raise ParseError("OpenDocument package type does not match its extension.")
            return _read_archive_xml(archive, "content.xml")
    except ParseError:
        raise
    except (OSError, KeyError, UnicodeDecodeError, zipfile.BadZipFile,
            ET.ParseError, RuntimeError) as exc:
        raise ParseError("OpenDocument package is invalid or could not be read.") from exc


def _odf_text(element: ET.Element) -> str:
    return re.sub(r"\s+", " ", "".join(element.itertext())).strip()


def _odf_repeat(element: ET.Element, attribute: str, maximum: int) -> int:
    raw = element.attrib.get(f"{{{_ODF_NS['table']}}}{attribute}", "1")
    try:
        count = int(raw)
    except ValueError as exc:
        raise ParseError("OpenDocument contains an invalid repeated-cell count.") from exc
    if count < 1 or count > maximum:
        raise ParseError("OpenDocument exceeds safe row or column limits.")
    return count


def _odf_cell_text(cell: ET.Element) -> str:
    paragraphs = [
        _odf_text(paragraph)
        for paragraph in cell.findall(f".//{{{_ODF_NS['text']}}}p")
    ]
    text = " ".join(part for part in paragraphs if part)
    if text:
        return text
    return (cell.attrib.get(f"{{{_ODF_NS['office']}}}string-value")
            or cell.attrib.get(f"{{{_ODF_NS['office']}}}value")
            or "")


def _odf_table_rows(table: ET.Element) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in table.findall(f".//{{{_ODF_NS['table']}}}table-row"):
        cells: list[str] = []
        for cell in row:
            if cell.tag not in {
                f"{{{_ODF_NS['table']}}}table-cell",
                f"{{{_ODF_NS['table']}}}covered-table-cell",
            }:
                continue
            repeat = _odf_repeat(cell, "number-columns-repeated", MAX_ODF_COLUMNS)
            value = _odf_cell_text(cell).replace("|", "\\|")
            if len(cells) + repeat > MAX_ODF_COLUMNS:
                raise ParseError("OpenDocument table exceeds the column limit.")
            cells.extend([value] * repeat)
        if any(cells):
            repeat = _odf_repeat(row, "number-rows-repeated", MAX_ODF_ROWS)
            if len(rows) + repeat > MAX_ODF_ROWS:
                raise ParseError("OpenDocument table exceeds the row limit.")
            rows.extend([cells.copy() for _ in range(repeat)])
        if len(rows) >= MAX_ODF_ROWS:
            break
    return rows


def _odf_markdown_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    normalized = [row + [""] * (width - len(row)) for row in rows]
    return "\n".join([
        "| " + " | ".join(normalized[0]) + " |",
        "|" + " --- |" * width,
        *("| " + " | ".join(row) + " |" for row in normalized[1:]),
    ])


def _bounded_document_sections(sections: list[dict]) -> list[dict]:
    remaining = MAX_TEXT_CHARS
    result = []
    for section in sections:
        text = str(section.get("text") or "")
        if not text:
            continue
        if len(text) > remaining:
            if remaining:
                result.append({**section, "text": text[:remaining]})
            break
        result.append(section)
        remaining -= len(text)
        if remaining <= 0:
            break
    return result


def _odt(path: str) -> list[dict]:
    root = _read_odf_root(path, "application/vnd.oasis.opendocument.text")
    body = root.find(f".//{{{_ODF_NS['office']}}}text")
    if body is None:
        raise ParseError("ODT contains no text body.")
    sections: list[dict] = []

    def walk(element: ET.Element) -> None:
        for child in element:
            if child.tag in {
                f"{{{_ODF_NS['text']}}}p",
                f"{{{_ODF_NS['text']}}}h",
            }:
                text = _odf_text(child)
                if text:
                    if child.tag == f"{{{_ODF_NS['text']}}}h":
                        try:
                            level = int(child.attrib.get(
                                f"{{{_ODF_NS['text']}}}outline-level", "1"))
                        except ValueError:
                            level = 1
                        text = f"{'#' * max(1, min(level, 6))} {text}"
                    sections.append({"text": text})
            elif child.tag == f"{{{_ODF_NS['table']}}}table":
                table = _odf_markdown_table(_odf_table_rows(child))
                if table:
                    sections.append({"text": table})
            else:
                walk(child)

    walk(body)
    if not sections:
        raise ParseError("ODT contains no extractable text.")
    return _bounded_document_sections(sections)


def _ods(path: str) -> list[dict]:
    root = _read_odf_root(path, "application/vnd.oasis.opendocument.spreadsheet")
    spreadsheet = root.find(f".//{{{_ODF_NS['office']}}}spreadsheet")
    if spreadsheet is None:
        raise ParseError("ODS contains no spreadsheet.")
    sections = []
    for sheet_number, table in enumerate(
            spreadsheet.findall(f".//{{{_ODF_NS['table']}}}table"), start=1):
        rows = _odf_table_rows(table)
        text = _odf_markdown_table(rows)
        if text:
            name = table.attrib.get(f"{{{_ODF_NS['table']}}}name") or f"Sheet {sheet_number}"
            sections.append({"text": f"# {name}\n\n{text}", "heading": name})
    if not sections:
        raise ParseError("ODS contains no extractable cell text.")
    return _bounded_document_sections(sections)


def _odp(path: str) -> list[dict]:
    root = _read_odf_root(path, "application/vnd.oasis.opendocument.presentation")
    presentation = root.find(f".//{{{_ODF_NS['office']}}}presentation")
    if presentation is None:
        raise ParseError("ODP contains no presentation.")
    sections = []
    for number, page in enumerate(
            presentation.findall(f".//{{{_ODF_NS['draw']}}}page"), start=1):
        lines = []

        def walk(element: ET.Element, slide_lines: list[str]) -> None:
            for child in element:
                if child.tag in {
                    f"{{{_ODF_NS['text']}}}h",
                    f"{{{_ODF_NS['text']}}}p",
                }:
                    text = _odf_text(child)
                    if text:
                        slide_lines.append(text)
                elif child.tag == f"{{{_ODF_NS['table']}}}table":
                    table_text = _odf_markdown_table(_odf_table_rows(child))
                    if table_text:
                        slide_lines.append(table_text)
                else:
                    walk(child, slide_lines)

        walk(page, lines)
        if lines:
            sections.append({"text": f"# Slide {number}\n\n" + "\n".join(lines),
                             "page": number})
    if not sections:
        raise ParseError("ODP contains no extractable slide text.")
    return _bounded_document_sections(sections)


def _pptx(path: str) -> list[dict]:
    drawing_ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
    presentation_ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
    office_rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package_rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"

    try:
        with zipfile.ZipFile(path) as archive:
            _validate_document_archive(archive)
            names = set(archive.namelist())
            presentation = _read_archive_xml(archive, "ppt/presentation.xml")
            relationships = _read_archive_xml(
                archive, "ppt/_rels/presentation.xml.rels")
            targets = {
                relation.attrib["Id"]: relation.attrib["Target"]
                for relation in relationships.findall(
                    f"{{{package_rel_ns}}}Relationship")
                if relation.attrib.get("Type", "").endswith("/slide")
                and "Id" in relation.attrib and "Target" in relation.attrib
            }
            slide_paths = []
            for slide_id in presentation.findall(
                    f".//{{{presentation_ns}}}sldId"):
                relation_id = slide_id.attrib.get(f"{{{office_rel_ns}}}id")
                target = targets.get(relation_id or "")
                if not target:
                    continue
                member = (posixpath.normpath(target.lstrip("/"))
                          if target.startswith("/")
                          else posixpath.normpath(posixpath.join("ppt", target)))
                if (not member.startswith("ppt/slides/")
                        or member.startswith("ppt/slides/../")
                        or member not in names):
                    raise ParseError("PPTX contains an invalid slide reference.")
                slide_paths.append(member)

            sections = []
            for number, member in enumerate(slide_paths, start=1):
                slide = _read_archive_xml(archive, member)
                lines = []
                for shape in slide.findall(f".//{{{presentation_ns}}}sp"):
                    text_body = shape.find(
                        f"{{{presentation_ns}}}txBody")
                    if text_body is None:
                        continue
                    for paragraph in text_body.findall(f"{{{drawing_ns}}}p"):
                        text = "".join(
                            node.text or ""
                            for node in paragraph.findall(f".//{{{drawing_ns}}}t")
                        ).strip()
                        if text:
                            lines.append(text)

                for frame in slide.findall(
                        f".//{{{presentation_ns}}}graphicFrame"):
                    table = frame.find(f".//{{{drawing_ns}}}tbl")
                    if table is None:
                        continue
                    rows = []
                    for row in table.findall(f"{{{drawing_ns}}}tr"):
                        cells = []
                        for cell in row.findall(f"{{{drawing_ns}}}tc"):
                            cell_text = " ".join(
                                text.text or ""
                                for text in cell.findall(f".//{{{drawing_ns}}}t")
                            ).strip()
                            cells.append(cell_text.replace("|", "\\|"))
                        if any(cells):
                            rows.append(cells)
                    if rows:
                        width = max(len(row) for row in rows)
                        rows = [row + [""] * (width - len(row)) for row in rows]
                        lines.append("| " + " | ".join(rows[0]) + " |")
                        lines.append("|" + " --- |" * width)
                        lines.extend(
                            "| " + " | ".join(row) + " |" for row in rows[1:])

                for picture in slide.findall(f".//{{{presentation_ns}}}pic"):
                    properties = picture.find(
                        f"./{{{presentation_ns}}}nvPicPr/"
                        f"{{{presentation_ns}}}cNvPr")
                    if properties is None:
                        continue
                    description = (properties.attrib.get("descr")
                                   or properties.attrib.get("title") or "").strip()
                    if description:
                        lines.append(f"[Image description: {description}]")

                if lines:
                    sections.append({
                        "text": f"# Slide {number}\n\n" + "\n".join(lines),
                        "page": number,
                    })
    except ParseError:
        raise
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError, RuntimeError) as exc:
        raise ParseError("PPTX package is invalid or could not be read.") from exc

    if not sections:
        raise ParseError("PPTX contains no extractable slide text.")
    return _bounded_document_sections(sections)


def _zip(path: str) -> list[dict]:
    sections = []
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            _validate_document_archive(archive)
            if len(infos) > MAX_ARCHIVE_MEMBERS:
                raise ParseError("ZIP archive exceeds the supported member count.")

            with tempfile.TemporaryDirectory(prefix="rama-archive-") as temp_dir:
                temp_root = Path(temp_dir)
                for index, info in enumerate(infos):
                    if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                        continue
                    suffix = Path(info.filename.replace("\\", "/")).suffix.lower()
                    kind = TEXT_KINDS.get(suffix) or BINARY_KINDS.get(suffix)
                    if not kind or kind == "zip":
                        continue
                    filename = re.sub(
                        r"[\x00-\x1f\x7f]", "",
                        posixpath.basename(info.filename.replace("\\", "/")),
                    ).strip()[:255] or f"member-{index}"
                    if info.flag_bits & 0x1:
                        sections.append({"text": (
                            f"Archive member {json.dumps(filename)} was skipped: "
                            "encrypted entries are not supported.")})
                        continue
                    if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
                        sections.append({"text": (
                            f"Archive member {json.dumps(filename)} was skipped: "
                            "it exceeds the 25 MB per-file limit.")})
                        continue
                    member_path = temp_root / f"member-{index}{suffix}"
                    member_path.write_bytes(archive.read(info))
                    try:
                        extracted = (
                            _WORKERS[kind](str(member_path))
                            if kind in _WORKERS
                            else parse_text_kind(member_path, kind)
                        )
                    except (ParseError, ImportError) as exc:
                        sections.append({"text": (
                            f"Archive member {json.dumps(filename)} could not be "
                            f"parsed: {exc}")})
                        continue
                    for section in extracted:
                        text = str(section.get("text") or "")
                        if text:
                            sections.append({
                                **section,
                                "text": (
                                    f"### Archive member: {json.dumps(filename)}\n\n"
                                    f"{text}"),
                            })
    except ParseError:
        raise
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        raise ParseError("ZIP archive is invalid or could not be read.") from exc

    if not sections:
        raise ParseError("ZIP archive contains no supported documents or text files.")
    return _bounded_document_sections(sections)


_WORKERS = {
    "pdf": _pdf, "docx": _docx, "epub": _epub, "xlsx": _xlsx,
    "pptx": _pptx, "odt": _odt, "ods": _ods, "odp": _odp, "zip": _zip,
}


def parse_binary_isolated(path: Path, kind: str, timeout: int = PARSE_TIMEOUT) -> list[dict]:
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TMPDIR", "TEMP", "TMP", "LANG")
           if k in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-m", "rama_server.rag.parsers", str(path), kind],
            capture_output=True, text=True, timeout=timeout, env=env, encoding="utf-8")
    except subprocess.TimeoutExpired as exc:
        raise ParseError(f"Parsing timed out after {timeout}s.") from exc
    lines = (proc.stdout or "").strip().splitlines()
    if not lines:
        raise ParseError(f"Parser failed: {(proc.stderr or '').strip().splitlines()[-1:] or 'no output'}")
    result = json.loads(lines[-1])
    if not result.get("ok"):
        raise ParseError(result.get("error") or "Parsing failed.")
    return result["sections"]


def parse_file(path: Path, filename: str) -> tuple[str, list[dict]]:
    kind = kind_for(filename)
    sniff(path, kind)
    if kind in _WORKERS:
        return kind, parse_binary_isolated(path, kind)
    return kind, parse_text_kind(path, kind)


def _main() -> None:
    path, kind = sys.argv[1], sys.argv[2]
    try:
        sections = _WORKERS[kind](path)
        print(json.dumps({"ok": True, "sections": sections}, ensure_ascii=False))
    except ParseError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
    except ImportError as exc:
        print(json.dumps({"ok": False, "error": f"Missing optional dependency: {exc.name}"}))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: could not parse file."}))


if __name__ == "__main__":
    _main()
