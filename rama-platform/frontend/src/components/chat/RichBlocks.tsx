// RG-00.2 — universal rich block renderer.
// canonical block type -> validated data -> registered component -> UI.
// Unknown/malformed blocks degrade to a safe fallback; nothing here
// executes model-provided code — rich types reuse the existing fenced
// block components (mermaid/chart/math/ascii) which already sanitize.
import { Component, memo, useCallback, useEffect, useMemo, useRef, useState,
  type ComponentType, type ReactNode } from 'react'
import DOMPurify from 'dompurify'
import type { RichBlock } from '../../types'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import Markdown, { type SourceLookup } from './Markdown'
import { fenceRegistry } from './Markdown'
import './fences'
import type { FenceProps } from './RichBlock'
import { rescueAll } from '../../artifacts/rescue'
import InteractiveTable from './InteractiveTable'
import ChemBlock from './blocks/ChemBlock'
import SandboxedPreview from './SandboxedPreview'
import ArtifactWidget from './ArtifactWidget'
import './rich-content.css'

// citation/source lookup for embedded markdown — same contract the
// streaming path uses (openSource -> existing source reader).
function useMdLookup(): SourceLookup {
  const app = useAppActions()
  const ref = useRef(app); ref.current = app
  const open = useCallback((id: string, q?: string) => ref.current.openSource(id, q), [])
  const find = useCallback((id: string) => ref.current.sources.find(s => s.id === id), [])
  return useMemo(() => ({ open, find }), [open, find])
}

function Md({ text, complete = true }: { text: string; complete?: boolean }) {
  const lookup = useMdLookup()
  return <Markdown source={text} lookup={lookup} complete={complete} />
}

function RichCode({ block }: { block: RichBlock }) {
  const language = str(block.data, 'lang').toLowerCase()
  const fenced = `\`\`\`${language}\n${block.text}\n\`\`\``
  const rescued = useMemo(() => language === 'json' ? rescueAll(fenced) : fenced,
    [fenced, language])
  if (language === 'json' && rescued !== fenced) return <Md text={rescued} />
  return <CodeBlock block={block} />
}

// Markdown-family block types render through the existing streaming-
// safe Markdown pipeline (headings/lists/tables/code/citations).
const MD_TYPES = new Set([
  'markdown', 'heading', 'paragraph', 'callout', 'divider',
  'footnote', 'list', 'definition_list', 'details',
])

/** True when a block is prose/markdown-family (safe to render from `content`). */
export const isMarkdownBlockType = (type: string) => MD_TYPES.has(type)

// canonical type -> fence language for the existing rich block components
const FENCE_MAP: Record<string, string> = {
  code: 'code', chart: 'chart', mermaid: 'mermaid', math: 'math',
  ascii: 'ascii', diff: 'diff'
}

function str(d: Record<string, unknown> | undefined, k: string): string {
  const v = d?.[k]
  return typeof v === 'string' ? v : ''
}

function escapeCode(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function Callout({ kind, text, code, taskState }: {
  kind: string; text: string; code?: string; taskState?: string
}) {
  const pending = taskState === 'running'
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    if (!pending) return
    const t0 = Date.now()
    const id = setInterval(() => setElapsed((Date.now() - t0) / 1000), 500)
    return () => clearInterval(id)
  }, [pending])
  return <div className={`callout callout-${kind || 'info'}${pending ? ' callout-pending' : ''}`}>
    {pending ? <span className="callout-spinner" aria-hidden /> : null}
    <Md text={text} />
    {pending ? (
      <span className="callout-elapsed">{elapsed.toFixed(0)}s</span>
    ) : null}
    {code ? <div className="callout-code">{code}</div> : null}
    {taskState && taskState !== 'completed' && !pending ? (
      <div className="callout-state">{taskState}</div>) : null}
  </div>
}

function TableBlock({ data }: { data: Record<string, unknown> }) {
  // structured table data: {columns:[], rows:[[]]} — render safely
  const cols = Array.isArray(data.columns) ? data.columns.map(String) : []
  const rows = Array.isArray(data.rows) ? data.rows : []
  return <InteractiveTable label={str(data, 'title') || 'Table'}
    columns={cols} rows={rows.map(row => Array.isArray(row) ? row as (string | number | null)[] : [row as string])} />
}

interface AssetItem {
  asset_id?: string; src?: string; alt?: string; caption?: string
  media_type?: string; width?: number; height?: number
  provenance?: { kind?: string; locator?: Record<string, unknown> }
}

