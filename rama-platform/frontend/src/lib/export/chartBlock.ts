import { sanitizeSpec } from './sanitize'

/** A chart stored in a document as a fenced ```chart block containing JSON. */
export interface ChartBlockData {
  spec: Record<string, unknown>
  caption?: string
  id?: string
}

const ID_PATTERN = /^[A-Za-z0-9_-]{1,64}$/

/**
 * Serializes a chart to the Markdown fence used by the editor and exporters.
 * Shape: { "id", "caption", "spec": {...} }. A bare spec object is also accepted on read.
 */
export function encodeChartFence(data: ChartBlockData): string {
  const payload: Record<string, unknown> = {}
  if (data.id) payload.id = data.id
  if (data.caption) payload.caption = data.caption
  payload.spec = data.spec
  return `\`\`\`chart\n${JSON.stringify(payload, null, 2)}\n\`\`\``
}

export function decodeChartFence(body: string): ChartBlockData | null {
  let parsed: unknown
  try {
    parsed = JSON.parse(body)
  } catch {
    return null
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
  const obj = parsed as Record<string, unknown>
  const rawSpec = 'spec' in obj ? obj.spec : obj
  if (!rawSpec || typeof rawSpec !== 'object' || Array.isArray(rawSpec)) return null
  const id = typeof obj.id === 'string' && ID_PATTERN.test(obj.id) ? obj.id : undefined
  const caption = typeof obj.caption === 'string' && obj.caption.trim() ? obj.caption.trim() : undefined
  return { spec: sanitizeSpec(rawSpec) as Record<string, unknown>, caption, id }
}
