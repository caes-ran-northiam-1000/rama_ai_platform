# Bounded safe attachment previews

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Server-limited previews and safe client viewer.

## Rama integration review
Never inline arbitrary HTML/SVG or execute uploads. PDF download-only until viewer review. Test MIME spoofing, XSS, limits, authorization and truncation.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
8. Attachment previews: server-side limited, client-side safe

The server never ships whole files to the browser for previewing. It returns a bounded, typed preview.

python
# rama_server/v5/previews.py
from __future__ import annotations
import csv, io, json
from fastapi import APIRouter, Depends
from ..auth import User, current_user
from ..config import get_settings
from ..db import tx
from ..errors import not_found

router = APIRouter()
HEAD, MAX_ROWS, MAX_COLS, MAX_CELL = 256 * 1024, 50, 30, 200

@router.get("/api/v5/assets/{asset_id}/preview")
def preview(asset_id: str, user: User = Depends(current_user)):
    with tx() as db:
        a = db.execute("SELECT id, sha256, mime, size, name FROM assets WHERE id=? AND owner=?", (asset_id, user.id)).fetchone()
    if not a:
        raise not_found("Asset")
    base = {"id": a["id"], "name": a["name"], "mime": a["mime"], "size": a["size"]}
    if a["mime"].startswith("image/"):
        return {**base, "kind": "image"}
    if a["mime"] == "application/pdf":
        return {**base, "kind": "pdf"}                 # download only until you add a lazy pdf.js viewer
    if a["mime"] != "text/plain":
        return {**base, "kind": "unsupported"}
    with open(get_settings().asset_dir / a["sha256"], "rb") as f:
        text = f.read(HEAD).decode("utf-8", errors="replace")
    truncated, name = a["size"] > HEAD, a["name"].lower()
    if name.endswith(".csv"):
        try:
            rows = [[c[:MAX_CELL] for c in r[:MAX_COLS]] for _, r in zip(range(MAX_ROWS + 1), csv.reader(io.StringIO(text)))]
            return {**base, "kind": "csv", "rows": rows[:MAX_ROWS], "truncated": truncated or len(rows) > MAX_ROWS}
        except csv.Error:
            pass
    if name.endswith(".json") and not truncated:
        try:
            return {**base, "kind": "json", "text": json.dumps(json.loads(text), indent=2, ensure_ascii=False)[:20_000]}
        except ValueError:
            pass
    return {**base, "kind": "text", "text": text[:20_000], "truncated": truncated or len(text) > 20_000}
tsx
// src/components/panel/AttachmentViewer.tsx
import { useEffect, useState } from 'react'
import { z } from 'zod'
import { api } from '../../lib/api/client'
import AssetImage from '../chat/AssetImage'

const Base = { id: z.string(), name: z.string(), mime: z.string(), size: z.number() }
const Preview = z.discriminatedUnion('kind', [
  z.object({ ...Base, kind: z.literal('image') }),
  z.object({ ...Base, kind: z.literal('pdf') }),
  z.object({ ...Base, kind: z.literal('unsupported') }),
  z.object({ ...Base, kind: z.literal('text'), text: z.string(), truncated: z.boolean() }),
  z.object({ ...Base, kind: z.literal('json'), text: z.string() }),
  z.object({ ...Base, kind: z.literal('csv'), rows: z.array(z.array(z.string())), truncated: z.boolean() }),
])

export default function AttachmentViewer({ assetId }: { assetId: string }) {
  const [p, setP] = useState<z.infer<typeof Preview> | null>(null)
  const [err, setErr] = useState(false)
  useEffect(() => {
    setP(null); setErr(false)
    api(`/api/v5/assets/${encodeURIComponent(assetId)}/preview`, Preview).then(setP).catch(() => setErr(true))
  }, [assetId])
  if (err) return <p role="alert">This file could not be previewed.</p>
  if (!p) return <div className="skeleton" role="status" aria-label="Loading preview" />
  return (
    <figure>
      <figcaption>{p.name} · {(p.size / 1024).toFixed(1)} KB · <a href={`/api/v5/assets/${encodeURIComponent(p.id)}`} download>Download</a></figcaption>
      {p.kind === 'image' && <AssetImage assetId={p.id} alt={p.name} />}
      {(p.kind === 'text' || p.kind === 'json') && <pre tabIndex={0} style={{ overflow: 'auto', maxHeight: '60vh' }}>{p.text}</pre>}
      {p.kind === 'csv' && (
        <div className="table-scroll" role="region" aria-label={`Preview of ${p.name}`} tabIndex={0}>
          <table>
            <thead><tr>{p.rows[0]?.map((c, i) => <th scope="col" key={i}>{c}</th>)}</tr></thead>
            <tbody>{p.rows.slice(1).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
          </table>
        </div>
      )}
      {('truncated' in p && p.truncated) && <p role="note">Showing the beginning of this file.</p>}
      {p.kind === 'pdf' && <p role="note">PDF preview is not available yet. Use Download.</p>}
      {p.kind === 'unsupported' && <p role="note">This file type cannot be previewed.</p>}
    </figure>
  )
}

The extension decides CSV and JSON handling, so a file named .csv with other content falls back to plain text instead of failing. The preview is bounded, so a huge upload costs the same as a small one.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
