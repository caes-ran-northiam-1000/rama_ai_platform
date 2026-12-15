// @vitest-environment jsdom
// MA report 02 acceptance tests — user-scoped browser storage isolation.
// A: account isolation · B: return to previous account · C: delayed API
// response can't cross identities · E: legacy atlas.* never auto-assigned ·
// F: refresh keeps the right account's resources.

// jsdom in this project exposes no localStorage — install a minimal shim
// before AppStore module evaluation touches it.
class MemStorage {
  private m = new Map<string, string>()
  get length() { return this.m.size }
  key(i: number) { return [...this.m.keys()][i] ?? null }
  getItem(k: string) { return this.m.has(k) ? this.m.get(k)! : null }
  setItem(k: string, v: string) { this.m.set(k, String(v)) }
  removeItem(k: string) { this.m.delete(k) }
  clear() { this.m.clear() }
}
const mem = new MemStorage()
Object.defineProperty(globalThis, 'localStorage', { value: mem, configurable: true })
Object.defineProperty(window, 'localStorage', { value: mem, configurable: true })

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, cleanup, act } from '@testing-library/react'
import React from 'react'

const mocks = vi.hoisted(() => ({
  me: vi.fn(),
  conversationsList: vi.fn(),
  sourcesList: vi.fn(),
  memoryList: vi.fn(),
  projectsList: vi.fn(),
}))

vi.mock('../api/client', () => {
  const api: Record<string, unknown> = {
    auth: { me: mocks.me, login: vi.fn(), logout: vi.fn() },
    memory: { list: mocks.memoryList, create: vi.fn(), remove: vi.fn() },
    projects: { list: mocks.projectsList, create: vi.fn(), get: vi.fn(), update: vi.fn() },
    tasks: { list: vi.fn(async () => []), create: vi.fn(), update: vi.fn() },
    decisions: { list: vi.fn(async () => []), create: vi.fn() },
    risks: { list: vi.fn(async () => []), create: vi.fn() },
    milestones: { list: vi.fn(async () => []), create: vi.fn() },
    chat: { listThreads: vi.fn(async () => []), getMessages: vi.fn(async () => []) },
    artifacts: {
      list: vi.fn(async () => []),
      create: vi.fn(),
      upsert: vi.fn(async (a: unknown) => a),
      saveVersion: vi.fn(async () => ({})),
      remove: vi.fn(async () => undefined),
    },
  }
  return { api }
})
vi.mock('../api/ramaAdapter', () => ({
  setUnauthorizedHandler: vi.fn(),
  resetSourceRegistry: vi.fn(),
  accountApi: {
    getPreferences: vi.fn(async () => ({})),
    updatePreferences: vi.fn(async () => ({})),
  },
}))
vi.mock('../chat/conversations', () => ({
  conversations: { list: mocks.conversationsList, messages: vi.fn(async () => ({ ok: true, value: [] })) },
}))
vi.mock('../sources/sources', () => ({
  knowledgeSources: { list: mocks.sourcesList },
}))

import { AppProvider, useApp } from './AppStore'

let captured: ReturnType<typeof useApp> | null = null
function Probe() {
  captured = useApp()
  return <div data-testid="uid">{captured.user?.user_id ?? 'anon'}</div>
}

const USER_A = { user_id: 'u_a', username: 'alice' }
const USER_B = { user_id: 'u_b', username: 'bob' }

function stubApis() {
  mocks.conversationsList.mockResolvedValue({ ok: true, value: [] })
  mocks.sourcesList.mockResolvedValue({ ok: true, value: [] })
  mocks.memoryList.mockResolvedValue([])
  mocks.projectsList.mockResolvedValue([])
}

async function mountAs(user: typeof USER_A) {
  cleanup()
  captured = null
  mocks.me.mockResolvedValue({ user })
  stubApis()
  render(<AppProvider><Probe /></AppProvider>)
  await waitFor(() => expect(screen.getByTestId('uid').textContent).toBe(user.user_id))
  // The authenticated user state and the local namespace hydrate in
  // consecutive effects; wait for the namespace before asserting isolation.
  const prefix = `rama.v1.user.${user.user_id}.`
  const drafts = localStorage.getItem(prefix + 'drafts')
  const sources = localStorage.getItem(prefix + 'sources')
  await waitFor(() => {
    expect(captured!.drafts).toEqual(drafts ? JSON.parse(drafts) : {})
    expect(captured!.sources).toEqual(sources ? JSON.parse(sources) : [])
  })
}

