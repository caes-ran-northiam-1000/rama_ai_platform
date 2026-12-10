import { useEffect, useMemo, useState } from 'react'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import { api } from '../../lib/api/client'
import type { RichBlock } from '../../types'

// Object library (Workspace doc): the conversation is the spine; durable
// objects get their own surface. v2 merges two sources:
//  - /api/v5/artifacts: persisted capability assets across ALL threads
//    (asset_id, media_type, byte_size, caption, filename, locator,
//    created_at — the object envelope)
//  - active thread's typed blocks (things not yet persisted/visible)

interface ObjItem {
  key: string
  kind: string
  title: string
  src?: string
  download?: string
  caption?: string
  meta?: string
}

interface ArtifactRow {
  asset_id: string
  media_type?: string
  byte_size?: number
  caption?: string
  filename?: string
  kind?: string
  created_at?: number
  url?: string
  locator?: Record<string, unknown>
}

function fmtBytes(n?: number): string {
  if (!n) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

function fromArtifact(a: ArtifactRow): ObjItem {
  const isImg = (a.media_type || '').startsWith('image/')
  return {
    key: `asset-${a.asset_id}`,
    kind: isImg ? 'image' : (a.kind || 'file'),
    title: String(a.caption || a.filename || a.asset_id).slice(0, 80),
    src: isImg ? a.url : undefined,
    download: a.url,
    caption: a.caption || '',
    meta: [a.filename, fmtBytes(a.byte_size)].filter(Boolean).join(' · '),
  }
}

function collect(blocks: RichBlock[] | undefined, out: ObjItem[]) {
  for (const b of blocks ?? []) {
    const d = (b.data ?? {}) as Record<string, unknown>
    const items = Array.isArray(d.items) ? d.items as Record<string, unknown>[] : []
    for (const it of items) {
      const src = String(it.src ?? '')
      if (!src) continue
      out.push({
        key: `${b.block_id}-${String(it.asset_id ?? src)}`,
        kind: b.type === 'gallery' ? 'image' : b.type,
        title: String(it.caption || it.alt || 'image'),
        src, download: src,
        caption: String(it.caption || ''),
      })
    }
    const dl = String(d.download_url || d.src || '')
    if (!items.length && dl) {
      out.push({
        key: b.block_id,
        kind: b.type,
        title: String(d.title || b.text || 'artifact').slice(0, 80),
        src: dl, download: dl,
        caption: String(d.format || ''),
      })
    }
  }
}

export default function ObjectLibrary() {
  const a = useAppActions()
  const st = useAppState(s => ({ messages: s.messages }))
  
  const [open, setOpen] = useState(false)
  const [persisted, setPersisted] = useState<ArtifactRow[]>([])
  useEffect(() => {
    let live = true
    void api.v5artifacts.list().then(r => {
      if (live) setPersisted(((r as { artifacts?: ArtifactRow[] })
        .artifacts ?? []))
    }).catch(() => { /* endpoint unavailable — thread blocks still show */ })
    return () => { live = false }
  }, [st.messages.length])
  const threadHasObjects = useMemo(() => {
    const probe: ObjItem[] = []
    for (const m of st.messages) collect(m.blocks, probe)
    return probe.length > 0
  }, [st.messages])
  const items = useMemo(() => {
    const out: ObjItem[] = threadHasObjects
      ? persisted.map(fromArtifact) : []
    for (const m of st.messages) collect(m.blocks, out)
    const seen = new Set<string>()
    return out.filter(i => {
      const k = i.download || i.key
      if (seen.has(k)) return false
      seen.add(k)
      return true
    })
  }, [st.messages, persisted])
  if (!items.length || !threadHasObjects) return null
  return <div className="object-library">
    <button className="obj-lib-toggle" onClick={() => setOpen(o => !o)}
      aria-expanded={open}>
      <span className="obj-lib-dot" aria-hidden />{items.length}
    </button>
    {open && <div className="obj-lib-grid">
      {items.map(i => <a key={i.key} className="obj-lib-item"
        href={i.download} download={i.title !== 'image' ? i.title : undefined}>
        {i.src && /\.(png|jpe?g|webp|gif)$/i.test(i.src)
          ? <img src={i.src} alt={i.title} loading="lazy" />
          : <span className="obj-lib-icon">{i.kind.slice(0, 4).toUpperCase()}</span>}
        <span className="obj-lib-title">{i.title}</span>
        {i.meta && <span className="obj-lib-meta">{i.meta}</span>}
      </a>)}
    </div>}
  </div>
}
