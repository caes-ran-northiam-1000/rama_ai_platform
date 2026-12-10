import { marked, type Token, type Tokens } from 'marked'
import { decodeChartFence } from './chartBlock'

/**
 * Format-neutral document model. Every exporter (DOCX, PDF, HTML, Markdown
 * bundle, slides) consumes this instead of re-parsing text, so the rules for
 * emphasis, links, figures and tables live in one place.
 */
export type Inline =
  | { kind: 'text'; text: string }
  | { kind: 'strong'; children: Inline[] }
  | { kind: 'em'; children: Inline[] }
  | { kind: 'code'; text: string }
  | { kind: 'link'; href: string; children: Inline[] }
  /** Cross-reference to a figure id, written as @fig:id in the source. */
  | { kind: 'ref'; key: string }
  | { kind: 'break' }

export type Align = 'left' | 'center' | 'right' | null

export type Block =
  | { kind: 'heading'; level: 1 | 2 | 3 | 4 | 5 | 6; children: Inline[] }
  | { kind: 'paragraph'; children: Inline[] }
  | { kind: 'list'; ordered: boolean; items: Block[][] }
  | { kind: 'quote'; blocks: Block[] }
  | { kind: 'code'; lang: string; text: string }
  | { kind: 'table'; align: Align[]; header: Inline[][]; rows: Inline[][][] }
  | { kind: 'image'; src: string; alt: string; caption?: string; id?: string }
  | { kind: 'chart'; spec: Record<string, unknown>; caption?: string; id?: string }
  | { kind: 'rule' }

const NAMED_ENTITIES: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' }

export function decodeEntities(text: string): string {
  return text.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (match, body: string) => {
    if (body[0] === '#') {
      const isHex = body[1] === 'x' || body[1] === 'X'
      const code = isHex ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10)
      return Number.isFinite(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : match
    }
    return NAMED_ENTITIES[body.toLowerCase()] ?? match
  })
}

