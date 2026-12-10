import { useEffect } from 'react'

/**
 * Mobile keyboard awareness. Publishes the *visual* viewport as CSS variables
 * (--vvh, --vv-top, --kb) and sets html[data-kb="open"|"closed"], so the app
 * shell can shrink above the on-screen keyboard (iOS Safari does not resize
 * the layout viewport). Dispatches `rama:keyboard` so the chat can re-pin.
 */
export function useViewportInsets() {
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv) return
    const root = document.documentElement
    let raf = 0

    const apply = () => {
      raf = 0
      const zoomed = vv.scale > 1.01 // pinch-zoom is not a keyboard
      const kb = zoomed ? 0 : Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop))
      const open = kb > 120
      root.style.setProperty('--vvh', `${Math.round(vv.height)}px`)
      root.style.setProperty('--vv-top', `${Math.round(vv.offsetTop)}px`)
      root.style.setProperty('--kb', `${kb}px`)
      const next = open ? 'open' : 'closed'
      if (root.dataset.kb !== next) {
        root.dataset.kb = next
        window.dispatchEvent(new CustomEvent('rama:keyboard', { detail: { open } }))
      }
    }
    const schedule = () => { if (!raf) raf = requestAnimationFrame(apply) }

    vv.addEventListener('resize', schedule)
    vv.addEventListener('scroll', schedule)
    apply()
    return () => {
      vv.removeEventListener('resize', schedule)
      vv.removeEventListener('scroll', schedule)
      if (raf) cancelAnimationFrame(raf)
      root.removeAttribute('data-kb')
      for (const k of ['--vvh', '--vv-top', '--kb']) root.style.removeProperty(k)
    }
  }, [])
}
