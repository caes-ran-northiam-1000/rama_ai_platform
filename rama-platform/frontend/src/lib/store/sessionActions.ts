/**
 * Session store slice — login/register/logout. Extracted from AppStore;
 * only touches auth state + thread/message reset on logout.
 */
import type { Dispatch, SetStateAction } from 'react'
import type { ChatMessage, ChatThread, View } from '../../types'
import type { RamaUser } from '../api/ramaAdapter'
import { api } from '../api/client'

export interface SessionActionDeps {
  goView: (v: View, opts?: { replace?: boolean; url?: 'auto' | 'none' }) => void
  setUser: Dispatch<SetStateAction<RamaUser | null>>
  setAuthReady: Dispatch<SetStateAction<boolean>>
  setThreads: Dispatch<SetStateAction<ChatThread[]>>
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>
  setActiveThreadId: Dispatch<SetStateAction<string | null>>
}

export function createSessionActions({
  goView, setUser, setAuthReady, setThreads, setMessages, setActiveThreadId,
}: SessionActionDeps) {
  return {
    login: async (username: string, password: string) => {
      const session = await api.auth.login(username, password, true)
      setUser(session.user)
      setAuthReady(true)
      goView('home', { replace: true, url: 'none' })
    },
    loginDev: async () => {
      const session = await api.auth.devLogin()
      setUser(session.user)
      setAuthReady(true)
      goView('home', { replace: true, url: 'none' })
    },
    register: async (fields: { username: string; password: string; confirm_password: string; email: string; first_name?: string; last_name?: string }) => {
      const session = await api.auth.register(fields)
      setUser(session.user)
      setAuthReady(true)
      goView('home', { replace: true, url: 'none' })
    },
    logout: async () => {
      await api.auth.logout().catch(() => undefined)
      setUser(null)
      setThreads([]); setMessages([]); setActiveThreadId(null); goView('home')
    },
  }
}
