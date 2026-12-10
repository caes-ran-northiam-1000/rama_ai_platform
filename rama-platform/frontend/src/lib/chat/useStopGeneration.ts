import { useCallback, useEffect, useRef } from 'react'
import { useApp } from '../store/AppStore'
import { sendQueue } from './sendQueue'
import { announce } from './announcer'

/** Stop the current response. Anything queued is held (not auto-sent) until the user resumes it. */
export function useStopGeneration() {
  const app = useApp()
  const ref = useRef(app)
  useEffect(() => { ref.current = app })
  return useCallback(() => {
    const a = ref.current
    if (!a.streaming) return
    sendQueue.pause()
    a.stop()
    announce('Generation stopped.')
  }, [])
}
