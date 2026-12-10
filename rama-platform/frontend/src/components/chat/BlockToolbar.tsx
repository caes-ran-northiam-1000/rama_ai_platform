import { useEffect, useRef, useState, type Dispatch, type RefObject, type SetStateAction } from 'react'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import type { Artifact } from '../../types'

// FNV-1a 32-bit hex — stable id for a (lang, body) block pair. Computed in
// RichBlock and threaded into artifact specs for future scroll-to-source.
export function blockIdFor(lang: string, code: string): string {
  const s = `${lang}\n${code}`
  let h = 0x811c9dc5
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) }
  return (h >>> 0).toString(16).padStart(8, '0')
}

// map a fence language onto the Artifact kind union
export function artifactKindFor(lang: string): Artifact['kind'] {
  if (lang === 'chart') return 'chart'
  if (lang === 'mermaid' || lang === 'ascii') return 'diagram'
  return 'document' // math / math-fence / anything else
}

// langs whose rendered output contains an <svg> we can rasterize
const IMAGE_LANGS = new Set(['chart', 'mermaid'])

function cssVar(name: string, fallback: string) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}

// same serialize→canvas→PNG pattern as blocks/ChartImpl.tsx (kept local so the
// toolbar doesn't eagerly pull the recharts chunk)
async function svgToPngBlob(svg: SVGSVGElement): Promise<Blob | null> {
  const { width, height } = svg.getBoundingClientRect()
  if (!width || !height) return null
  let src = new XMLSerializer().serializeToString(svg)
  if (!src.includes('xmlns=')) src = src.replace('<svg', '<svg xmlns="http://www.w3.org/2000/svg"')
  const url = URL.createObjectURL(new Blob([src], { type: 'image/svg+xml;charset=utf-8' }))
  try {
    const img = new Image()
    await new Promise<void>((res, rej) => { img.onload = () => res(); img.onerror = rej; img.src = url })
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(width * 2)
    canvas.height = Math.round(height * 2)
    const ctx = canvas.getContext('2d')
    if (!ctx) return null
    ctx.fillStyle = cssVar('--surface', '#ffffff')
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
    return await new Promise<Blob | null>(res => canvas.toBlob(res, 'image/png'))
  } finally {
    URL.revokeObjectURL(url)
  }
}

function flash(set: Dispatch<SetStateAction<'' | 'source' | 'image'>>, which: 'source' | 'image') {
  set(which)
  setTimeout(() => set(cur => (cur === which ? '' : cur)), 1400)
}

export function BlockToolbar({ code, lang, blockId, root }: {
  code: string
  lang: string
  blockId: string
  root: RefObject<HTMLElement | null>
}) {
  const app = useAppActions()
  const st = useAppState(s => ({ activeThreadId: s.activeThreadId }))
  
  const [expanded, setExpanded] = useState(false)
  const [done, setDone] = useState<'' | 'source' | 'image'>('')
  const dlgRef = useRef<HTMLDialogElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const canImage = IMAGE_LANGS.has(lang)

  // sync the <dialog> element with `expanded`; clones the rendered block DOM
  // into the modal (React doesn't manage the clone — preview only)
  useEffect(() => {
    const d = dlgRef.current
    if (!d) return
    if (expanded && !d.open) {
      const src = root.current?.querySelector('.rich-in') ?? root.current?.firstElementChild
      if (bodyRef.current && src) bodyRef.current.replaceChildren(src.cloneNode(true))
      d.showModal()
    } else if (!expanded && d.open) {
      d.close()
    }
  }, [expanded, root])

  const copySource = () => {
    void navigator.clipboard.writeText(code)
      .then(() => flash(setDone, 'source'))
      .catch(() => app.showToast('Clipboard access is unavailable in this browser.'))
  }

  const copyImage = async () => {
    const svg = root.current?.querySelector('.rich-in svg') as SVGSVGElement | null
    if (!svg) { app.showToast('No rendered image found for this block.'); return }
    try {
      const blob = await svgToPngBlob(svg)
      if (!blob) return
      if (navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
        try {
          await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])
          flash(setDone, 'image')
          return
        } catch { /* fall through to download */ }
      }
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = `${lang}-${blockId}.png`
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 4000)
    } catch { /* export is best-effort */ }
  }

  const ask = () => {
    const quote = `> [block: ${lang} — ${code.replace(/\s+/g, ' ').trim().slice(0, 80)}]\n\n`
    // 'new' is the Composer's draft key when no thread is active yet
    app.setDraft(st.activeThreadId ?? 'new', quote)
    app.setView('chat')
  }

  const saveArtifact = () => {
    let title = `${lang} block`
    try {
      const parsed = JSON.parse(code) as { title?: unknown }
      if (typeof parsed?.title === 'string' && parsed.title.trim()) title = parsed.title.trim()
    } catch { /* non-JSON block source */ }
    void app.createBlockArtifact({
      kind: artifactKindFor(lang),
      title,
      spec: { blockId, lang, code },
    })
  }

  return <>
    <div className="block-toolbar" role="toolbar" aria-label="Block actions">
      <button type="button" onClick={() => setExpanded(true)}>Expand</button>
      <button type="button" onClick={copySource}>{done === 'source' ? 'Copied' : 'Copy source'}</button>
      {canImage && <button type="button" onClick={() => void copyImage()}>{done === 'image' ? 'Copied' : 'Copy as image'}</button>}
      <button type="button" onClick={ask}>Ask about this</button>
      <button type="button" onClick={() => app.saveInsight(code)}>Save insight</button>
      <button type="button" onClick={saveArtifact}>Save as artifact</button>
    </div>
    <dialog
      ref={dlgRef}
      className="block-dialog"
      aria-label={`Expanded ${lang} block`}
      onClose={() => setExpanded(false)}
      onClick={e => { if (e.target === e.currentTarget) setExpanded(false) }}
    >
      <div className="block-dialog-head">
        <strong>{lang} · {blockId}</strong>
        <button type="button" onClick={() => setExpanded(false)}>Close</button>
      </div>
      <div className="block-dialog-body" ref={bodyRef} />
    </dialog>
  </>
}
