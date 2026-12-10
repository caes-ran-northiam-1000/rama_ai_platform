import { useEffect } from 'react'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import { initCursorGlow } from '../../lib/animations'
import { useViewportInsets } from '../../lib/useViewportInsets'

/**
 * Renders nothing. Owns ambient/environment side effects that used to run
 * unconditionally from main.tsx:
 *  - cursor glow: only when neither the OS nor the in-app "reduce motion"
 *    setting asks for less motion; paused in background tabs
 *  - mobile keyboard / visual-viewport variables for the chat layout
 */
export default function Environment() {
  const { prefs } = useAppState(s => ({ prefs: s.prefs }))
  useViewportInsets()

  useEffect(() => {
    if (prefs.reducedMotion) return
    let stop = () => {}
    const start = () => { stop(); stop = initCursorGlow(true) }
    const sync = () => {
      if (document.hidden) { stop(); stop = () => {} } else start()
    }
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    sync()
    document.addEventListener('visibilitychange', sync)
    mq.addEventListener('change', sync)
    return () => {
      stop()
      document.removeEventListener('visibilitychange', sync)
      mq.removeEventListener('change', sync)
    }
  }, [prefs.reducedMotion])

  return null
}