function AssetCard({ item }: { item: AssetItem }) {
  const src = item.src
  const [failed, setFailed] = useState(false)
  const [zoom, setZoom] = useState(1)
  const locator = item.provenance?.locator ?? {}
  const locLabel = locator.page ? `p.${locator.page}`
    : locator.line ? `L${locator.line}`
    : locator.record_id ? `rec ${locator.record_id}` : ''
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open) return
    const key = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false) }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [open])
  if (!src || failed) {
    return <div className="rb-image rb-image-missing muted">
      Image unavailable{locLabel ? ` (${locLabel})` : ''}</div>
  }
  return <figure className="rb-image">
    <button type="button" onClick={() => setOpen(true)} className="rb-image-link" aria-label={`Inspect ${item.alt || item.caption || 'image'}`}>
      <img src={src} alt={item.alt || 'record image'} loading="lazy"
        onError={() => setFailed(true)} />
    </button>
    {(item.caption || locLabel) && <figcaption>
      {item.caption || item.alt || 'record image'}
      {locLabel && <span className="rb-loc"> · {locLabel}</span>}
      <span className="rb-actions">
        {src && <a href={src} download={item.caption || 'image'}
          className="rb-action">Download</a>}
        {(item.caption || item.alt) && <button type="button"
          className="rb-action" onClick={() => void navigator.clipboard
            ?.writeText(String(item.caption || item.alt))}>
          Copy caption</button>}
      </span>
    </figcaption>}
    {open && <div className="rb-lightbox" role="dialog" aria-modal="true" aria-label="Image preview" onClick={() => setOpen(false)}>
      <button type="button" className="rb-lightbox-close" onClick={() => setOpen(false)} aria-label="Close image preview">×</button>
      <div className="rb-lightbox-content" onClick={event => event.stopPropagation()}>
        <div className="rb-lightbox-tools"><button type="button" onClick={() => setZoom(value => Math.max(1, value - .25))} aria-label="Zoom out">−</button>
          <span>{Math.round(zoom * 100)}%</span><button type="button" onClick={() => setZoom(value => Math.min(3, value + .25))} aria-label="Zoom in">+</button>
          <button type="button" onClick={() => setZoom(1)}>Reset</button></div>
        <img src={src} alt={item.alt || item.caption || 'image preview'} style={{ transform: `scale(${zoom})` }} />
      </div>
      {(item.caption || locLabel) && <p>{item.caption || item.alt}{locLabel && ` · ${locLabel}`}</p>}
    </div>}
  </figure>
}

function ImageBlock({ data }: { data: Record<string, unknown> }) {
  const items = Array.isArray(data.items) ? data.items as AssetItem[] : null
  if (items?.length) {
    return <div className={items.length > 1 ? 'rb-gallery' : ''}>
      {items.map((it, i) => <AssetCard key={it.asset_id ?? i} item={it} />)}
    </div>
  }
  const src = str(data, 'src') || str(data, 'url')
  if (!src) return <div className="rb-fallback muted">Image unavailable</div>
  return <AssetCard item={{ src, alt: str(data, 'alt'), caption: str(data, 'caption') }} />
}

function PropertyCard({ data }: { data: Record<string, unknown> }) {
  const entries = Object.entries(data).filter(([, v]) =>
    ['string', 'number', 'boolean'].includes(typeof v))
  if (!entries.length) return null
  return <dl className="rb-props">
    {entries.map(([k, v]) => <div key={k} className="rb-prop">
      <dt>{k}</dt><dd>{String(v)}</dd>
    </div>)}
  </dl>
}

