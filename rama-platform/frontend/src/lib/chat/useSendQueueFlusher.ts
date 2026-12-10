import { useEffect, useRef, useState } from 'react'
import { useApp } from '../store/AppStore'
import { sendQueue, useSendQueue } from './sendQueue'
import { announce } from './announcer'

/**
 * Sends queued messages one at a time, in order, once the current stream has
 * ended. Mount once (ChatView). Nothing is sent while offline, while failed
 * sends are being retried, or while the queue is paused (after Stop).
 */
export function useSendQueueFlusher() {
  const app = useApp()
  const appRef = useRef(app)
  const threadKey = app.activeThreadId ?? 'new'
  const { items, paused } = useSendQueue(threadKey)
  const busy = useRef(false)
  const [tick, setTick] = useState(0)

  useEffect(() => { appRef.current = app })

  const blocked = app.streaming || app.offline || app.retryingFailed || app.failedSends.length > 0 || paused

  useEffect(() => {
    if (blocked || busy.current) return
    const next = sendQueue.next(threadKey)
    if (!next) return
    sendQueue.remove(next.id)
    busy.current = true
    // app.send resolves when the whole stream has finished. On failure the
    // store keeps the message in failedSends (and retries it), and the queue
    // stays blocked until that clears — so order is preserved without requeueing.
    void appRef.current.send(next.text, next.projectId, next.options)
      .then(ok => { if (!ok) announce('A queued message could not be sent yet. It will retry.', 'assertive') })
      .catch(() => {
        sendQueue.requeueFront(next)
        sendQueue.pause()
        announce('A queued message could not be sent. The queue is paused.', 'assertive')
      })
      .finally(() => { busy.current = false; setTick(t => t + 1) })
  }, [blocked, items.length, tick, threadKey])
}