/** Splits a caption like "Q3 revenue {#q3}" into its caption and figure id. */
export function splitCaption(raw: string): { caption?: string; id?: string } {
  const match = /\s*\{#([A-Za-z0-9_-]{1,64})\}\s*$/.exec(raw)
  const id = match ? match[1] : undefined
  const caption = (match ? raw.slice(0, match.index) : raw).trim()
  return { caption: caption || undefined, id }
}

const REF_SPLIT = /@fig:([A-Za-z0-9_-]+)/

function splitRefs(text: string): Inline[] {
  if (!text) return []
  if (!text.includes('@fig:')) return [{ kind: 'text', text }]
  const out: Inline[] = []
  text.split(REF_SPLIT).forEach((piece, index) => {
    if (index % 2 === 1) out.push({ kind: 'ref', key: piece })
    else if (piece) out.push({ kind: 'text', text: piece })
  })
  return out
}

function clampLevel(depth: number): 1 | 2 | 3 | 4 | 5 | 6 {
  return Math.min(6, Math.max(1, depth)) as 1 | 2 | 3 | 4 | 5 | 6
}

function inlinesFrom(tokens: Token[] = []): Inline[] {
  const out: Inline[] = []
  for (const token of tokens) {
    switch (token.type) {
      case 'text': {
        const t = token as Tokens.Text
        if (t.tokens?.length) out.push(...inlinesFrom(t.tokens))
        else out.push(...splitRefs(decodeEntities(t.text)))
        break
      }
      case 'escape':
        out.push(...splitRefs((token as unknown as { text: string }).text))
        break
      case 'strong':
        out.push({ kind: 'strong', children: inlinesFrom((token as Tokens.Strong).tokens) })
        break
      case 'em':
        out.push({ kind: 'em', children: inlinesFrom((token as Tokens.Em).tokens) })
        break
      case 'del':
        out.push(...inlinesFrom((token as unknown as { tokens: Token[] }).tokens))
        break
      case 'codespan':
        out.push({ kind: 'code', text: decodeEntities((token as Tokens.Codespan).text) })
        break
      case 'link': {
        const t = token as Tokens.Link
        out.push({ kind: 'link', href: t.href, children: inlinesFrom(t.tokens) })
        break
      }
      case 'image':
        // Inline (non-figure) images degrade to their alt text.
        out.push({ kind: 'text', text: (token as Tokens.Image).text ?? '' })
        break
      case 'br':
        out.push({ kind: 'break' })
        break
      default: {
        const raw = (token as { raw?: string }).raw ?? ''
        if (raw) out.push({ kind: 'text', text: raw })
      }
    }
  }
  return out
}

function paragraphBlock(t: Tokens.Paragraph): Block {
  const meaningful = (t.tokens ?? []).filter(
    tok => tok.type !== 'space' && !(tok.type === 'text' && !(tok as Tokens.Text).text.trim()),
  )
  // A paragraph holding only an image becomes a figure, so it can be numbered and captioned.
  if (meaningful.length === 1 && meaningful[0].type === 'image') {
    const img = meaningful[0] as Tokens.Image
    const { caption, id } = splitCaption(img.title ?? '')
    return { kind: 'image', src: img.href, alt: img.text ?? '', caption, id }
  }
  return { kind: 'paragraph', children: inlinesFrom(t.tokens ?? []) }
}

function blockFrom(token: Token): Block[] {
  switch (token.type) {
    case 'heading': {
      const t = token as Tokens.Heading
      return [{ kind: 'heading', level: clampLevel(t.depth), children: inlinesFrom(t.tokens) }]
    }
    case 'paragraph':
      return [paragraphBlock(token as Tokens.Paragraph)]
    case 'text': {
      const t = token as Tokens.Text
      return [{ kind: 'paragraph', children: t.tokens ? inlinesFrom(t.tokens) : splitRefs(decodeEntities(t.text)) }]
    }
    case 'list': {
      const t = token as Tokens.List
      return [{ kind: 'list', ordered: t.ordered, items: t.items.map(item => blocksFrom(item.tokens)) }]
    }
    case 'blockquote':
      return [{ kind: 'quote', blocks: blocksFrom((token as Tokens.Blockquote).tokens) }]
    case 'code': {
      const t = token as Tokens.Code
      const lang = (t.lang ?? '').trim()
      if (lang.toLowerCase() === 'chart') {
        const data = decodeChartFence(t.text)
        if (data) return [{ kind: 'chart', spec: data.spec, caption: data.caption, id: data.id }]
      }
      return [{ kind: 'code', lang, text: t.text }]
    }
    case 'table': {
      const t = token as Tokens.Table
      return [{
        kind: 'table',
        align: t.align,
        header: t.header.map(cell => inlinesFrom(cell.tokens)),
        rows: t.rows.map(row => row.map(cell => inlinesFrom(cell.tokens))),
      }]
    }
    case 'hr':
      return [{ kind: 'rule' }]
    case 'html':
      // Raw HTML is shown as literal text, never interpreted.
      return [{ kind: 'paragraph', children: [{ kind: 'text', text: (token as Tokens.HTML).text }] }]
    default:
      return []
  }
}

function blocksFrom(tokens: Token[]): Block[] {
  const out: Block[] = []
  for (const token of tokens) out.push(...blockFrom(token))
  return out
}

export function parseMarkdown(source: string): Block[] {
  return blocksFrom(marked.lexer(source) as Token[])
}

/** Visits every block in document order, descending into quotes and lists. */
export function forEachBlock(blocks: Block[], visit: (block: Block) => void): void {
  for (const block of blocks) {
    visit(block)
    if (block.kind === 'quote') forEachBlock(block.blocks, visit)
    if (block.kind === 'list') for (const item of block.items) forEachBlock(item, visit)
  }
}

/** Visits every inline node in the document, including nested emphasis, links and table cells. */
export function forEachInlineIn(blocks: Block[], visit: (inline: Inline) => void): void {
  const walk = (inlines: Inline[]): void => {
    for (const inline of inlines) {
      visit(inline)
      if (inline.kind === 'strong' || inline.kind === 'em' || inline.kind === 'link') walk(inline.children)
    }
  }
  forEachBlock(blocks, block => {
    if (block.kind === 'heading' || block.kind === 'paragraph') walk(block.children)
    if (block.kind === 'table') {
      block.header.forEach(walk)
      block.rows.forEach(row => row.forEach(walk))
    }
  })
}

export type RefResolver = (key: string) => string

export function inlineToPlain(inlines: Inline[], resolve: RefResolver = key => `@fig:${key}`): string {
  return inlines.map((inline): string => {
    switch (inline.kind) {
      case 'text':
      case 'code':
        return inline.text
      case 'strong':
      case 'em':
      case 'link':
        return inlineToPlain(inline.children, resolve)
      case 'ref':
        return resolve(inline.key)
      case 'break':
        return ' '
    }
  }).join('')
}

/** Plain text of a leaf block. Containers (lists, quotes) return '' and are walked separately. */
export function leafBlockText(block: Block, resolve?: RefResolver): string {
  switch (block.kind) {
    case 'heading':
    case 'paragraph':
      return inlineToPlain(block.children, resolve)
    case 'code':
      return block.text
    case 'table':
      return [...block.header, ...block.rows.flat()].map(cell => inlineToPlain(cell, resolve)).join(' ')
    case 'image':
      return block.alt
    case 'chart':
      return block.caption ?? ''
    default:
      return ''
  }
}

export function plainText(blocks: Block[], resolve?: RefResolver): string {
  const parts: string[] = []
  forEachBlock(blocks, block => {
    const text = leafBlockText(block, resolve)
    if (text) parts.push(text)
  })
  return parts.join('\n')
}
