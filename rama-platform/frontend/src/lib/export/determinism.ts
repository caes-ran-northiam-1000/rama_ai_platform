/**
 * Deterministic export settings. Re-exporting the same artifact must produce
 * the same bytes, so every source of drift (pixel ratio, timestamps, library
 * versions, object key order) is pinned here.
 */
export const RENDER_SETTINGS = {
  pixelRatio: 2,
  chartWidth: 900,
  chartHeight: 500,
  background: '#ffffff',
  timeoutMs: 8000,
} as const

export const EXPORT_LIBRARY_VERSIONS = {
  marked: '14.1.4',
  docx: '9.16.2',
  jspdf: '2.5.2',
  'pdf-lib': '1.17.1',
  pptxgenjs: '3.12.0',
  jszip: '3.10.2',
} as const

function sortKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortKeys)
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {}
    for (const key of Object.keys(value).sort()) {
      out[key] = sortKeys((value as Record<string, unknown>)[key])
    }
    return out
  }
  return value
}

/** JSON with object keys sorted, so equal specs serialize identically. */
export function stableStringify(value: unknown): string {
  return JSON.stringify(sortKeys(value))
}

/** FNV-1a, 32-bit. Stable across runs and environments; not for security. */
export function hash32(input: string): number {
  let hash = 0x811c9dc5
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return hash >>> 0
}

export function hashHex(input: string): string {
  return hash32(input).toString(16).padStart(8, '0')
}

/** The artifact's last-changed time, used as document metadata so exports are reproducible. */
export function deterministicDate(updatedAt: string): Date {
  const parsed = new Date(updatedAt)
  return Number.isNaN(parsed.getTime()) ? new Date(0) : parsed
}
