import { useEffect, useRef, useState, type ReactNode } from 'react'
import { FrameContext, type FrameState } from './frameContext'

/** IntersectionObserver-driven frame state: heavy renderers stay unmounted
 *  until the artifact is within ~1 viewport of the screen. */
export default function ViewportGate({ children, viewKey = '' }: { children: ReactNode; viewKey?: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<FrameState>({ interactive: false, near: true, visible: true, viewKey })

  useEffect(() => {
    const el = ref.current
    if (!el || typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver((entries) => {
      const e = entries[0]
      if (!e) return
      setState(s => ({
        ...s,
        visible: e.isIntersecting && e.intersectionRatio > 0.05,
        near: e.isIntersecting || e.boundingClientRect.top < window.innerHeight * 1.5,
      }))
    }, { rootMargin: '150% 0px', threshold: [0, 0.05] })
    io.observe(el)
    return () => io.disconnect()
  }, [])

  return (
    <div ref={ref} style={{ minHeight: 200 }}>
      <FrameContext.Provider value={state}>
        {state.near ? children : <div className="cv-render-loading" style={{ height: 200 }} />}
      </FrameContext.Provider>
    </div>
  )
}
