import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import './artifact-widget.css'

// ArtifactWidget — consistent chrome for every generated artifact:
// typed icon + title + format/size badges in a header, a ⋯ options menu
// (download / copy link / copy id), and the type-specific preview below.
// Used by RichBlocks for artifact + media block kinds.

export type ArtifactKind =
  | 'pdf' | 'docx' | 'pptx' | 'xlsx' | 'csv'
  | 'audio' | 'video' | 'image'
  | 'chart' | 'diagram' | 'code' | 'file' | 'generic'

const KIND_META: Record<ArtifactKind, { label: string; icon: string }> = {
  pdf:     { label: 'PDF',      icon: '📄' },
  docx:    { label: 'Document', icon: '📝' },
  pptx:    { label: 'Slides',   icon: '📊' },
  xlsx:    { label: 'Spreadsheet', icon: '📈' },
  csv:     { label: 'Data',     icon: '📋' },
  audio:   { label: 'Audio',    icon: '🔊' },
  video:   { label: 'Video',    icon: '🎬' },
  image:   { label: 'Image',    icon: '🖼' },
  chart:   { label: 'Chart',    icon: '📈' },
  diagram: { label: 'Diagram',  icon: '🧭' },
  code:    { label: 'Code',     icon: '⌘' },
  file:    { label: 'File',     icon: '📎' },
  generic: { label: 'Artifact', icon: '◇' },
}

function fmtFromMime(mime: string): ArtifactKind {
  const m = mime.toLowerCase()
  if (m.includes('pdf')) return 'pdf'
  if (m.includes('word') || m.includes('document')) return 'docx'
  if (m.includes('presentation') || m.includes('powerpoint')) return 'pptx'
  if (m.includes('spreadsheet') || m.includes('excel')) return 'xlsx'
  if (m.includes('csv')) return 'csv'
  if (m.startsWith('audio')) return 'audio'
  if (m.startsWith('video')) return 'video'
  if (m.startsWith('image')) return 'image'
  if (m.includes('json') || m.includes('javascript') || m.includes('python')) return 'code'
  return 'file'
}

function fmtBytes(n?: number): string {
  if (typeof n !== 'number' || !isFinite(n) || n <= 0) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

export interface ArtifactWidgetProps {
  kind?: ArtifactKind | string
  title: string
  format?: string
  mime?: string
  bytes?: number
  downloadUrl?: string
  artifactId?: string
  /** type-specific preview/body — media element, sandboxed html, chart, etc. */
  children?: ReactNode
}

export default function ArtifactWidget({
  kind, title, format, mime, bytes, downloadUrl, artifactId, children,
}: ArtifactWidgetProps) {
  const [menuOpen, setMenuOpen] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!menuOpen) return
    const close = (e: MouseEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) setMenuOpen(false)
    }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenuOpen(false) }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', esc)
    }
  }, [menuOpen])

  const resolved: ArtifactKind =
    (kind && kind in KIND_META ? kind as ArtifactKind : undefined)
    ?? (mime ? fmtFromMime(mime) : 'generic')
  const meta = KIND_META[resolved]
  const fmtLabel = (format || resolved).toUpperCase()
  const size = fmtBytes(bytes)

  const copy = async (text: string, what: string) => {
    try { await navigator.clipboard.writeText(text); setMenuOpen(false) }
    catch { /* clipboard unavailable */ }
    void what
  }

  const actions: { label: string; run: () => void; disabled?: boolean }[] = []
  if (downloadUrl) actions.push({
    label: 'Download',
    run: () => { const a = document.createElement('a'); a.href = downloadUrl; a.download = title; a.click() },
  })
  if (downloadUrl) actions.push({ label: 'Copy link', run: () => void copy(downloadUrl, 'link') })
  if (artifactId) actions.push({ label: 'Copy artifact ID', run: () => void copy(artifactId, 'id') })
  if (!actions.length) actions.push({ label: 'Copy title', run: () => void copy(title, 'title') })

  return (
    <figure className={`aw aw-${resolved}`} aria-label={`${meta.label}: ${title}`}>
      <figcaption className="aw-head">
        <span className="aw-icon" aria-hidden="true">{meta.icon}</span>
        <span className="aw-title" title={title}>{title}</span>
        <span className="aw-badges">
          <span className="aw-badge">{fmtLabel}</span>
          {size && <span className="aw-badge aw-size">{size}</span>}
        </span>
        <span className="aw-menu" ref={menuRef}>
          <button
            type="button"
            className="aw-menu-btn"
            aria-label={`Options for ${title}`}
            aria-expanded={menuOpen}
            aria-haspopup="menu"
            onClick={() => setMenuOpen(v => !v)}
          >⋯</button>
          {menuOpen && (
            <div className="aw-menu-pop" role="menu">
              {actions.map(a => (
                <button
                  key={a.label}
                  type="button"
                  role="menuitem"
                  disabled={a.disabled}
                  onClick={a.run}
                >{a.label}</button>
              ))}
            </div>
          )}
        </span>
      </figcaption>
      {children && <div className="aw-body">{children}</div>}
    </figure>
  )
}
