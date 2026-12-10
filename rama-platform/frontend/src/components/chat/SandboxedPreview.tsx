import { useMemo, useState } from 'react'
import DOMPurify from 'dompurify'

// Grace Mini 2 item 18 — isolated artifact preview (owner decision):
// untrusted HTML renders inside <iframe sandbox=""> (opaque origin — no
// scripts, no cookies/localStorage, no parent DOM). This is the STATIC
// preview path; script-enabled preview on a separate origin remains gated.
const MAX_HTML = 200_000

const FORBID = {
  FORBID_TAGS: ['script', 'iframe', 'object', 'embed', 'form', 'input',
    'button', 'select', 'textarea', 'link', 'meta', 'base', 'audio',
    'video', 'canvas', 'svg'],
  FORBID_ATTR: ['srcdoc', 'formaction', 'xlink:href'],
}

export function sanitizePreviewHtml(html: string): string {
  const clean = DOMPurify.sanitize(html.slice(0, MAX_HTML), FORBID)
  // second pass: strip remaining event handlers / javascript: URLs DOMPurify
  // may leave in unusual attribute positions
  return clean
    .replace(/\son\w+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi, '')
    .replace(/(href|src)\s*=\s*(["'])\s*javascript:[^"']*\2/gi, '$1="#"')
    .replace(/url\(\s*['"]?\s*javascript:[^)]*\)/gi, 'none')
}

export default function SandboxedPreview({ html, title }: {
  html: string; title?: string
}) {
  const [open, setOpen] = useState(false)
  const srcDoc = useMemo(() => sanitizePreviewHtml(html), [html])
  if (!srcDoc.trim()) return null
  return <div className="rb-preview">
    <button type="button" className="text-button" onClick={() => setOpen(o => !o)}
      aria-expanded={open}>
      {open ? 'Hide preview' : 'Preview (sandboxed, scripts disabled)'}
    </button>
    {open && <>
      <p className="muted" style={{ fontSize: 11, margin: '4px 0' }}>
        Isolated preview — scripts, forms and network fetches are disabled.
        Content is sanitized before display.
      </p>
      <iframe className="rb-preview-frame" sandbox="" title={title || 'Artifact preview'}
        srcDoc={srcDoc} />
    </>}
  </div>
}