function CodeBlock({ block }: { block: RichBlock }) {
  const lang = str(block.data, 'lang') || str(block.data, 'language') || ''
  const code = block.text || str(block.data, 'code')
  // The backend sometimes emits the whole prose answer as a `code` block
  // tagged markdown/md. Render that as conversation markdown, not source.
  const prose = ['markdown', 'md'].includes(lang.toLowerCase())
  const [copied, setCopied] = useStateSafe(false)
  const [highlighted, setHighlighted] = useState('')
  useEffect(() => {
    let active = true
    if (!code || code.length > 200_000 || prose) { setHighlighted(''); return }
    void Promise.all([
      import('highlight.js/lib/core'), import('highlight.js/lib/languages/bash'),
      import('highlight.js/lib/languages/c'), import('highlight.js/lib/languages/cpp'),
      import('highlight.js/lib/languages/css'), import('highlight.js/lib/languages/diff'),
      import('highlight.js/lib/languages/go'), import('highlight.js/lib/languages/java'),
      import('highlight.js/lib/languages/javascript'), import('highlight.js/lib/languages/json'),
      import('highlight.js/lib/languages/markdown'), import('highlight.js/lib/languages/python'),
      import('highlight.js/lib/languages/rust'), import('highlight.js/lib/languages/sql'),
      import('highlight.js/lib/languages/typescript'), import('highlight.js/lib/languages/xml'),
      import('highlight.js/lib/languages/yaml'),
    ]).then(([core, ...languages]) => {
      const hljs = core.default
      const names = ['bash', 'c', 'cpp', 'css', 'diff', 'go', 'java', 'javascript', 'json', 'markdown', 'python', 'rust', 'sql', 'typescript', 'xml', 'yaml']
      names.forEach((name, i) => hljs.registerLanguage(name, languages[i]!.default))
      const aliases: Record<string, string> = { js: 'javascript', jsx: 'javascript', ts: 'typescript', tsx: 'typescript', py: 'python', sh: 'bash', yml: 'yaml', h: 'c', hpp: 'cpp', patch: 'diff', md: 'markdown' }
      const selected = aliases[lang.toLowerCase()] ?? lang.toLowerCase()
      const result = selected && hljs.getLanguage(selected)
        ? hljs.highlight(code, { language: selected, ignoreIllegals: true })
        : hljs.highlightAuto(code)
      if (active) setHighlighted(DOMPurify.sanitize(result.value, { ALLOWED_TAGS: ['span'], ALLOWED_ATTR: ['class'] }))
    }).catch(() => { if (active) setHighlighted('') })
    return () => { active = false }
  }, [code, lang, prose])
  if (prose) return <Md text={code} complete={block.state === 'complete'} />
  const lineCount = Math.max(1, code.split('\n').length)
  return <div className="rb-code">
    <div className="rb-code-head">
      <span className="rb-code-lang">{lang || 'text'}</span>
      <button className="rb-copy" onClick={() => {
        void navigator.clipboard?.writeText(code).then(() => {
          setCopied(true); setTimeout(() => setCopied(false), 1500)
        }).catch(() => undefined)
      }}>{copied ? 'Copied' : 'Copy'}</button>
    </div>
    <div className="rb-code-body"><div className="rb-line-numbers" aria-hidden="true">{Array.from({ length: lineCount }, (_, i) => <span key={i}>{i + 1}</span>)}</div>
      <pre><code className={lang ? `language-${lang}` : undefined} dangerouslySetInnerHTML={{ __html: highlighted || escapeCode(code) }} /></pre>
    </div>
  </div>
}

// tiny useState shim kept local so the memoized block stays simple
function useStateSafe<T>(v: T): [T, (x: T) => void] { return useState(v) }

function UnknownBlock({ block }: { block: RichBlock }) {
  const orig = str(block.data, '_original_type')
  return <details className="rb-unknown">
    <summary>Unsupported content{orig ? ` (${orig})` : ''}</summary>
    {block.text && <pre className="rb-unknown-text">{block.text.slice(0, 4000)}</pre>}
  </details>
}

// ---- RG-C: remaining canonical types — honest read-only renderers ----
// GenUI controls render as labeled previews only: no action contract
// exists yet, so nothing here fabricates interactivity.

function DataGrid({ data }: { data: Record<string, unknown> }) {
  const cols = Array.isArray(data.columns) ? data.columns.map(String) : []
  const rows = Array.isArray(data.rows) ? data.rows : []
  return <InteractiveTable label="Data grid" columns={cols} rows={rows.map(row => Array.isArray(row) ? row as (string | number | null)[] : [row as string])} />
}

function DiffBlock({ block }: { block: RichBlock }) {
  const lines = block.text.split('\n')
  return <div className="rb-diff" role="region" aria-label="Code diff">
    {lines.map((line, i) => <div key={i} className={`rb-diff-line ${line.startsWith('+') ? 'added' : line.startsWith('-') ? 'removed' : line.startsWith('@@') ? 'hunk' : ''}`}>
      <span aria-hidden="true">{line.startsWith('+') ? '+' : line.startsWith('-') ? '−' : ' '}</span><code>{line}</code>
    </div>)}
  </div>
}

