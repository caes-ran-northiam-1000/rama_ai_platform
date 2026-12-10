import { memo, useCallback, useEffect, useMemo, useRef } from 'react'
import Markdown, { fenceRegistry, NO_CITATIONS, type SourceLookup } from './Markdown'
import { IncrementalScanner, isOpenFence, scanBlocks, type ScanChunk } from './scanBlocks'
import { rescueAll } from '../../artifacts/rescue'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import type { Citation } from '../../types'

export { isOpenFence, scanBlocks }
export type { ScanChunk }

// split on blank lines via the fence/char-aware scanner — kept for compat
export function splitBlocks(src: string) {
  return scanBlocks(src).map(c => c.text)
}

// hold back text that would render as broken partial markdown
export function holdBack(s: string) {
  const lines = s.split('\n')
  const last = lines[lines.length - 1]
  // table header (or partial row) with no separator row yet: hide it until the table is real
  if (last.includes('|') && !lines.some(l => /^\s*\|?\s*:?-{3}/.test(l))) lines.pop()
  // partial GFM alert marker "> [!NOTE" — hold until the line completes
  if (/^>\s*\[!\w*\]?\s*$/.test(last)) lines.pop()
  return lines.join('\n').replace(/\[\d*$/, '')       // partial citation "[" / "[1"
}

// repair unfinished syntax on the live tail block so partial markdown never flashes raw markers
export function heal(s: string) {
  if (isOpenFence(s)) return s                        // fence still open — leave it, `complete` flag handles it
  s = holdBack(s)
  let o = s.replace(/\[([^\]]*)\]\([^)\s]*$/, '$1').replace(/(\*\*?|__?)$/, '')
  if ((o.match(/\*\*/g) ?? []).length % 2) o += '**'
  if ((o.replace(/```/g, '').match(/`/g) ?? []).length % 2) o += '`'
  o = o.replace(/!\[[^\]\n]*(\]\([^)\n]*)?$/, '')    // partial image ![ / ![alt / ![alt](url
  // dangling $ / $$ at end of an odd-count block = unclosed math — hold it back
  if ((o.match(/\$/g) ?? []).length % 2) o = o.replace(/\${1,2}$/, '')
  return o
}

// Incremental block scan: committed chunks are immutable, only the tail
// re-evaluates per frame (guide's frozenOffset). rescueAll output is checked
// for prefix-stability — a mid-document rescue rewrite resets the scanner.
function useIncrementalChunks(source: string): ScanChunk[] {
  const ref = useRef<{ scanner: IncrementalScanner; rescued: string } | null>(null)
  return useMemo(() => {
    if (!ref.current) ref.current = { scanner: new IncrementalScanner(), rescued: '' }
    const st = ref.current
    const rescued = rescueAll(source)
    if (!rescued.startsWith(st.rescued)) st.scanner.reset()
    st.rescued = rescued
    st.scanner.feed(rescued)
    return st.scanner.chunks()
  }, [source])
}

function useSourceLookup(): SourceLookup {
  const app = useAppActions()
  const ref = useRef(app); ref.current = app          // always latest, identity never changes
  const open = useCallback((id: string, q?: string) => ref.current.openSource(id, q), [])
  const find = useCallback((id: string) => ref.current.sources.find(s => s.id === id), [])
  return useMemo(() => ({ open, find }), [open, find])
}

const Block = memo(function Block({ src, citations, lookup, complete, enter }: { src: string; citations: Citation[]; lookup: SourceLookup; complete: boolean; enter: boolean }) {
  return <div className={enter ? 'stream-block enter' : 'stream-block'}><Markdown source={src} citations={citations} lookup={lookup} complete={complete} /></div>
})

// reserved box shown while a rich fence is still streaming — the body is NEVER
// fed to react-markdown until the closing fence arrives
function FenceStub({ lang, enter }: { lang: string; enter: boolean }) {
  const def = fenceRegistry[lang]
  useEffect(() => { void def?.load?.() }, [def])       // prefetch the lazy lib while the model writes
  const reserve = def?.reserve ?? 0
  return <div className={enter ? 'stream-block enter' : 'stream-block'}>
    <figure className="rich-block fence-stub" style={reserve > 0 ? { minHeight: reserve } : undefined} aria-label={`${lang} block`} aria-busy="true">
      <div className="rich-skeleton" style={{ height: reserve > 0 ? reserve : 72 }}>Drawing {lang}…</div>
    </figure>
  </div>
}

// closed rich fence: render the registered component directly (body = lines
// between the opening and closing fence lines)
const FenceHost = memo(function FenceHost({ chunk, citations, lookup, enter }: { chunk: ScanChunk; citations: Citation[]; lookup: SourceLookup; enter: boolean }) {
  const f = chunk.fence!
  const def = fenceRegistry[f.lang]
  const body = useMemo(() => {
    const ls = chunk.text.split('\n')
    return (f.closed ? ls.slice(1, -1) : ls.slice(1)).join('\n')
  }, [chunk.text, f.closed])
  const F = def?.component
  return <div className={enter ? 'stream-block enter' : 'stream-block'}>
    {F
      ? <F code={body} complete lang={f.lang} />
      : <Markdown source={chunk.text} citations={citations} lookup={lookup} complete />}
  </div>
})

export default function StreamingMarkdown({ source, live, citations }: { source: string; live: boolean; citations?: Citation[] }) {
  const lookup = useSourceLookup()
  const everLive = useRef(live); if (live) everLive.current = true
  const chunks = useIncrementalChunks(source)
  const cits = citations ?? NO_CITATIONS
  return <>{chunks.map((c, i) => {
    const isLast = i === chunks.length - 1
    const enter = everLive.current
    if (c.fence) {
      if (live && !c.fence.closed) return <FenceStub key={i} lang={c.fence.lang} enter={enter} />
      return <FenceHost key={i} chunk={c} citations={cits} lookup={lookup} enter={enter} />
    }
    const open = live && isLast && isOpenFence(c.text)
    const src = live && isLast ? heal(c.text) : c.text
    return <Block key={i} src={src} citations={cits} lookup={lookup} complete={!open} enter={enter} />
  })}</>
}
