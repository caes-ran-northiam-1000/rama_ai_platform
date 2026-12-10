import { useEffect, useRef, useState } from 'react'
import { pacingSkipSpans } from '../components/chat/scanBlocks'

/**
 * Constant-speed, word-aligned stream reveal.
 * `displayed` is the paced prefix of `text`; `live` is true while text
 * is still being revealed (streaming or draining backlog).
 */
export function useSmoothStream(text: string, isStreaming: boolean) {
  const [shown, setShown] = useState(isStreaming ? 0 : text.length)
  const textRef = useRef(text);           textRef.current = text
  const streamRef = useRef(isStreaming);  streamRef.current = isStreaming
  const idx = useRef(shown)
  const carry = useRef(0)
  const raf = useRef(0)
  const animate = useRef(isStreaming)
  const skipCache = useRef({ text: '', spans: [] as ReturnType<typeof pacingSkipSpans> })

  useEffect(() => {
    if (isStreaming) animate.current = true
    if (!animate.current) {            // history / version switch: no animation
      idx.current = text.length
      setShown(text.length)
      return
    }
    if (idx.current > text.length) { idx.current = 0; carry.current = 0; setShown(0) }
    if (raf.current) return

    let last = performance.now()
    const tick = (now: number) => {
      const t = textRef.current
      const dt = Math.min(now - last, 50)
      last = now
      const backlog = t.length - idx.current
      if (backlog <= 0) {
        raf.current = 0
        if (!streamRef.current) animate.current = false
        return
      }
      // steady 40+ chars/s; speeds up smoothly when backlog builds; faster
      // drain after stream ends. A huge backlog (fast model, slow reveal)
      // snaps to catch up instead of trailing the stream for minutes.
      const cps = backlog > 8000 ? backlog * 30
        : Math.max(40, backlog * (streamRef.current ? 3 : 8))
      carry.current += (cps * dt) / 1000
      const step = Math.floor(carry.current)
      if (step > 0) {
        carry.current -= step
        let next = Math.min(t.length, idx.current + step)
        const ws = t.slice(next, next + 16).search(/\s/)   // finish the word so markers appear whole
        if (ws > 0) next += ws
        // rich fences (chart/mermaid/…) reveal atomically: jump from the fence
        // start to the end of its closing fence line (or EOF while still open)
        if (skipCache.current.text !== t) skipCache.current = { text: t, spans: pacingSkipSpans(t) }
        for (const s of skipCache.current.spans) {
          if (next >= s.start && next < s.end) { next = s.end; break }
        }
        next = Math.min(next, t.length)
        idx.current = next
        setShown(next)
      }
      raf.current = requestAnimationFrame(tick)
    }
    raf.current = requestAnimationFrame(tick)
  }, [text, isStreaming])

  useEffect(() => () => { cancelAnimationFrame(raf.current); raf.current = 0 }, []) // reset, or StrictMode breaks it

  return {
    displayed: animate.current ? text.slice(0, shown) : text,
    live: isStreaming || shown < text.length,
  }
}
