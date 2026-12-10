import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'

/**
 * useChatScroll — follow-the-stream scrolling plus per-conversation position memory.
 *  - Opening a chat lands on the latest message, or back where you left off
 *    (anchored to a message id + offset, so it survives height changes).
 *  - Follows new content only while you are at the bottom; scrolling up
 *    (wheel / touch / keys) releases it. `unseen` flags content that arrived
 *    below the fold while streaming.
 *  - Re-pins when you send, when the composer grows, and when the mobile
 *    keyboard opens.
 */
interface Anchor { id: string; offset: number; atBottom: boolean }
const STORE = 'rama.scroll.v1'

const memory = new Map<string, Anchor>((() => {
  try { return JSON.parse(sessionStorage.getItem(STORE) ?? '[]') as [string, Anchor][] } catch { return [] }
})())
const remember = (id: string, a: Anchor) => {
  memory.delete(id); memory.set(id, a)
  try { sessionStorage.setItem(STORE, JSON.stringify([...memory].slice(-40))) } catch { /* storage unavailable */ }
}

interface Options {
  threadId: string | null
  ready: boolean                 // messages for this thread are on screen
  count: number
  lastRole?: string
  streaming: boolean
  reducedMotion: boolean
}

export function useChatScroll({ threadId, ready, count, lastRole, streaming, reducedMotion }: Options) {
  const ref = useRef<HTMLDivElement>(null)
  const pinned = useRef(true)
  const restored = useRef<string | null>(null)
  const saveRaf = useRef(0)
  const live = useRef({ threadId, streaming, reducedMotion })
  const [atBottom, setAtBottom] = useState(true)
  const [unseen, setUnseen] = useState(false)

  useEffect(() => { live.current = { threadId, streaming, reducedMotion } })

  const toBottom = useCallback((smooth: boolean) => {
    const el = ref.current
    if (!el) return
    pinned.current = true
    el.scrollTo({ top: el.scrollHeight, behavior: smooth && !live.current.reducedMotion ? 'smooth' : 'auto' })
    setAtBottom(true); setUnseen(false)
  }, [])

  const stickIfPinned = useCallback(() => {
    const el = ref.current
    if (el && pinned.current) el.scrollTop = el.scrollHeight
  }, [])

  // remember where the reader is (one write per frame at most)
  const save = useCallback(() => {
    saveRaf.current = 0
    const el = ref.current
    const id = live.current.threadId
    if (!el || !id) return
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 24) {
      remember(id, { id: '', offset: 0, atBottom: true })
      return
    }
    for (const n of el.querySelectorAll<HTMLElement>('article.message[data-msg-id]')) {
      if (n.offsetTop + n.offsetHeight > el.scrollTop + 8) {
        remember(id, { id: n.dataset.msgId!, offset: el.scrollTop - n.offsetTop, atBottom: false })
        return
      }
    }
  }, [])

  const onScroll = useCallback(() => {
    const el = ref.current
    if (!el) return
    const remaining = el.scrollHeight - el.scrollTop - el.clientHeight
    if (remaining < 24) pinned.current = true
    const near = remaining < 96
    setAtBottom(near)
    if (near) setUnseen(false)
    if (!saveRaf.current) saveRaf.current = requestAnimationFrame(save)
  }, [save])

  // follow growth; release on user intent
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      if (pinned.current) el.scrollTop = el.scrollHeight
      else if (live.current.streaming) setUnseen(true)
    })
    ro.observe(el.firstElementChild ?? el)
    const release = () => { pinned.current = false }
    const wheel = (e: WheelEvent) => { if (e.deltaY < 0) release() }
    const keys = (e: KeyboardEvent) => { if (['PageUp', 'Home', 'ArrowUp'].includes(e.key) && !e.altKey) release() }
    const kb = () => { if (pinned.current) el.scrollTop = el.scrollHeight }
    el.addEventListener('wheel', wheel, { passive: true })
    el.addEventListener('touchmove', release, { passive: true })
    el.addEventListener('keydown', keys)
    window.addEventListener('rama:keyboard', kb)
    return () => {
      ro.disconnect()
      el.removeEventListener('wheel', wheel); el.removeEventListener('touchmove', release); el.removeEventListener('keydown', keys)
      window.removeEventListener('rama:keyboard', kb)
      if (saveRaf.current) cancelAnimationFrame(saveRaf.current)
    }
  }, [])

  // open a conversation: restore position, else land on the latest message
  useLayoutEffect(() => {
    const el = ref.current
    if (!el || !threadId || !ready || restored.current === threadId) return
    restored.current = threadId
    const saved = memory.get(threadId)
    const target = saved && !saved.atBottom && saved.id
      ? el.querySelector<HTMLElement>(`article.message[data-msg-id="${CSS.escape(saved.id)}"]`) : null
    if (target && saved) {
      el.scrollTop = target.offsetTop + saved.offset
      pinned.current = false; setAtBottom(false)
    } else {
      el.scrollTop = el.scrollHeight
      pinned.current = true; setAtBottom(true)
    }
    setUnseen(false)
  }, [threadId, ready])

  // sending always brings you back to the conversation tail
  useEffect(() => {
    if (lastRole === 'user') toBottom(true)
  }, [count, lastRole, toBottom])

  return { ref, onScroll, atBottom, unseen, scrollToBottom: () => toBottom(true), stickIfPinned }
}