function MediaBlock({ data, kind }: { data: Record<string, unknown>;
    kind: 'audio' | 'video' | 'document' }) {
  const src = str(data, 'src') || str(data, 'url')
  const title = str(data, 'title') || str(data, 'name') || kind
  const caption = str(data, 'caption')
  if (!src) {
    return <div className="rb-media rb-media-missing muted">
      {kind === 'document' ? 'Document' : kind} unavailable
      {str(data, 'asset_id') ? ` (asset ${str(data, 'asset_id')})` : ''}
    </div>
  }
  const mime = str(data, 'content_type') || str(data, 'mime')
  const widgetKind = kind === 'document' ? 'file' : kind
  if (kind === 'audio') {
    return <ArtifactWidget kind="audio" title={title} mime={mime}
      downloadUrl={src} artifactId={str(data, 'asset_id') || str(data, 'id')}>
      <audio controls preload="none" src={src} style={{ width: '100%' }} />
      {caption && <div className="muted" style={{ fontSize: '0.8rem', marginTop: '0.3rem' }}>{caption}</div>}
    </ArtifactWidget>
  }
  if (kind === 'video') {
    return <ArtifactWidget kind="video" title={title} mime={mime}
      downloadUrl={src} artifactId={str(data, 'asset_id') || str(data, 'id')}>
      <video controls preload="metadata" src={src} style={{ width: '100%', borderRadius: 6 }} />
      {caption && <div className="muted" style={{ fontSize: '0.8rem', marginTop: '0.3rem' }}>{caption}</div>}
    </ArtifactWidget>
  }
  // document: artifact widget with open/download/copy actions
  return <ArtifactWidget kind="file" title={title} mime={mime}
    format={str(data, 'format') || undefined}
    downloadUrl={src} artifactId={str(data, 'asset_id') || str(data, 'id')}>
    <a className="rb-doc-link" href={src} target="_blank" rel="noreferrer">
      Open {title}</a>
    {caption && <span className="muted"> {caption}</span>}
  </ArtifactWidget>
}

function NotationBlock({ block, label }: { block: RichBlock;
    label: string }) {
  // chem/music have no dedicated renderer — honest text preview, never
  // silently dropped or fake-rendered.
  return <details className="rb-notation">
    <summary>{label} content</summary>
    {block.text && <pre className="rb-unknown-text">{block.text.slice(0, 4000)}</pre>}
  </details>
}

function GenUIBlock({ block, label }: { block: RichBlock; label: string }) {
  // Read-only preview: the value/state is shown, controls are disabled —
  // there is no backend action contract for GenUI yet.
  const val = str(block.data, 'value') || str(block.data, 'label') ||
    block.text
  return <div className="rb-genui muted" aria-label={`${label} (preview only)`}>
    <span className="rb-genui-tag">{label} · preview only</span>
    {val && <span className="rb-genui-val">{val.slice(0, 200)}</span>}
  </div>
}

function ArtifactBlock({ block }: { block: RichBlock }) {
  const title = str(block.data, 'title') || block.text || 'Artifact'
  const id = str(block.data, 'artifact_id') || str(block.data, 'id')
  const html = str(block.data, 'html') || str(block.data, 'content')
  const dl = str(block.data, 'download_url') || str(block.data, 'src')
  const fmt = str(block.data, 'format')
  const bytes = block.data?.bytes as number | undefined
  return <ArtifactWidget kind={fmt || 'file'} title={title} format={fmt || undefined}
    mime={str(block.data, 'mime') || str(block.data, 'content_type') || undefined}
    bytes={bytes} downloadUrl={dl || undefined} artifactId={id || undefined}>
    {html && <SandboxedPreview html={html} title={title} />}
    {!html && dl && <a className="rb-doc-link" href={dl}
      download={title !== 'Artifact' ? title : undefined}>Download {title}</a>}
  </ArtifactWidget>
}