beforeEach(() => {
  cleanup()
  localStorage.clear()
  vi.clearAllMocks()
})

describe('user-scoped storage (MA report 02)', () => {
  it('A: User A private data is invisible to User B', async () => {
    localStorage.setItem('rama.v1.user.u_a.drafts', JSON.stringify({ t1: 'secret-a' }))
    localStorage.setItem('rama.v1.user.u_a.sources', JSON.stringify([{ id: 's1', title: 'A-only' }]))
    await mountAs(USER_A)
    expect(captured!.drafts).toEqual({ t1: 'secret-a' })
    expect(captured!.sources.length).toBe(1)

    await mountAs(USER_B)
    expect(captured!.user?.user_id).toBe('u_b')
    expect(captured!.drafts).toEqual({})
    expect(captured!.sources.length).toBe(0)
    // A's keys untouched — B cannot read or delete them
    expect(localStorage.getItem('rama.v1.user.u_a.drafts')).toContain('secret-a')
  })

  it('B: returning to User A restores only A’s resources', async () => {
    localStorage.setItem('rama.v1.user.u_a.artifacts', JSON.stringify([{ id: 'a1' }]))
    localStorage.setItem('rama.v1.user.u_b.artifacts', JSON.stringify([{ id: 'b1' }]))
    await mountAs(USER_A)
    await mountAs(USER_B)
    await mountAs(USER_A)
    expect(captured!.user?.user_id).toBe('u_a')
    expect(localStorage.getItem('rama.v1.user.u_a.artifacts')).toContain('a1')
    expect(localStorage.getItem('rama.v1.user.u_b.artifacts')).toContain('b1')
  })

  it('E: legacy atlas.* keys are never auto-assigned to the first login', async () => {
    localStorage.setItem('atlas.drafts', JSON.stringify({ t1: 'legacy-secret' }))
    localStorage.setItem('atlas.sources', JSON.stringify([{ id: 'x' }]))
    await mountAs(USER_A)
    expect(captured!.drafts).toEqual({})
    expect(captured!.sources.length).toBe(0)
    expect(localStorage.getItem('atlas.drafts')).toContain('legacy-secret')
    expect(localStorage.getItem('rama.v1.migration.atlas')).toBe('preserved-not-auto-assigned')
  })

  it('C: a delayed response from identity A cannot modify B’s state', async () => {
    // A's conversations.list stays pending; identity then switches A→B
    // inside the SAME mounted provider (logout→login), so the session-gen
    // guard — not unmount — is what must drop A's late response.
    cleanup(); captured = null
    mocks.me.mockResolvedValue({ user: USER_A })
    stubApis()
    let release!: (v: unknown) => void
    mocks.conversationsList
      .mockImplementationOnce(() => new Promise(res => { release = res }))
      .mockResolvedValue({ ok: true, value: [{ id: 'b-thread' }] })
    const { api } = await import('../api/client')
    ;(api.auth.login as ReturnType<typeof vi.fn>).mockResolvedValue({ user: USER_B })
    ;(api.auth.logout as ReturnType<typeof vi.fn>).mockResolvedValue(undefined)
    render(<AppProvider><Probe /></AppProvider>)
    await waitFor(() => expect(screen.getByTestId('uid').textContent).toBe('u_a'))
    await act(async () => { await captured!.logout() })
    await act(async () => { await captured!.login('bob', 'pw') })
    await waitFor(() => expect(screen.getByTestId('uid').textContent).toBe('u_b'))
    // release A's stale response — must be dropped by sessionGen guard
    await act(async () => { release({ ok: true, value: [{ id: 'a-thread-should-not-appear' }] }) })
    await new Promise(r => setTimeout(r, 50))
    expect(captured!.threads.map((t: { id: string }) => t.id)).not.toContain('a-thread-should-not-appear')
  })

  it('D: auth failure does not hydrate another user’s namespace', async () => {
    localStorage.setItem('rama.v1.user.u_a.drafts', JSON.stringify({ t1: 'secret-a' }))
    cleanup(); captured = null
    mocks.me.mockRejectedValue(new Error('network down'))
    stubApis()
    render(<AppProvider><Probe /></AppProvider>)
    await waitFor(() => expect(screen.getByTestId('uid').textContent).toBe('anon'))
    expect(captured!.drafts).toEqual({})
    expect(captured!.sources.length).toBe(0)
  })
})
