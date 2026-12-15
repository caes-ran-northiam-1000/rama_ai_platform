import { Children, cloneElement, createContext, isValidElement, memo, useContext, useEffect, useMemo, useRef, useState, type ComponentType, type ReactNode } from 'react'
import ReactMarkdown, { defaultUrlTransform, type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import type { Citation } from '../../types'
import CodeBlock from './CodeBlock'
import { rescueAll } from '../../artifacts/rescue'
import { fenceRegistry, getFence, type FenceDef } from './fenceRegistry'
import './fences'

export const NO_CITATIONS: Citation[] = []
export type SourceLookup = {
  open: (id: string, quote?: string) => void
  find: (id: string) => { date?: string; excerpt?: string } | undefined
}

// Re-exported for existing consumers; the registry lives in ./fenceRegistry
// and is populated by ./fences (imported above, so registration always runs
// before any Markdown render regardless of entry point).
export { fenceRegistry, getFence }
export type { FenceDef }

const REMARK_PLUGINS = [remarkGfm, remarkMath]
// rehypeFenceMath runs first: rehype-katex would otherwise consume
// <code class="language-math"> before our `code` override can dispatch to fenceRegistry.
const REHYPE_PLUGINS = [rehypeFenceMath, rehypeKatex]

// context carrying per-render state so the `components` map can stay module-level
// (a stable identity — changing citations/complete no longer remounts the tree)
type MdCtxValue = { citations: Citation[]; lookup: SourceLookup; complete: boolean }
const FALLBACK_LOOKUP: SourceLookup = { open: () => {}, find: () => undefined }
export const MdCtx = createContext<MdCtxValue>({ citations: NO_CITATIONS, lookup: FALLBACK_LOOKUP, complete: true })
const useMd = () => useContext(MdCtx)

type HastEl = { tagName?: string; properties?: { className?: string[] }; children?: HastEl[] }

// ```math fences: rename language-math → language-math-fence so rehype-katex
// ignores the block and our code override routes it to fenceRegistry['math-fence']
function rehypeFenceMath() {
  return (tree: HastEl) => {
    const visit = (n: HastEl) => {
      if (n.tagName === 'code' && Array.isArray(n.properties?.className)) {
        const cls = n.properties!.className!
        const i = cls.indexOf('language-math')
        if (i >= 0) cls[i] = 'language-math-fence'
      }
      n.children?.forEach(visit)
    }
    visit(tree)
  }
}

// asset: is an internal scheme handled by the image component; everything else
// goes through the default transform (which strips javascript:/data: etc.)
const urlTransform = (url: string, key: string) => {
  if (key === 'src' && url.startsWith('asset:')) return url
  if (key === 'src' && /^data:image\/(png|jpe?g|gif|webp|avif|heic|heif|svg\+xml);base64,/i.test(url)) return url
  return defaultUrlTransform(url)
}

type InlineCtx = { citations: Citation[]; lookup: SourceLookup }

// same inline syntax as the old hand-written parser: **bold**, `code`, [n] citations, [text](url)
function renderInline(text: string, ctx: InlineCtx, prefix = ''): ReactNode[] {
  const { citations, lookup } = ctx
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\[\d+\]|\[[^\]]+\]\(https?:\/\/[^)]+\))/g).map((t, i) => {
    const key = `${prefix}${i}`
    if (t.startsWith('**')) return <strong key={key}>{t.slice(2, -2)}</strong>
    if (t.startsWith('`')) return <code key={key}>{t.slice(1, -1)}</code>
    const num = /^\[(\d+)\]$/.exec(t)
    if (num && citations[+num[1] - 1]) {
      const c = citations[+num[1] - 1], s = lookup.find(c.sourceId)
      return <span className="cite-wrap" key={key}><button className="cite-number" onClick={() => lookup.open(c.sourceId, c.quote)}>[{num[1]}]</button><span className="cite-pop"><strong>{c.title}</strong><small>{c.publisher ? `${c.publisher} · ` : ''}{s?.date || 'Date not supplied'}</small><span>{c.quote || s?.excerpt}</span><button onClick={() => lookup.open(c.sourceId, c.quote)}>Open source reader →</button></span></span>
    }
    const link = /^\[([^\]]+)\]\((https?:\/\/[^)]+)\)$/.exec(t)
    if (link) return <a key={key} href={link[2]} target="_blank" rel="noreferrer">{link[1]}</a>
    return <span key={key}>{t}</span>
  })
}

// elements whose string children must NOT be re-scanned for citations/markers
const SKIP_TAGS = new Set(['code', 'pre', 'a', 'button', 'img', 'input', 'br', 'hr', 'kbd', 'samp', 'math'])
const SKIP_CLASSES = ['cite-wrap', 'katex', 'math']

