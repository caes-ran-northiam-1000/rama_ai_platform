import { encodeChartFence, type ChartBlockData } from './chartBlock'
import { escapeMarkdown } from './markdownBundle'

/**
 * Builds Markdown for content taken from elsewhere in the app (a selected
 * passage, a captured chart) so it can be inserted into an open document.
 * Insertion goes through a window event so the toolbar does not need to know
 * which document is open.
 */
export const DOCUMENT_INSERT_EVENT = 'rama:document-insert'

export interface DocumentInsertDetail {
  markdown: string
}

/** A passage as a blockquote with attribution to its source. Markdown syntax in the passage is escaped, so it stays literal text. */
export function quoteMarkdown(text: string, source: string): string {
  const quoted = text.trim().split('\n').map(line => `> ${escapeMarkdown(line).replace(/^(\s*)#/, '$1\\#')}`).join('\n')
  const attribution = source.trim() ? `\n>\n> — ${source.trim().replace(/\s+/g, ' ')}` : ''
  return `${quoted}${attribution}`
}

/** An image with an optional caption and reference id, in the form the exporters number. */
export function imageMarkdown(options: { src: string; alt: string; caption?: string; id?: string }): string {
  const alt = options.alt.replace(/[[\]]/g, '')
  const title = [options.caption?.trim(), options.id ? `{#${options.id}}` : ''].filter(Boolean).join(' ').replace(/"/g, "'")
  return `![${alt}](${options.src}${title ? ` "${title}"` : ''})`
}

export function chartMarkdown(data: ChartBlockData): string {
  return encodeChartFence(data)
}

/** Appends a block to the end of a document's Markdown, separated by a blank line. */
export function appendToDocument(content: string, markdown: string): string {
  const base = content.replace(/\s+$/, '')
  return base ? `${base}\n\n${markdown}\n` : `${markdown}\n`
}

export function dispatchDocumentInsert(markdown: string): void {
  if (typeof window === 'undefined') return
  window.dispatchEvent(new CustomEvent<DocumentInsertDetail>(DOCUMENT_INSERT_EVENT, { detail: { markdown } }))
}

export function subscribeDocumentInsert(handler: (markdown: string) => void): () => void {
  if (typeof window === 'undefined') return () => undefined
  const listener = (event: Event) => {
    const detail = (event as CustomEvent<DocumentInsertDetail>).detail
    if (detail && typeof detail.markdown === 'string') handler(detail.markdown)
  }
  window.addEventListener(DOCUMENT_INSERT_EVENT, listener)
  return () => window.removeEventListener(DOCUMENT_INSERT_EVENT, listener)
}

/**
 * Captures a rendered node (a chart or a passage with formatting) as a PNG
 * data URL, using the same library as the existing PNG export.
 */
export async function captureNodeAsDataUrl(node: HTMLElement): Promise<string> {
  const { toPng } = await import('html-to-image')
  return toPng(node, { pixelRatio: 2, backgroundColor: '#ffffff' })
}
