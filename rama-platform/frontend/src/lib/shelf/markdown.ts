// Minimal HTML → Markdown converter for shelf note bodies.
// Covers the subset TipTap produces: headings, paragraphs, lists,
// blockquote, code/pre, tables, links, bold/italic/strike/code, hr, br.

function inlineMd(html: string): string {
  let s = html
  const images: string[] = []
  s = s.replace(/<img\b[^>]*>/gi, tag => {
    const template = document.createElement('template')
    template.innerHTML = tag
    const image = template.content.querySelector('img')
    const src = image?.getAttribute('src') ?? ''
    if (!src) return ''
    const index = images.push(`![${(image?.getAttribute('alt') ?? '').replace(/[\[\]]/g, '\\$&')}](${src})`) - 1
    return `\uE000${index}\uE001`
  })
  // order matters: code first so its contents aren't mark-converted
  s = s.replace(/<code>([\s\S]*?)<\/code>/g, (_, c) => `\`${escapeMd(c)}\``)
  s = s.replace(/<strong>([\s\S]*?)<\/strong>/g, '**$1**')
  s = s.replace(/<b>([\s\S]*?)<\/b>/g, '**$1**')
  s = s.replace(/<em>([\s\S]*?)<\/em>/g, '*$1*')
  s = s.replace(/<i>([\s\S]*?)<\/i>/g, '*$1*')
  s = s.replace(/<s>([\s\S]*?)<\/s>/g, '~~$1~~')
  s = s.replace(/<a [^>]*href="([^"]*)"[^>]*>([\s\S]*?)<\/a>/g,
    (_, href, text) => `[${text}](${href})`)
  s = s.replace(/<br\s*\/?>/g, '  \n')
  // strip any remaining tags
  s = s.replace(/<[^>]+>/g, '')
  return escapeMd(s).replace(/\uE000(\d+)\uE001/g, (_match, index: string) => images[Number(index)] ?? '')
}

function escapeMd(s: string): string {
  return s.replace(/([\\`*_[\]])/g, '\\$1')
}

function blockMd(html: string): string {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const out: string[] = []

  const walk = (node: Node, depth: number) => {
    node.childNodes.forEach(child => {
      if (child.nodeType === Node.TEXT_NODE) {
        const t = (child.textContent ?? '').trim()
        if (t) out.push(t)
        return
      }
      if (!(child instanceof HTMLElement)) return
      const tag = child.tagName.toLowerCase()
      switch (tag) {
        case 'h1': out.push(`# ${inlineMd(child.innerHTML)}`); break
        case 'h2': out.push(`## ${inlineMd(child.innerHTML)}`); break
        case 'h3': out.push(`### ${inlineMd(child.innerHTML)}`); break
        case 'p': out.push(inlineMd(child.innerHTML)); break
        case 'blockquote':
          out.push(child.innerHTML.split(/<\/?p[^>]*>/).filter(Boolean)
            .map(p => `> ${inlineMd(p)}`).join('\n')); break
        case 'pre': {
          const code = child.querySelector('code')
          const lang = code?.className.match(/language-(\w+)/)?.[1] ?? ''
          out.push('```' + lang + '\n' +
            (code?.textContent ?? child.textContent ?? '') + '\n```')
          break
        }
        case 'ul': case 'ol': {
          const items = [...child.children].filter(c => c.tagName === 'LI')
          items.forEach((li, i) => {
            const marker = tag === 'ul' ? '-' : `${i + 1}.`
            out.push(`${'  '.repeat(depth)}${marker} ${inlineMd(li.innerHTML)}`)
          })
          break
        }
        case 'table': {
          const rows = [...child.querySelectorAll('tr')]
          rows.forEach((tr, ri) => {
            const cells = [...tr.children].map(c =>
              inlineMd(c.innerHTML).replace(/\|/g, '\\|'))
            out.push(`| ${cells.join(' | ')} |`)
            if (ri === 0 && tr.querySelector('th')) {
              out.push(`| ${cells.map(() => '---').join(' | ')} |`)
            }
          })
          break
        }
        case 'hr': out.push('---'); break
        case 'div': walk(child, depth); break
        default: out.push(inlineMd(child.innerHTML)); break
      }
    })
  }
  walk(doc.body, 0)
  return out.join('\n\n') + '\n'
}