function processNodes(nodes: ReactNode, ctx: InlineCtx): ReactNode[] {
  return Children.toArray(nodes).flatMap((child, i) => {
    if (typeof child === 'string') return renderInline(child, ctx, `${i}:`)
    if (typeof child === 'number') return child
    if (isValidElement(child)) {
      const type = child.type
      const rawCls = (child.props as { className?: unknown }).className
      const cls = typeof rawCls === 'string' ? rawCls : Array.isArray(rawCls) ? rawCls.join(' ') : ''
      if ((typeof type === 'string' && SKIP_TAGS.has(type)) || SKIP_CLASSES.some(k => cls.includes(k))) return child
      const props = child.props as { children?: ReactNode }
      if (props.children == null) return child
      return cloneElement(child, {}, processNodes(props.children, ctx))
    }
    return child
  })
}

function textOf(node: ReactNode): string {
  if (node == null || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (isValidElement(node)) return textOf((node.props as { children?: ReactNode }).children)
  return ''
}

type BlockProps = { children?: ReactNode }
const inline = (children: ReactNode, ctx: InlineCtx) => processNodes(children, ctx)

// ---- module-level component overrides (stable identity — read ctx via useContext) ----

const MdHeading = (Tag: 'h1' | 'h2' | 'h3' | 'h4' | 'h5' | 'h6') =>
  function Heading({ children }: BlockProps) { const ctx = useMd(); return <Tag className="md-h">{inline(children, ctx)}</Tag> }

function MdP({ children }: BlockProps) { const ctx = useMd(); return <p>{inline(children, ctx)}</p> }
function MdLi({ children }: BlockProps) { const ctx = useMd(); return <li>{inline(children, ctx)}</li> }
function MdBlockquote({ children }: BlockProps) { const ctx = useMd(); return <blockquote>{inline(children, ctx)}</blockquote> }
function MdTd({ children }: BlockProps) { const ctx = useMd(); return <td>{inline(children, ctx)}</td> }
function MdTh({ children }: BlockProps) { const ctx = useMd(); return <th>{inline(children, ctx)}</th> }
// ---- table polish: numeric-column detection, sticky header, copy-as-CSV ----

// currency/percent/compact-suffixed numbers, optional sign
const NUMERIC_CELL = /^[+\-]?\s*[$€£¥]?\s*\d[\d,]*(?:\.\d+)?\s*(?:%|[kKmMbB])?$/
function isNumericText(t: string): boolean {
  const s = t.trim()
  if (!s || !NUMERIC_CELL.test(s)) return false
  const n = parseFloat(s.replace(/[^0-9.+-]/g, ''))
  return Number.isFinite(n)
}

function csvCell(t: string, numericCol: boolean): string {
  // formula-injection guard: prefix dangerous leading chars unless the column is
  // numeric and this cell is a pure number (incl. negatives)
  if (!(numericCol && isNumericText(t)) && /^[=+\-@\t\r]/.test(t)) t = `'${t}`
  return /[",\n\r]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t
}

function MdTable({ children }: BlockProps) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const numericCols = useRef<boolean[]>([])
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    const table = wrapRef.current?.querySelector('table')
    if (!table) return
    table.classList.add('md-table')
    const head = table.tHead?.rows[0]
    const bodyRows = Array.from(table.tBodies).flatMap(tb => Array.from(tb.rows))
    const cols = head ? head.cells.length : 0
    const flags: boolean[] = new Array(cols).fill(false)
    for (let c = 0; c < cols; c++) {
      // honor explicit GFM column alignment if remark-gfm surfaced it
      const th = head?.cells[c] as HTMLElement | undefined
      if (th && (th.getAttribute('align') || th.style.textAlign)) continue
      let seen = 0, num = 0
      for (const row of bodyRows) {
        const t = row.cells[c]?.textContent?.trim() ?? ''
        if (!t) continue
        seen++
        if (isNumericText(t)) num++
      }
      if (seen >= 2 && num / seen > 0.7) {
        flags[c] = true
        const mark = (row: HTMLTableRowElement | undefined) => row?.cells[c]?.classList.add('md-num')
        mark(head)
        bodyRows.forEach(mark)
      }
    }
    numericCols.current = flags
  }, [])

  const copyCsv = () => {
    const table = wrapRef.current?.querySelector('table')
    if (!table) return
    const flags = numericCols.current
    const rows: string[][] = []
    const push = (tr: HTMLTableRowElement) => {
      rows.push(Array.from(tr.cells).map((cell, c) => csvCell((cell.textContent ?? '').trim(), !!flags[c])))
    }
    if (table.tHead) Array.from(table.tHead.rows).forEach(push)
    Array.from(table.tBodies).forEach(tb => Array.from(tb.rows).forEach(push))
    void navigator.clipboard.writeText(rows.map(r => r.join(',')).join('\r\n'))
      .then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500) })
      .catch(() => {})
  }

  return <div className="table-wrap" ref={wrapRef}>
    <button type="button" className="table-copy" onClick={copyCsv}>{copied ? 'Copied' : 'Copy as CSV'}</button>
    <div className="table-scroll"><table>{children}</table></div>
  </div>
}
function MdA({ children, href }: { children?: ReactNode; href?: string }) { return <a href={href} target="_blank" rel="noreferrer">{children}</a> }