// registry: canonical type -> renderer. Extend here; Chat never changes.
const REGISTRY: Record<string, (b: RichBlock) => ReactNode> = {
  markdown: b => <Md text={b.text} />,
  heading: b => <Md text={b.text} />,
  paragraph: b => <Md text={b.text} />,
  callout: b => <Callout kind={str(b.data, 'kind') || 'info'} text={b.text}
    code={str(b.data, 'code') || undefined}
    taskState={str(b.data, 'task_state') || undefined} />,
  divider: () => <hr className="rb-divider" />,
  footnote: b => <Md text={b.text} />,
  list: b => <Md text={b.text} />,
  definition_list: b => <Md text={b.text} />,
  details: b => <Md text={b.text} />,
  table: b => <TableBlock data={b.data ?? {}} />,
  property_card: b => <PropertyCard data={b.data ?? {}} />,
  code: b => <RichCode block={b} />,
  chart: b => <FenceRender b={b} lang="chart" />,
  mermaid: b => <FenceRender b={b} lang="mermaid" />,
  math: b => <FenceRender b={b} lang="math" />,
  ascii: b => <FenceRender b={b} lang="ascii" />,
  diff: b => <DiffBlock block={b} />,
  image: b => <ImageBlock data={b.data ?? {}} />,
  gallery: b => <ImageBlock data={b.data ?? {}} />,
  citation: b => <Md text={b.text} />,
  sources: b => <Md text={b.text} />,
  warning: b => <Callout kind="warning" text={b.text} />,
  task_status: b => <div className="rb-task muted">{b.text || 'Task update'}</div>,
  // RG-C coverage completion — every remaining protocol type has an
  // explicit disposition (no silent fallback to unknown).
  data_grid: b => <DataGrid data={b.data ?? {}} />,
  document: b => <MediaBlock data={b.data ?? {}} kind="document" />,
  audio: b => <MediaBlock data={b.data ?? {}} kind="audio" />,
  video: b => <MediaBlock data={b.data ?? {}} kind="video" />,
  chem: b => <ChemBlock block={b} />,
  music: b => <NotationBlock block={b} label="Music notation" />,
  artifact: b => <ArtifactBlock block={b} />,
  button: b => <GenUIBlock block={b} label="Button" />,
  input: b => <GenUIBlock block={b} label="Input" />,
  textarea: b => <GenUIBlock block={b} label="Text area" />,
  checkbox: b => <GenUIBlock block={b} label="Checkbox" />,
  radio: b => <GenUIBlock block={b} label="Radio" />,
  select: b => <GenUIBlock block={b} label="Select" />,
  slider: b => <GenUIBlock block={b} label="Slider" />,
  date: b => <GenUIBlock block={b} label="Date" />,
  form: b => <GenUIBlock block={b} label="Form" />,
  calculator: b => <GenUIBlock block={b} label="Calculator" />,
  quiz: b => <GenUIBlock block={b} label="Quiz" />,
  flashcards: b => <GenUIBlock block={b} label="Flashcards" />,
  widget: b => <GenUIBlock block={b} label="Widget" />,
  map: b => <GenUIBlock block={b} label="Map" />,
  unknown: b => <UnknownBlock block={b} />,
}

function FenceRender({ b, lang }: { b: RichBlock; lang: string }) {
  const def = fenceRegistry[lang]
  if (!def) return <pre className="rb-pre">{b.text}</pre>
  const Comp = def.component as ComponentType<FenceProps>
  return <Comp code={b.text} lang={lang} complete={b.state === 'complete'} />
}

// RG-C §4.5: per-block error isolation — a renderer crash degrades to an
// honest fallback and never takes down sibling blocks or the message.
class BlockErrorBoundary extends Component<
  { children: ReactNode; type: string },
  { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidUpdate(prev: { type: string }) {
    if (prev.type !== this.props.type) this.setState({ failed: false })
  }
  render() {
    if (this.state.failed) {
      return <div className="rb rb-render-fail muted">
        This {this.props.type} block could not be displayed.</div>
    }
    return this.props.children
  }
}

const RichBlockView = memo(function RichBlockView({ block }: { block: RichBlock }) {
  const render = REGISTRY[block.type] ?? REGISTRY.unknown!
  return <div className={`rb rb-${block.type} rb-state-${block.state}`}
    data-block-id={block.block_id}>
    {block.truncated && <div className="rb-truncated muted">Content truncated</div>}
    <BlockErrorBoundary type={block.type}>
      {render(block)}
    </BlockErrorBoundary>
    {block.state === 'error' && <div className="rb-error muted">Block failed to render completely</div>}
  </div>
})

export default memo(function RichBlocks({ blocks }: { blocks: RichBlock[] }) {
  // notify on artifact completion while the tab is hidden — page-context
  // Notification API (no service worker needed for same-session alerts)
  const prevStates = useRef<Record<string, string>>({})
  useEffect(() => {
    if (typeof Notification !== 'undefined' &&
        Notification.permission === 'default') {
      void Notification.requestPermission()
    }
  }, [])
  useEffect(() => {
    for (const b of blocks) {
      const st = String((b.data as Record<string, unknown> | undefined)
        ?.task_state ?? '')
      const prev = prevStates.current[b.block_id]
      prevStates.current[b.block_id] = st
      if (prev === 'running' && (st === 'completed' || st === 'failed') &&
          typeof Notification !== 'undefined' &&
          Notification.permission === 'granted' && document.hidden) {
        const label = st === 'completed' ? 'Artifact ready' : 'Artifact failed'
        try { new Notification(label, { body: b.block_id }) }
        catch { /* notifications unavailable */ }
      }
    }
  }, [blocks])
  return <div className="rich-blocks">
    {blocks.map(b => <RichBlockView key={b.block_id} block={b} />)}
  </div>
})