export function noteToMarkdown(note: { title: string; body?: string; tags?: string[] }): string {
  const lines = [`# ${note.title}`, '']
  if (note.tags?.length) lines.push(`Tags: ${note.tags.join(', ')}`, '')
  lines.push(blockMd(note.body ?? ''))
  return lines.join('\n')
}

// --- Markdown → HTML (import path; Obsurian-compatible subset) -------------

function mdInline(s: string): string {
  let out = s
  out = out.replace(/!\[([^\]]*)\]\((data:image\/(?:png|jpe?g|gif|webp|avif|heic|heif|svg\+xml);base64,[A-Za-z0-9+/=\s]+)\)/gi,
    (_match, alt: string, src: string) => `<img src="${src}" alt="${alt.replace(/"/g, '&quot;')}" />`)
  out = out.replace(/`([^`]+)`/g, '<code>$1</code>')
  out = out.replace(/\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/g, '$1')
  out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g,
    '<a href="$2">$1</a>')
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
  out = out.replace(/\*([^*]+)\*/g, '<em>$1</em>')
  out = out.replace(/~~([^~]+)~~/g, '<s>$1</s>')
  return out
}

export function markdownToHtml(md: string): string {
  const lines = md.replace(/\r\n/g, '\n').split('\n')
  const out: string[] = []
  let i = 0
  const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) { i++; continue }
    const h = line.match(/^(#{1,3})\s+(.*)/)
    if (h) { out.push(`<h${h[1].length}>${mdInline(esc(h[2]))}</h${h[1].length}>`); i++; continue }
    if (/^---+\s*$/.test(line)) { out.push('<hr>'); i++; continue }
    if (/^>\s?/.test(line)) {
      const q: string[] = []
      while (i < lines.length && /^>\s?/.test(lines[i])) {
        q.push(mdInline(esc(lines[i].replace(/^>\s?/, '')))); i++
      }
      out.push(`<blockquote><p>${q.join('<br>')}</p></blockquote>`); continue
    }
    if (/^```/.test(line)) {
      const buf: string[] = []; i++
      while (i < lines.length && !/^```/.test(lines[i])) { buf.push(esc(lines[i])); i++ }
      i++
      out.push(`<pre><code>${buf.join('\n')}</code></pre>`); continue
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = []
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(`<li>${mdInline(esc(lines[i].replace(/^\s*[-*]\s+/, '')))}</li>`); i++
      }
      out.push(`<ul>${items.join('')}</ul>`); continue
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: string[] = []
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(`<li>${mdInline(esc(lines[i].replace(/^\s*\d+[.)]\s+/, '')))}</li>`); i++
      }
      out.push(`<ol>${items.join('')}</ol>`); continue
    }
    // paragraph: gather until blank line or block start
    const buf: string[] = []
    while (i < lines.length && lines[i].trim() &&
           !/^(#{1,3}\s|>|```|\s*[-*]\s|\s*\d+[.)]\s|---)/.test(lines[i])) {
      buf.push(lines[i]); i++
    }
    out.push(`<p>${mdInline(esc(buf.join(' ')))}</p>`)
  }
  return out.join('')
}

export function parseFrontmatter(md: string): { title?: string; tags: string[]; body: string } {
  const m = md.match(/^---\n([\s\S]*?)\n---\n?([\s\S]*)$/)
  if (!m) return { tags: [], body: md }
  const fm = m[1]; let title: string | undefined; const tags: string[] = []
  for (const l of fm.split('\n')) {
    const kv = l.match(/^(\w+)\s*:\s*(.*)$/)
    if (!kv) continue
    if (kv[1] === 'title') title = kv[2].trim()
    if (kv[1] === 'tags') tags.push(...kv[2].split(',').map(t => t.trim().replace(/^['"]|['"]$/g, '')).filter(Boolean))
  }
  return { title, tags, body: m[2] }
}
