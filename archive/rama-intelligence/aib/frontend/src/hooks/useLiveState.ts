import { useCallback, useEffect, useState } from 'react'
import type { AIBState } from '../lib/types'

export function useLiveState(enabled = true) {
  const [state, setState] = useState<AIBState | null>(null)
  const [error, setError] = useState('')
  const [updatedAt, setUpdatedAt] = useState<number | null>(null)
  const refresh = useCallback(async () => {
    try {
      const response = await fetch('/api/aib/state', { credentials: 'include' })
      if (response.status === 401 || response.status === 403) throw new Error('Please sign in with an administrator account.')
      if (!response.ok) throw new Error(`Rama returned ${response.status}`)
      const next = await response.json() as AIBState
      setState(next); setUpdatedAt(Date.now()); setError('')
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to reach Rama') }
  }, [])

  useEffect(() => {
    if (!enabled) return
    void refresh()
    let socket: WebSocket | null = null
    let retry: ReturnType<typeof setTimeout> | undefined
    let alive = true
    const connect = () => {
      if (!alive) return
      const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
      socket = new WebSocket(`${protocol}//${location.host}/api/aib/ws`)
      socket.onmessage = event => { try { const next = JSON.parse(event.data) as AIBState; setState(next); setUpdatedAt(Date.now()); setError('') } catch { /* discard invalid frame */ } }
      socket.onclose = () => { if (alive) retry = setTimeout(connect, 2500) }
      socket.onerror = () => socket?.close()
    }
    connect()
    const fallback = setInterval(() => { if (!socket || socket.readyState !== WebSocket.OPEN) void refresh() }, 5000)
    return () => { alive = false; clearInterval(fallback); if (retry) clearTimeout(retry); socket?.close() }
  }, [refresh, enabled])
  return { state, error, updatedAt, refresh }
}
