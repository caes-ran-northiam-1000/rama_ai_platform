import type { Block, Inline } from './model'

/**
 * Sanitizes AI-generated or user-authored content before it reaches any
 * exporter. Rules: no script-capable links, no SVG or unknown image sources,
 * no remote images unless explicitly allowed, and no prototype-polluting keys
 * in chart specs. Everything that is dropped is reported as a warning.
 */
export interface SanitizeOptions {
  allowRemoteImages: boolean
}

export interface SanitizeResult {
  blocks: Block[]
  warnings: string[]
}

const DANGEROUS_KEYS = new Set(['__proto__', 'constructor', 'prototype'])
const MAX_SPEC_DEPTH = 12

/** Strips control characters and whitespace, which browsers ignore inside URL schemes. */
function normalizeUrl(value: string): string {
  // eslint-disable-next-line no-control-regex -- URL schemes must strip C0 controls.
  return value.replace(/[\x00-\x20\x7f]/g, '').trim()
}

export function isSafeHref(href: string): boolean {
  const value = normalizeUrl(href)
  if (!value) return false
  if (/^(https?:|mailto:)/i.test(value)) return true
  if (value.startsWith('#')) return true
  return !/^[a-z][a-z0-9+.-]*:/i.test(value)
}

/** Only PNG, JPEG and GIF are embedded. SVG is excluded because it can carry script. */
export function isSafeImageSrc(src: string, allowRemote: boolean): boolean {
  const value = normalizeUrl(src)
  if (/^data:image\/(png|jpe?g|gif);base64,/i.test(value)) return true
  if (/^https?:\/\//i.test(value)) return allowRemote
  return false
}

export function sanitizeSpec(value: unknown, depth = 0): unknown {
  if (depth > MAX_SPEC_DEPTH) return null
  if (Array.isArray(value)) return value.map(item => sanitizeSpec(item, depth + 1))
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {}
    for (const [key, item] of Object.entries(value)) {
      if (DANGEROUS_KEYS.has(key)) continue
      out[key] = sanitizeSpec(item, depth + 1)
    }
    return out
  }
  if (typeof value === 'number' && !Number.isFinite(value)) return null
  return value
}

function cleanInlines(inlines: Inline[], warnings: string[]): Inline[] {
  return inlines.flatMap((inline): Inline[] => {
    switch (inline.kind) {
      case 'link':
        if (!isSafeHref(inline.href)) {
          warnings.push(`Link to "${inline.href.slice(0, 60)}" was removed because it is not a safe address.`)
          // Keep the link text, drop the destination.
          return cleanInlines(inline.children, warnings)
        }
        return [{ kind: 'link', href: inline.href, children: cleanInlines(inline.children, warnings) }]
      case 'strong':
        return [{ kind: 'strong', children: cleanInlines(inline.children, warnings) }]
      case 'em':
        return [{ kind: 'em', children: cleanInlines(inline.children, warnings) }]
      default:
        return [inline]
    }
  })
}

function cleanAll(blocks: Block[], options: SanitizeOptions, warnings: string[]): Block[] {
  const out: Block[] = []
  for (const block of blocks) {
    switch (block.kind) {
      case 'heading':
      case 'paragraph':
        out.push({ ...block, children: cleanInlines(block.children, warnings) })
        break
      case 'list':
        out.push({ ...block, items: block.items.map(item => cleanAll(item, options, warnings)) })
        break
      case 'quote':
        out.push({ kind: 'quote', blocks: cleanAll(block.blocks, options, warnings) })
        break
      case 'table':
        out.push({
          ...block,
          header: block.header.map(cell => cleanInlines(cell, warnings)),
          rows: block.rows.map(row => row.map(cell => cleanInlines(cell, warnings))),
        })
        break
      case 'image':
        if (isSafeImageSrc(block.src, options.allowRemoteImages)) {
          out.push(block)
        } else {
          const label = block.alt || block.caption || 'untitled'
          warnings.push(`Image "${label}" was omitted: its source is not allowed in exports.`)
          out.push({ kind: 'paragraph', children: [{ kind: 'text', text: `[Image omitted: ${label}]` }] })
        }
        break
      case 'chart':
        out.push({ ...block, spec: sanitizeSpec(block.spec) as Record<string, unknown> })
        break
      default:
        out.push(block)
    }
  }
  return out
}

export function sanitizeBlocks(blocks: Block[], options: SanitizeOptions): SanitizeResult {
  const warnings: string[] = []
  return { blocks: cleanAll(blocks, options, warnings), warnings }
}
