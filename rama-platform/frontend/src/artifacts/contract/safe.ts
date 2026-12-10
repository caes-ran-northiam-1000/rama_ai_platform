import { z } from 'zod'
import { LIMITS } from './limits'

// Hosts the browser may fetch from without being asked. Exact hostnames only.
export const LOAD_HOSTS: ReadonlySet<string> = new Set<string>([
  'unpkg.com', 'cdn.jsdelivr.net', 'esm.sh', 'tiles.openfreemap.org',
])

export const LoadUrl = z.string().max(LIMITS.url).refine((s) => {
  try {
    const u = new URL(s)
    return u.protocol === 'https:' && !u.username && !u.password && LOAD_HOSTS.has(u.hostname)
  } catch { return false }
}, { error: 'URL host is not on the allowlist' })

export const LinkUrl = z.string().max(LIMITS.url).refine((s) => {
  try {
    const u = new URL(s)
    return u.protocol === 'https:' && !u.username && !u.password
  } catch { return false }
}, { error: 'Links must be absolute https URLs' })

/** Reject a key anywhere in a parsed JSON tree. */
export function hasKey(value: unknown, forbidden: ReadonlySet<string>, depth = 0): boolean {
  if (depth > 40 || value === null || typeof value !== 'object') return false
  if (Array.isArray(value)) return value.some(v => hasKey(v, forbidden, depth + 1))
  return Object.entries(value).some(([k, v]) => forbidden.has(k) || hasKey(v, forbidden, depth + 1))
}
