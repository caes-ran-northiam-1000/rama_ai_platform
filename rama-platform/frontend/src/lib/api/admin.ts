import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from './client'
import { getCsrfToken, ensureCsrfToken } from './ramaAdapter'

// V4 admin console ported to V5 — /api/admin/* with X-Rama-Admin-Key second factor.
// The key lives in sessionStorage for this tab only (never persisted).

const KEY_STORAGE = 'rama.adminKey'
const KEY_HEADER = 'X-Rama-Admin-Key'

export function getAdminKey(): string | null {
  try { return sessionStorage.getItem(KEY_STORAGE) } catch { return null }
}
export function setAdminKey(key: string | null) {
  try { key ? sessionStorage.setItem(KEY_STORAGE, key) : sessionStorage.removeItem(KEY_STORAGE) } catch { /* ignore */ }
}
export function lockAdmin() { setAdminKey(null); window.dispatchEvent(new Event('rama:admin-locked')) }

async function adminApi<T = Record<string, unknown>>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  if (!getCsrfToken()) await ensureCsrfToken()
  const csrf = getCsrfToken()
  const res = await fetch(`/api${path}`, {
    method: opts.method ?? (opts.body !== undefined ? 'POST' : 'GET'),
    credentials: 'same-origin',
    headers: {
      ...(opts.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(csrf ? { 'X-CSRF-Token': csrf } : {}),
      ...(getAdminKey() ? { [KEY_HEADER]: getAdminKey()! } : {}),
    },
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    // A rejected/expired admin key locks the console back to the gate.
    if (getAdminKey() && (res.status === 401 || res.status === 403)) {
      setAdminKey(null)
      window.dispatchEvent(new Event('rama:admin-locked'))
    }
    const detail = (data as Record<string, unknown>)?.detail
    throw new Error(typeof detail === 'string' ? detail : `HTTP ${res.status}`)
  }
  return data as T
}

export interface AdminUser {
  user_id: string; username: string; email: string; is_admin: boolean
  account_status: string; verification_required: boolean
  created_at: string; first_name?: string; last_name?: string
}
export type FeedbackRow = Record<string, string | number | null | undefined>
export interface RecoveryRequest {
  request_id: string; timestamp: string; lookup_value: string; username: string
  email: string; request_message: string; request_status: string; contact_verified: boolean
}
export interface AuditEvent {
  audit_id: string; timestamp: string; admin_user_id: string
  action: string; request_id?: string; subject_user_id?: string
}

const fmtDate = (iso?: string | number | null) => {
  if (iso == null || iso === '') return '—'
  const d = new Date(typeof iso === 'number' ? iso * (iso < 1e12 ? 1000 : 1) : String(iso))
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
}

const REVIEW_TYPES = ['accuracy', 'completeness', 'clarity', 'tone', 'factuality', 'safety', 'style', 'grounding', 'other']

export { adminApi as adminFetch }
