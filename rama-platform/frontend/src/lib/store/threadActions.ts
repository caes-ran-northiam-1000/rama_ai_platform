/**
 * Thread store slice — open/new/delete conversation lifecycle. Extracted
 * from AppStore; owns thread list + active-thread + branch reset on switch.
 */
import type { Dispatch, MutableRefObject, SetStateAction } from 'react'

const isDesktop = () => typeof window === 'undefined' || window.innerWidth > 900
import type { Branch, ChatMessage, ChatThread, Prefs, View } from '../../types'
import { api } from '../api/client'
import { conversations } from '../chat/conversations'
import { parseRoute, pathForView } from '../navigation/routes'

export interface ThreadActionDeps {
  threads: ChatThread[]
  messages: ChatMessage[]
  activeThreadId: string | null
  setThreads: Dispatch<SetStateAction<ChatThread[]>>
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>
  setActiveThreadId: Dispatch<SetStateAction<string | null>>
  setBranches: Dispatch<SetStateAction<Branch[]>>
  setActiveBranch: Dispatch<SetStateAction<string | null>>
  setDrafts: Dispatch<SetStateAction<Record<string, string>>>
  setFailedSends: Dispatch<SetStateAction<any[]>>
  setPref: <K extends keyof Prefs>(key: K, value: Prefs[K]) => void
  goView: (v: View, opts?: { replace?: boolean; url?: 'auto' | 'none' }) => void
  setView: (v: View, opts?: { replace?: boolean; url?: 'auto' | 'none' }) => void
  showToast: (message: string, undo?: () => void) => void
  threadReqRef: MutableRefObject<number>
  streaming: boolean
  streamingThreadId: string | null
  pushUrl: (path: string, replace?: boolean) => void
}

export function createThreadActions({
  threads, messages, activeThreadId,
  setThreads, setMessages, setActiveThreadId, setBranches, setActiveBranch,
  setDrafts, setFailedSends, setPref, goView, setView, showToast,
  threadReqRef, streaming, streamingThreadId, pushUrl,
}: ThreadActionDeps) {
  return {
    async openThread(id: string, opts?: { replace?: boolean }) {
      // RG-I.0-C1: one resolution at a time; a stale fetch must never
      // commit state or rewrite the URL after the user navigated away.
      const reqId = ++threadReqRef.current
      const requestedPath = window.location.pathname
      const deepLinked = parseRoute(requestedPath)?.threadId === id
      const stillCurrent = () =>
        reqId === threadReqRef.current && window.location.pathname === requestedPath
      try {
        const res = await conversations.messages(id)
        if (!stillCurrent()) return
        if (!res.ok) { const e: any = new Error(res.message); e.status = res.kind === 'not_found' ? 404 : res.kind === 'forbidden' ? 403 : 0; throw e }
        const liveDraft = streaming && streamingThreadId === id
          ? messages.find((m: any) => m.id === 'streaming') : null
        const liveStream = liveDraft ? [liveDraft] : []
        setActiveThreadId(id); setView('chat'); setActiveBranch(null); setBranches([]); setMessages([...res.value, ...liveStream])
        pushUrl(pathForView('chat', id), !!opts?.replace || deepLinked)
        if (!isDesktop()) setPref('sidebarOpen', false)
      } catch (err: any) {
        if (!stillCurrent()) return
        const gone = err?.status === 404 || err?.status === 403
        if (deepLinked) {
          // A failed deep link must never present a phantom conversation:
          // recover to the canonical chat surface, replacing the URL so
          // Back does not loop through the known-invalid destination.
          setActiveThreadId(null); setMessages([]); setActiveBranch(null); setView('chat')
          pushUrl('/chat', true)
        }
        showToast(gone
          ? 'That conversation does not exist or is not available to you.'
          : 'Could not open this conversation. Please try again.')
      }
    },
    async newThread() {
      const t = await api.chat.createThread('New chat')
      setThreads((prev: any) => [t, ...prev.filter((x: any) => x.id !== t.id)]); setActiveThreadId(t.id); setView('chat'); setMessages([]); setActiveBranch(null); setBranches([])
      pushUrl('/chat')
      if (!isDesktop()) setPref('sidebarOpen', false)
      return t
    },
    async deleteThread(id: string) {
      const removed = threads.find((t: any) => t.id === id)
      if (!removed) return
      const commitRemoval = () => {
        setThreads((prev: any) => prev.filter((t: any) => t.id !== id))
        if (activeThreadId === id) { setActiveThreadId(null); setMessages([]); setActiveBranch(null); goView('home') }
      }
      if (removed.id.startsWith('pending:')) {
        // Local-only thread: immediate removal + undo (no server record).
        commitRemoval()
        showToast(`Deleted “${removed.title}”`, () => {
          setThreads((prev: any) => [removed, ...prev.filter((t: any) => t.id !== id)])
        })
        return
      }
      // Persisted thread: backend confirms first — never show a thread
      // as deleted while the durable record may still exist.
      const res = await conversations.remove(id)
      if (res.ok) {
        commitRemoval()
        showToast(`Deleted “${removed.title}”`)
      } else {
        showToast(res.kind === 'not_found' || res.kind === 'forbidden'
          ? 'That conversation is not available to you.'
          : 'The conversation could not be deleted. Please try again.')
      }
    },
  }
}
