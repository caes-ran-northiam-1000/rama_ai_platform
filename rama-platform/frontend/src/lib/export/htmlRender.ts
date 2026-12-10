import type { Block, Inline } from './model'
import type { PreparedDocument } from './prepare'
import { figureKey, refLabel, type FigureEntry } from './figures'
import { dataUrlFor } from './images'
import type { ExportPreset } from './presets'

export function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

export function slugify(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'section'
}

const CONTENT_SECURITY_POLICY = "default-src 'none'; img-src data:; style-src 'unsafe-inline'"

function cssFor(preset: ExportPreset): string {
  const family = preset.font === 'serif' ? "Georgia, 'Times New Roman', serif" : "system-ui, Arial, sans-serif"
  const pageName = preset.pageSize === 'letter' ? 'letter' : preset.pageSize.toUpperCase()
  const orientation = preset.orientation === 'landscape' ? 'landscape' : 'portrait'
  const m = preset.margins
  return `
:root { color-scheme: light; }
html, body { background: #ffffff; color: #222222; }
body { font-family: ${family}; font-size: ${preset.bodySize + 1}px; line-height: 1.55; margin: 0; }
main { max-width: 760px; margin: 0 auto; padding: ${m.top}px ${m.right}px ${m.bottom}px ${m.left}px; box-sizing: border-box; }
h1, h2, h3, h4, h5, h6 { color: ${preset.accent}; line-height: 1.25; margin: 1.4em 0 0.5em; }
h1 { font-size: 2em; border-bottom: 2px solid ${preset.accent}; padding-bottom: 0.2em; }
h2 { font-size: 1.5em; } h3 { font-size: 1.25em; }
p, ul, ol, blockquote, table, pre { margin: 0 0 1em; }
blockquote { border-left: 3px solid #bbbbbb; margin-left: 0; padding-left: 1em; color: #555555; font-style: italic; }
pre { background: #f3f4f6; padding: 0.8em 1em; overflow-x: auto; font-size: 0.9em; }
code { font-family: Consolas, 'Courier New', monospace; background: #f3f4f6; padding: 0 0.2em; border-radius: 3px; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; display: block; overflow-x: auto; }
th, td { border: 1px solid #cccccc; padding: 0.4em 0.7em; vertical-align: top; }
th { background: #e8eef5; text-align: left; }
figure { margin: 1.5em auto; text-align: center; page-break-inside: avoid; }
figure img { max-width: 100%; height: auto; }
figcaption { font-size: 0.9em; color: #555555; margin-top: 0.4em; }
.missing { color: #9a3412; font-style: italic; }
hr { border: none; border-top: 1px solid #bbbbbb; margin: 2em 0; }
header.page-header, footer.page-footer { color: #888888; font-size: 0.8em; text-align: right; }
footer.page-footer { text-align: center; margin-top: 3em; }
@media print {
  @page { size: ${pageName} ${orientation}; margin: 0; }
  main { padding: 0; max-width: none; }
  a { color: inherit; }
}`
}

class HtmlWriter {
  private figureCursor = 0

  constructor(private readonly doc: PreparedDocument) {}

  inlines(inlines: Inline[]): string {
    return inlines.map(inline => {
      switch (inline.kind) {
        case 'text':
          return escapeHtml(inline.text)
        case 'code':
          return `<code>${escapeHtml(inline.text)}</code>`
        case 'strong':
          return `<strong>${this.inlines(inline.children)}</strong>`
        case 'em':
          return `<em>${this.inlines(inline.children)}</em>`
        case 'link':
          return `<a href="${escapeHtml(inline.href)}" rel="noopener noreferrer">${this.inlines(inline.children)}</a>`
        case 'ref': {
          const entry = this.doc.byId.get(inline.key)
          const label = escapeHtml(refLabel(inline.key, this.doc.byId))
          return entry?.id ? `<a href="#fig-${escapeHtml(entry.id)}">${label}</a>` : label
        }
        case 'break':
          return '<br>'
      }
    }).join('')
  }

  block(block: Block): string {
    switch (block.kind) {
      case 'heading': {
        const text = this.inlines(block.children)
        const plain = block.children.map(i => ('text' in i ? i.text : '')).join('')
        return `<h${block.level} id="${slugify(plain)}">${text}</h${block.level}>`
      }
      case 'paragraph':
        return `<p>${this.inlines(block.children)}</p>`
      case 'list': {
        const tag = block.ordered ? 'ol' : 'ul'
        const items = block.items.map(item => `<li>${item.map(inner => this.block(inner)).join('')}</li>`).join('')
        return `<${tag}>${items}</${tag}>`
      }
      case 'quote':
        return `<blockquote>${block.blocks.map(inner => this.block(inner)).join('')}</blockquote>`
      case 'code':
        return `<pre><code${block.lang ? ` class="language-${escapeHtml(block.lang.replace(/[^a-z0-9+-]/gi, ''))}"` : ''}>${escapeHtml(block.text)}</code></pre>`
      case 'table': {
        const align = (index: number) => {
          const value = block.align[index]
          return value ? ` style="text-align:${value}"` : ''
        }
        const head = block.header.map((cell, i) => `<th${align(i)}>${this.inlines(cell)}</th>`).join('')
        const rows = block.rows.map(row => `<tr>${row.map((cell, i) => `<td${align(i)}>${this.inlines(cell)}</td>`).join('')}</tr>`).join('')
        return `<table><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table>`
      }
      case 'image':
      case 'chart':
        return this.figure(block)
      case 'rule':
        return '<hr>'
    }
  }

  private figure(block: Extract<Block, { kind: 'image' | 'chart' }>): string {
    // Figures are visited in the same order they were numbered.
    const entry: FigureEntry | undefined = this.doc.figures[this.figureCursor]
    this.figureCursor += 1
    const alt = block.kind === 'image' ? block.alt : block.caption ?? ''
    const asset = this.doc.assets.get(figureKey(block))
    if (!asset) return `<p class="missing">[Figure unavailable: ${escapeHtml(alt || 'untitled')}]</p>`
    const id = entry?.id ? `fig-${escapeHtml(entry.id)}` : `fig-${entry?.number ?? 0}`
    const label = entry ? `<strong>${escapeHtml(entry.label)}</strong>${entry.caption ? `: ${escapeHtml(entry.caption)}` : ''}` : ''
    return `<figure id="${id}"><img src="${dataUrlFor(asset.type, asset.bytes)}" alt="${escapeHtml(alt)}"><figcaption>${label}</figcaption></figure>`
  }
}

/**
 * A single HTML file with everything inlined: styles, and every figure as a
 * data URI. It opens offline and can be attached to an email. A Content-Security-Policy
 * blocks scripts and any network request, so nothing in the file can call out.
 */
export function renderStandaloneHtml(doc: PreparedDocument, preset: ExportPreset): string {
  const writer = new HtmlWriter(doc)
  const body = doc.blocks.map(block => writer.block(block)).join('\n')
  const title = escapeHtml(doc.title)
  const header = escapeHtml(preset.header ?? doc.title)
  const footer = preset.footer ? `${escapeHtml(preset.footer)} · ` : ''
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="${CONTENT_SECURITY_POLICY}">
<meta name="generator" content="Rama Canvas">
<title>${title}</title>
<style>${cssFor(preset)}</style>
</head>
<body>
<main>
<header class="page-header">${header}</header>
${body}
<footer class="page-footer">${footer}${title}</footer>
</main>
</body>
</html>
`
}