// images: never auto-load remote URLs (tracking/exfil). asset: → placeholder figure;
// http(s) → click-to-load card; everything else → alt text only.
function MdImg({ src, alt }: { src?: string; alt?: string }) {
  const [failed, setFailed] = useState(false)
  const url = typeof src === 'string' ? src : ''
  const label = alt || 'Image'
  if (url.startsWith('asset:')) {
    return <figure className="msg-image"><span className="img-placeholder">{label}</span></figure>
  }
  if (/^https?:\/\//.test(url)) {
    let host = ''
    try { host = new URL(url).hostname } catch { host = '' }
    return <button type="button" className="msg-image img-card" onClick={() => window.open(url, '_blank', 'noopener')}>
      <span className="img-placeholder">{label}</span>
      {host && <small className="img-host">{host}</small>}
    </button>
  }
  if (/^data:image\/(png|jpe?g|gif|webp|avif|heic|heif|svg\+xml);base64,/i.test(url)) {
    return failed
      ? <span className="img-alt" role="img" aria-label={`${label}: could not be displayed`}>{label} · image unavailable</span>
      : <img className="msg-inline-image" src={url} alt={label} loading="lazy" onError={() => setFailed(true)} />
  }
  return <span className="img-alt">{label}</span>
}

function MdCode({ className, children }: { className?: string; children?: ReactNode }) {
  const { complete } = useMd()
  const lang = /language-([\w+-]+)/.exec(className ?? '')?.[1]
  if (lang) {
    // fenced block with a language — never inline code (markdown can't class inline code)
    const text = textOf(children).replace(/\n$/, '')
    const def = fenceRegistry[lang]
    if (def) { const F = def.component; return <F code={text} complete={complete} lang={lang} /> }
    return <CodeBlock language={lang} text={text} complete={complete} />
  }
  return <code className={className}>{children}</code>
}

function MdPre({ children }: BlockProps) {
  const { complete } = useMd()
  // fenced block without a language reaches here as a bare <code> child — render the Code block
  const el = Children.toArray(children).find(isValidElement) as
    | { type: unknown; props: { className?: string; children?: ReactNode } }
    | undefined
  if (el && el.type === 'code' && !/language-/.test(el.props.className ?? '')) {
    return <CodeBlock language="" text={textOf(el.props.children).replace(/\n$/, '')} complete={complete} />
  }
  // language-tagged blocks were already rendered by the `code` override — unwrap the <pre>
  return <>{children}</>
}

const COMPONENTS: Components = {
  h1: MdHeading('h1'), h2: MdHeading('h2'), h3: MdHeading('h3'),
  h4: MdHeading('h4'), h5: MdHeading('h5'), h6: MdHeading('h6'),
  p: MdP, li: MdLi, blockquote: MdBlockquote, td: MdTd, th: MdTh,
  table: MdTable, a: MdA, img: MdImg, code: MdCode, pre: MdPre,
}

function MarkdownBody({ source }: { source: string }) {
  // katex stylesheet is heavy — only pull it in when the source may contain math
  useEffect(() => {
    if (source.includes('$') || source.includes('\\(')) void import('katex/dist/katex.min.css')
  }, [source])
  const rescued = rescueAll(source)
  return <div className="md"><ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={REHYPE_PLUGINS} components={COMPONENTS} urlTransform={urlTransform}>{rescued}</ReactMarkdown></div>
}

function Markdown({ source, citations = NO_CITATIONS, lookup, complete = true }: { source: string; citations?: Citation[]; lookup: SourceLookup; complete?: boolean }) {
  const ctx = useMemo<MdCtxValue>(() => ({ citations, lookup, complete }), [citations, lookup, complete])
  return <MdCtx.Provider value={ctx}><MarkdownBody source={source} /></MdCtx.Provider>
}

export default memo(Markdown)
