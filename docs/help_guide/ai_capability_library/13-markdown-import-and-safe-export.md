# Markdown import and safe export

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Portable Markdown blocks and escaped HTML export.

## Rama integration review
Imported HTML is never trusted markup. Test XSS, fences, Unicode, long files, unsupported constructs and round-trip fidelity.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
3. Markdown import/export and safe HTML export

Import builds blocks from Markdown. Export is escaped by construction, so no document text can inject markup into the exported file.

python
# rama_server/v5/docs/portable.py
from __future__ import annotations
import html, re
from fastapi import Depends, Query, Response
from pydantic import BaseModel, Field
from ...auth import User, current_user
from ...db import tx
from ...errors import AppError
from .model import MAX_BLOCKS, Block, Insert
from .router import router
from .service import BLOCKS, commit, load

FENCE = re.compile(r"^(`{3,}|~{3,})")
HEAD = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")

def md_to_blocks(md: str, prefix: str = "imp") -> list[Block]:
    lines, out, para, n = md.replace("\r\n", "\n").split("\n"), [], [], 0
    def nid() -> str:
        nonlocal n; n += 1; return f"{prefix}-{n}"
    def flush():
        if para:
            out.append(Block(id=nid(), text="\n".join(para).strip()[:50_000])); para.clear()
    i = 0
    while i < len(lines):
        line = lines[i]
        if m := FENCE.match(line):
            flush(); fence, body = m.group(1), []; i += 1
            while i < len(lines) and not lines[i].startswith(fence):
                body.append(lines[i]); i += 1
            out.append(Block(id=nid(), type="code", text="\n".join(body)[:50_000])); i += 1; continue
        if h := HEAD.match(line):
            flush(); out.append(Block(id=nid(), type="heading", level=len(h.group(1)), text=h.group(2))); i += 1; continue
        if line.startswith(">"):
            flush(); q = []
            while i < len(lines) and lines[i].startswith(">"):
                q.append(lines[i].lstrip(">").lstrip()); i += 1
            out.append(Block(id=nid(), type="quote", text="\n".join(q))); continue
        flush() if not line.strip() else para.append(line)
        i += 1
    flush()
    return out          # code-fence language is dropped: add a `lang` field to Block if you need it

def blocks_to_md(blocks: list[Block]) -> str:
    parts = []
    for b in blocks:
        if b.type == "heading":
            parts.append("#" * b.level + " " + b.text)
        elif b.type == "code":
            run = max((len(m) for m in re.findall(r"`+", b.text)), default=0)
            f = "`" * max(3, run + 1)
            parts.append(f"{f}\n{b.text}\n{f}")
        elif b.type == "quote":
            parts.append("\n".join("> " + l for l in b.text.split("\n")))
        else:
            parts.append(b.text)
    return "\n\n".join(parts) + "\n"

def blocks_to_html(title: str, blocks: list[Block]) -> str:
    e, body = html.escape, []
    for b in blocks:
        if b.type == "heading":
            body.append(f"<h{b.level}>{e(b.text)}</h{b.level}>")
        elif b.type == "code":
            body.append(f"<pre><code>{e(b.text)}</code></pre>")
        elif b.type == "quote":
            body.append(f"<blockquote>{e(b.text).replace(chr(10), '<br>')}</blockquote>")
        else:
            body.append(f"<p>{e(b.text).replace(chr(10), '<br>')}</p>")
    return ("<!doctype html><html><head><meta charset=\"utf-8\">"
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            f"<title>{e(title)}</title><style>body{{font:16px/1.65 system-ui,'Noto Sans','Noto Sans Devanagari',sans-serif;"
            "max-width:46rem;margin:2rem auto;padding:0 1rem}pre{overflow:auto;background:#f4f4f4;padding:.75rem}"
            "@media print{body{max-width:none}}</style></head><body>" + "".join(body) + "</body></html>")

class ImportIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    markdown: str = Field(max_length=500_000)

@router.post("/api/v5/docs/import", status_code=201)
def import_md(body: ImportIn, user: User = Depends(current_user)):
    import uuid
    from ...db import tx as _tx
    blocks = md_to_blocks(body.markdown)
    if len(blocks) > MAX_BLOCKS:
        raise AppError(422, "too_large", "Document has too many blocks")
    did = uuid.uuid4().hex
    with _tx() as db:
        db.execute("INSERT INTO docs(id,owner,title) VALUES(?,?,?)", (did, user.id, body.title))
    prev, ops = None, []
    for b in blocks:
        ops.append(Insert(op="insert", block=b, after=prev)); prev = b.id
    if ops:
        commit(did, user.id, ops, author="user")
    return {"id": did, "blocks": len(blocks)}

@router.get("/api/v5/docs/{doc_id}/export")
def export(doc_id: str, format: str = Query("md", pattern="^(md|html)$"), user: User = Depends(current_user)):
    with tx() as db:
        row = load(db, doc_id, user.id)
        blocks = BLOCKS.validate_json(row["blocks"])
    name = re.sub(r"[^\w.-]+", "_", row["title"])[:80] or "document"
    text, mime = (blocks_to_md(blocks), "text/markdown") if format == "md" else (blocks_to_html(row["title"], blocks), "text/html")
    return Response(text, media_type=f"{mime}; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.{format}"',
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})

Add a Content-Disposition: attachment header so the HTML downloads and never renders inside your origin. DOCX and PDF export need python-docx and a PDF library. Your sandbox has network off, so I left them out. Add them as separate exporters behind this same route.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
