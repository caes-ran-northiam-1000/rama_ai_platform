const OPEN_ANGLE = '(?:<|&lt;|&#60;|&#x3c;)'
const CLOSE_ANGLE = '(?:>|&gt;|&#62;|&#x3e;)'
const THINK_TAG = new RegExp(`${OPEN_ANGLE}\\s*(\\/?)\\s*think\\b[^>]*?${CLOSE_ANGLE}`, 'i')
const OPEN_ANGLE_PREFIXES = ['<', '&lt;', '&#60;', '&#x3c;']
const CLOSE_ANGLE_PREFIXES = ['>', '&gt;', '&#62;', '&#x3e;']

function partialThinkTagStart(text: string): number {
  for (let index = text.lastIndexOf('<'); index >= 0; index = text.lastIndexOf('<', index - 1)) {
    if (isPartialThinkTag(text.slice(index))) return index
  }
  for (let index = text.lastIndexOf('&'); index >= 0; index = text.lastIndexOf('&', index - 1)) {
    const candidate = text.slice(index, index + 6).toLowerCase()
    if (!OPEN_ANGLE_PREFIXES.some(prefix =>
      prefix.startsWith(candidate) || candidate.startsWith(prefix))) continue
    if (isPartialThinkTag(text.slice(index))) return index
  }
  return -1
}

function isPartialThinkTag(suffix: string): boolean {
  const lower = suffix.toLowerCase()
  const open = lower.match(/^(<|&lt;|&#60;|&#x3c;)/)
  if (!open) return OPEN_ANGLE_PREFIXES.some(prefix => prefix.startsWith(lower))

  const afterOpen = lower.slice(open[0].length)
  const nameMatch = afterOpen.match(/^\s*\/?\s*([a-z]*)/)
  if (!nameMatch) return !afterOpen
  const name = nameMatch[1]
  const rest = afterOpen.slice(nameMatch[0].length)
  if (!name || (name !== 'think' && 'think'.startsWith(name)) || !rest
      || /^\s+[^>]*$/.test(rest)
      || CLOSE_ANGLE_PREFIXES.some(prefix => prefix.startsWith(rest))) return true
  return false
}

export class ThinkTagFilter {
  private pending = ''
  private depth = 0

  push(chunk: string): string {
    this.pending += chunk
    let output = ''

    while (this.pending) {
      const match = this.pending.match(THINK_TAG)
      if (!match || match.index === undefined) {
        const partial = partialThinkTagStart(this.pending)
        const safeEnd = partial >= 0 ? partial : this.pending.length
        if (this.depth === 0) output += this.pending.slice(0, safeEnd)
        this.pending = partial >= 0 ? this.pending.slice(partial) : ''
        break
      }

      const before = this.pending.slice(0, match.index)
      if (this.depth === 0) output += before
      if (match[1]) this.depth = Math.max(0, this.depth - 1)
      else this.depth += 1
      this.pending = this.pending.slice(match.index + match[0].length)
    }

    return output
  }

  finish(): string {
    const tail = this.depth === 0 && partialThinkTagStart(this.pending) < 0
      ? this.pending
      : ''
    this.pending = ''
    this.depth = 0
    return tail
  }
}

export function stripThinkBlocks(text: string): string {
  const filter = new ThinkTagFilter()
  return filter.push(text) + filter.finish()
}

function stripThinkFromValue<T>(value: T): T {
  if (typeof value === 'string') return stripThinkBlocks(value) as T
  if (Array.isArray(value)) return value.map(stripThinkFromValue) as T
  if (value && typeof value === 'object') {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [key, stripThinkFromValue(item)]),
    ) as T
  }
  return value
}

export function stripThinkFromBlocks<T extends {
  text: string
  data?: Record<string, unknown>
  provenance?: Record<string, unknown>
}>(blocks: T[]): T[] {
  return blocks.map(block => ({
    ...block,
    text: stripThinkBlocks(block.text),
    data: block.data ? stripThinkFromValue(block.data) : block.data,
    provenance: block.provenance ? stripThinkFromValue(block.provenance) : block.provenance,
  }))
}
