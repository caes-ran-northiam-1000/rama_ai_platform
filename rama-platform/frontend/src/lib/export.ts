import type { ChatMessage, ChatThread, Artifact } from '../types'
import { buildImageMarkdownArchive } from './images/inlineImages'

function escapeHtml(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;')
}

function download(name: string, mime: string, data: string | Uint8Array) {
  const blob = new Blob([typeof data === 'string' ? data : data.slice().buffer as ArrayBuffer], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url; a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 4000)
}

export function toMarkdown(thread: ChatThread | undefined, messages: ChatMessage[]): string {
  const lines = [`# ${thread?.title ?? 'Conversation'}`, '']
  for (const m of messages) {
    lines.push(`**${m.role === 'user' ? 'You' : 'Rama'}** · ${new Date(m.createdAt).toLocaleString()}`)
    lines.push('', m.content, '')
    if (m.citations?.length) {
      lines.push('_Sources: ' + m.citations.map(c => c.title).join('; ') + '_', '')
    }
  }
  return lines.join('\n')
}

export function exportMarkdown(thread: ChatThread | undefined, messages: ChatMessage[]) {
  download(`${(thread?.title ?? 'rama-thread').replace(/[^a-z0-9]+/gi,'-').toLowerCase()}.md`, 'text/markdown', toMarkdown(thread, messages))
}

export function exportText(thread: ChatThread | undefined, messages: ChatMessage[]) {
  const text = messages.map(m => `${m.role.toUpperCase()}:\n${m.content}`).join('\n\n---\n\n')
  download(`${(thread?.title ?? 'rama-thread').replace(/[^a-z0-9]+/gi,'-').toLowerCase()}.txt`, 'text/plain', text)
}

export function exportDoc(thread: ChatThread | undefined, messages: ChatMessage[]) {
  const body = messages.map(m => `<h3>${m.role === 'user' ? 'You' : 'Rama'}</h3><div style="white-space:pre-wrap;font-family:Georgia,serif">${escapeHtml(m.content)}</div>`).join('<hr/>')
  const html = `<html xmlns:w="urn:schemas-microsoft-com:office:word"><head><meta charset="utf-8"></head><body><h1>${escapeHtml(thread?.title ?? 'Conversation')}</h1>${body}</body></html>`
  download(`${(thread?.title ?? 'rama-thread').replace(/[^a-z0-9]+/gi,'-').toLowerCase()}.doc`, 'application/msword', html)
}

export function exportPdf(thread: ChatThread | undefined, messages: ChatMessage[]) {
  const win = window.open('', '_blank')
  if (!win) return false
  const body = messages.map(m => `<h3>${m.role === 'user' ? 'You' : 'Rama'}</h3><div style="white-space:pre-wrap;font-family:Georgia,serif;line-height:1.6">${escapeHtml(m.content)}</div>`).join('<hr/>')
  win.document.write(`<html><head><title>${escapeHtml(thread?.title ?? 'Conversation')}</title></head><body onload="window.print()"><h1>${escapeHtml(thread?.title ?? 'Conversation')}</h1>${body}</body></html>`)
  win.document.close()
  return true
}

export async function exportArtifact(a: Artifact, format: 'md' | 'doc' | 'json') {
  const safe = a.title.replace(/[^a-z0-9]+/gi,'-').toLowerCase()
  if (format === 'json') download(`${safe}.json`, 'application/json', JSON.stringify(a, null, 2))
  else if (format === 'doc') download(`${safe}.doc`, 'application/msword', `<html><body><h1>${escapeHtml(a.title)}</h1><div style="white-space:pre-wrap">${escapeHtml(a.content)}</div></body></html>`)
  else {
    const markdown = `# ${a.title}\n\n${a.content}`
    const archive = await buildImageMarkdownArchive(markdown, a.title)
    download(archive?.filename ?? `${safe}.md`, archive ? 'application/zip' : 'text/markdown;charset=utf-8', archive?.bytes ?? markdown)
  }
}
