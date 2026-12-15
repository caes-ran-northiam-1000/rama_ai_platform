/**
 * Shared HTTP layer for the Rama API adapter — CSRF session state, auth
 * headers, bounded fetch, and the typed `rama()` request helper every domain
 * module composes on top of.
 */

// ---------------------------------------------------------------------------
// session / CSRF
// ---------------------------------------------------------------------------

let csrfToken: string | null = null
export function getCsrfToken(): string | null { return csrfToken }
export async function ensureCsrfToken(): Promise<void> { await ensureCsrf() }
let onUnauthorized: (() => void) | null = null

export function setUnauthorizedHandler(fn: (() => void) | null): void {
  onUnauthorized = fn
}

export function setCsrfToken(token: string | null): void {
  csrfToken = token
}

/** Clears the session token and notifies the unauthorized handler. */
export function handleUnauthorized(): void {
  csrfToken = null
  onUnauthorized?.()
}

export interface RamaUser {
  user_id: string
  username: string
  email?: string
  is_admin?: boolean
  verification_required?: boolean
  [key: string]: unknown
}

export interface RamaSession {
  user: RamaUser | null
  csrf_token: string | null
  via?: string
}

export function authHeaders(json: boolean): Record<string, string> {
  const h: Record<string, string> = { 'X-Rama-Client': 'web' }
  if (json) h['Content-Type'] = 'application/json'
  if (csrfToken) h['X-CSRF-Token'] = csrfToken
  return h
}

export async function parseError(res: Response): Promise<Error> {
  let msg = res.statusText || `Rama API error ${res.status}`
  try {
    const body = await res.json()
    const detail = body?.detail ?? body?.error
    if (typeof detail === 'string') msg = detail
    else if (Array.isArray(detail)) msg = detail.map((d: { msg?: string }) => d?.msg ?? String(d)).join('; ')
    else if (detail && typeof detail === 'object' && typeof detail.message === 'string') msg = detail.message
  } catch { /* non-JSON body */ }
  const err = new Error(msg) as Error & { status?: number }
  err.status = res.status
  return err
}

// Bounded waits for ordinary API calls — a hung request must not leave a
// UI control spinning forever. Long-running endpoints (evals, ingestion,
// model loads, uploads, local media inference) opt into LONG_TIMEOUT_MS;
// pass timeoutMs: 0 to disable entirely.
export const API_TIMEOUT_MS = 60_000
export const LONG_TIMEOUT_MS = 10 * 60_000

export async function timedFetch(path: string, init: RequestInit = {},
    timeoutMs: number = API_TIMEOUT_MS): Promise<Response> {
  if (!timeoutMs) return fetch(path, init)
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    return await fetch(path, { ...init, signal: controller.signal })
  } catch (err) {
    if (controller.signal.aborted) {
      const e = new Error('The request timed out. Check your connection and try again.') as Error & { status?: number }
      e.status = 0
      throw e
    }
    throw err
  } finally {
    clearTimeout(timer)
  }
}

export async function rama<T>(path: string, opts: { method?: string; body?: unknown; auth?: boolean; timeoutMs?: number } = {}): Promise<T> {
  if (opts.auth !== false && !csrfToken) await ensureCsrf()
  const res = await timedFetch(path, {
    method: opts.method ?? (opts.body !== undefined ? 'POST' : 'GET'),
    credentials: 'same-origin',
    headers: authHeaders(opts.body !== undefined),
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined
  }, opts.timeoutMs ?? API_TIMEOUT_MS)
  if (res.status === 401 && opts.auth !== false) {
    csrfToken = null
    onUnauthorized?.()
  }
  if (!res.ok) throw await parseError(res)
  return (res.status === 204 ? undefined : await res.json()) as T
}

export async function ensureCsrf(): Promise<void> {
  if (csrfToken) return
  try {
    const me = await timedFetch('/api/auth/me', { credentials: 'same-origin' })
    if (me.ok) {
      const body = (await me.json().catch(() => null)) as RamaSession | null
      csrfToken = body?.csrf_token ?? null
    }
  } catch { /* offline */ }
}

interface JsonRequestOptions {
  method?: 'GET' | 'POST' | 'DELETE'
  body?: unknown
  signal?: AbortSignal
}

/** Same-origin JSON requests for feature APIs that aren't part of ramaAdapter yet. */
export async function requestJson<T>(url: string, options: JsonRequestOptions = {}): Promise<T> {
  const method = options.method ?? 'GET'
  const hasBody = options.body !== undefined
  if (method !== 'GET' && !csrfToken) await ensureCsrf()
  const response = await fetch(url, {
    method,
    credentials: 'same-origin',
    headers: authHeaders(hasBody),
    body: hasBody ? JSON.stringify(options.body) : undefined,
    signal: options.signal,
  })
  if (response.status === 401) handleUnauthorized()
  if (!response.ok) throw await parseError(response)
  return (response.status === 204 ? undefined : await response.json()) as T
}

export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException
    ? error.name === 'AbortError'
    : error instanceof Error && error.name === 'AbortError'
}
