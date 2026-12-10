import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import Icon from '../common/Icon'

/**
 * Find-in-conversation. Uses the CSS Custom Highlight API (no DOM mutation, so
 * React is never disturbed); where unsupported it still counts, scrolls to and
 * flashes the message that contains the current match.
 */
interface Props { open: boolean; onClose: () => void; scopeRef: RefObject<HTMLElement | null>; reducedMotion: boolean }

const MAX_MATCHES = 500
type HighlightCtor = new (...ranges: Range[]) => unknown
const api = () => {
  const w = window as unknown as { Highlight?: HighlightCtor }
  const reg = (CSS as unknown as { highlights?: Map<string, unknown> }).highlights
  return w.Highlight && reg ? { Highlight: w.Highlight, reg } : null
}

function collect(root: HTMLElement, query: string): Range[] {
  const needle = query.toLowerCase()
  const ranges: Range[] = []
  root.querySelectorAll<HTMLElement>('article.message .bubble').forEach(bubble => {
    const walker = document.createTreeWalker(bubble, NodeFilter.SHOW_TEXT, {
      acceptNode: n => n.parentElement?.closest('button, .selection-tools, script, style')
        ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT,
    })
    for (let node = walker.nextNode(); node && ranges.length < MAX_MATCHES; node = walker.nextNode()) {
      const hay = (node.nodeValue ?? '').toLowerCase()
      for (let i = hay.indexOf(needle); i >= 0 && ranges.length < MAX_MATCHES; i = hay.indexOf(needle, i + needle.length)) {
        const r = document.createRange()
        r.setStart(node, i); r.setEnd(node, i + needle.length)
        ranges.push(r)
      }
    }
  })
  return ranges
}

export default function ChatFind({ open, onClose, scopeRef, reducedMotion }: Props) {
  const [query, setQuery] = useState('')
  const [count, setCount] = useState(0)
  const [index, setIndex] = useState(0)
  const ranges = useRef<Range[]>([])
  const input = useRef<HTMLInputElement>(null)

  const clear = useCallback(() => {
    const h = api()
    h?.reg.delete('rama-find'); h?.reg.delete('rama-find-current')
    document.querySelectorAll('[data-find-current]').forEach(el => el.removeAttribute('data-find-current'))
  }, [])

  const paint = useCallback((at: number) => {
    clear()
    const list = ranges.current
    const current = list[at]
    if (!current) return
    const h = api()
    if (h) {
      h.reg.set('rama-find', new h.Highlight(...list))
      h.reg.set('rama-find-current', new h.Highlight(current))
    }
    const el = current.startContainer.parentElement
    el?.closest('article.message')?.setAttribute('data-find-current', '')
    el?.scrollIntoView({ block: 'center', behavior: reducedMotion ? 'auto' : 'smooth' })
  }, [clear, reducedMotion])

  // search (debounced)
  useEffect(() => {
    if (!open) return
    const q = query.trim()
    const id = window.setTimeout(() => {
      ranges.current = q && scopeRef.current ? collect(scopeRef.current, q) : []
      setCount(ranges.current.length); setIndex(0)
      if (ranges.current.length) paint(0); else clear()
    }, 120)
    return () => window.clearTimeout(id)
  }, [query, open, scopeRef, paint, clear])

  useEffect(() => { if (open) { input.current?.focus(); input.current?.select() } else { clear() } }, [open, clear])
  useEffect(() => clear, [clear])

  const step = (dir: 1 | -1) => {
    if (!ranges.current.length) return
    const next = (index + dir + ranges.current.length) % ranges.current.length
    setIndex(next); paint(next)
  }
  const close = () => {
    onClose(); setQuery('')
    window.setTimeout(() => document.querySelector<HTMLTextAreaElement>('.composer textarea')?.focus(), 0)
  }

  if (!open) return null
  return (
    <div className="find-bar" role="search" aria-label="Find in conversation">
      <Icon name="search" size={15} />
      <input
        ref={input} className="find-input" type="search" value={query} placeholder="Find in conversation"
        aria-label="Find in conversation" onChange={e => setQuery(e.target.value)}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return
          if (e.key === 'Enter') { e.preventDefault(); step(e.shiftKey ? -1 : 1) }
          if (e.key === 'Escape') { e.preventDefault(); close() }
        }}
      />
      <span className="find-count" role="status" aria-live="polite">
        {query.trim() ? (count ? `${index + 1} of ${count}${count >= MAX_MATCHES ? '+' : ''}` : 'No matches') : ''}
      </span>
      <button type="button" aria-label="Previous match" disabled={!count} onClick={() => step(-1)}><Icon name="arrow-up" size={15} /></button>
      <button type="button" aria-label="Next match" disabled={!count} onClick={() => step(1)}><Icon name="arrow-down" size={15} /></button>
      <button type="button" aria-label="Close find" onClick={close}><Icon name="close" size={15} /></button>
    </div>
  )
}
