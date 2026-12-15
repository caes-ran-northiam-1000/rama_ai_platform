import JSZip from 'jszip'

export const IMAGE_MIME_TYPES = [
  'image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/svg+xml',
  'image/avif', 'image/heic', 'image/heif',
] as const

export const MAX_INLINE_IMAGE_BYTES = 10 * 1024 * 1024

const MIME_EXT: Record<string, string> = {
  'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp',
  'image/gif': 'gif', 'image/svg+xml': 'svg', 'image/avif': 'avif',
  'image/heic': 'heic', 'image/heif': 'heif',
}

export function canonicalImageMime(file: File): string {
  const type = file.type.toLowerCase().split(';', 1)[0]
  if (type === 'image/jpg' || type === 'image/pjpeg') return 'image/jpeg'
  if (IMAGE_MIME_TYPES.includes(type as typeof IMAGE_MIME_TYPES[number])) return type
  const extension = file.name.toLowerCase().split('.').pop()
  const extensionMime: Record<string, string> = {
    png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp',
    gif: 'image/gif', svg: 'image/svg+xml', avif: 'image/avif', heic: 'image/heic', heif: 'image/heif',
  }
  return (extension && extensionMime[extension]) || type
}

export function validateInlineImage(file: File): string | null {
  if (!IMAGE_MIME_TYPES.includes(canonicalImageMime(file) as typeof IMAGE_MIME_TYPES[number])) {
    return 'Choose a PNG, JPEG, WebP, GIF, SVG, AVIF, HEIC, or HEIF image.'
  }
  if (file.size === 0) return 'This image file is empty.'
  if (file.size > MAX_INLINE_IMAGE_BYTES) return 'Images must be 10 MB or smaller.'
  return null
}

export function isImageFile(file: File): boolean {
  return file.type.startsWith('image/') || IMAGE_MIME_TYPES.includes(canonicalImageMime(file) as typeof IMAGE_MIME_TYPES[number])
}

function sanitizeSvg(text: string): string {
  const parsed = new DOMParser().parseFromString(text, 'image/svg+xml')
  const root = parsed.documentElement
  if (root.localName !== 'svg' || parsed.querySelector('parsererror')) throw new Error('This SVG image is invalid.')
  root.querySelectorAll('script, style, foreignObject, iframe, object, embed').forEach(node => node.remove())
  ;[root, ...Array.from(root.querySelectorAll('*'))].forEach(node => {
    for (const attribute of Array.from(node.attributes)) {
      const name = attribute.name.toLowerCase()
      const value = attribute.value.trim()
      if (name.startsWith('on') || name === 'style' || ((name === 'href' || name.endsWith(':href')) && value && !value.startsWith('#') && !value.startsWith('data:image/'))) {
        node.removeAttribute(attribute.name)
      }
    }
  })
  return new XMLSerializer().serializeToString(root)
}

export async function imageFileToDataUrl(file: File): Promise<string> {
  const invalid = validateInlineImage(file)
  if (invalid) throw new Error(invalid)
  const mime = canonicalImageMime(file)
  if (mime === 'image/svg+xml') {
    const svg = sanitizeSvg(await file.text())
    return `data:image/svg+xml;base64,${bytesToBase64(new TextEncoder().encode(svg))}`
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const value = String(reader.result)
      const comma = value.indexOf(',')
      if (comma < 0) return reject(new Error('Could not read the image.'))
      const normalized = `data:${mime};base64,${value.slice(comma + 1)}`
      if (!extensionForDataUrl(normalized)) return reject(new Error('The file contents do not match a supported image format.'))
      resolve(normalized)
    }
    reader.onerror = () => reject(new Error('Could not read the image.'))
    reader.readAsDataURL(file)
  })
}

function extensionForDataUrl(dataUrl: string): string | null {
  const match = /^data:(image\/[\w.+-]+);base64,([A-Za-z0-9+/=\s]+)$/i.exec(dataUrl.trim())
  if (!match) return null
  const declaredMime = match[1].toLowerCase()
  const mime = declaredMime === 'image/jpg' || declaredMime === 'image/pjpeg' ? 'image/jpeg' : declaredMime
  let bytes: Uint8Array
  try { bytes = Uint8Array.from(atob(match[2].replace(/\s/g, '')), char => char.charCodeAt(0)) } catch { return null }
  if (mime === 'image/svg+xml') {
    try { sanitizeSvg(new TextDecoder().decode(bytes)); return 'svg' } catch { return null }
  }
  const ascii = (start: number, length: number) => String.fromCharCode(...bytes.subarray(start, start + length))
  if (bytes[0] === 0x89 && ascii(1, 3) === 'PNG' && mime === 'image/png') return 'png'
  if (bytes[0] === 0xff && bytes[1] === 0xd8 && mime === 'image/jpeg') return 'jpg'
  if (ascii(0, 3) === 'GIF' && mime === 'image/gif') return 'gif'
  if (ascii(0, 4) === 'RIFF' && ascii(8, 4) === 'WEBP' && mime === 'image/webp') return 'webp'
  if (ascii(4, 4) === 'ftyp' && mime === 'image/avif' && /avif|avis/.test(ascii(8, Math.min(16, bytes.length - 8)))) return 'avif'
  if (ascii(4, 4) === 'ftyp' && (mime === 'image/heic' || mime === 'image/heif') && /heic|heix|hevc|hevx|mif1|msf1/.test(ascii(8, Math.min(16, bytes.length - 8)))) return MIME_EXT[mime]
  return null
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = ''
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
  }
  return btoa(binary)
}

function safeBaseName(alt: string): string {
  const cleaned = alt.normalize('NFKD').replace(/[^\p{L}\p{N}._-]+/gu, '-').replace(/^-+|-+$/g, '').replace(/^\.+|\.+$/g, '')
  return (cleaned || 'image').slice(0, 80)
}

export interface ImageMarkdownArchive {
  bytes: Uint8Array
  filename: string
  imageCount: number
}

/** Moves inline Markdown image data into collision-free root-level archive files. */
export async function buildImageMarkdownArchive(markdown: string, title: string): Promise<ImageMarkdownArchive | null> {
  const used = new Set<string>()
  let imageCount = 0
  const rewritten = markdown.replace(/!\[([^\]]*)\]\((data:image\/[\w.+-]+;base64,[A-Za-z0-9+/=\s]+)(?:\s+"([^"]*)")?\)/g,
    (whole, rawAlt: string, src: string, caption?: string) => {
      const ext = extensionForDataUrl(src)
      if (!ext) return whole
      const base = safeBaseName(rawAlt)
      let name = `${base}.${ext}`
      let number = 2
      while (used.has(name.toLowerCase())) name = `${base}-${number++}.${ext}`
      used.add(name.toLowerCase())
      imageCount += 1
      return `![${rawAlt}](${name}${caption ? ` "${caption.replace(/"/g, "'")}"` : ''})`
    })
  if (!imageCount) return null

  const zip = new JSZip()
  const zipMarkdown = rewritten
  // Re-scan the source in document order; the same validation and naming sequence
  // keeps the image bytes paired with their rewritten relative Markdown links.
  used.clear()
  const files: Array<{ name: string; src: string }> = []
  markdown.replace(/!\[([^\]]*)\]\((data:image\/[\w.+-]+;base64,[A-Za-z0-9+/=\s]+)(?:\s+"([^"]*)")?\)/g,
    (_whole, rawAlt: string, src: string) => {
      const ext = extensionForDataUrl(src)
      if (!ext) return _whole
      const base = safeBaseName(rawAlt)
      let name = `${base}.${ext}`
      let number = 2
      while (used.has(name.toLowerCase())) name = `${base}-${number++}.${ext}`
      used.add(name.toLowerCase())
      files.push({ name, src })
      return _whole
    })
  const stem = safeBaseName(title.replace(/\.md$/i, ''))
  zip.file(`${stem}.md`, zipMarkdown)
  for (const file of files) {
    let base64 = file.src.slice(file.src.indexOf(',') + 1).replace(/\s/g, '')
    if (file.name.toLowerCase().endsWith('.svg')) {
      try {
        const source = new TextDecoder().decode(Uint8Array.from(atob(base64), char => char.charCodeAt(0)))
        base64 = bytesToBase64(new TextEncoder().encode(sanitizeSvg(source)))
      } catch { continue }
    }
    zip.file(file.name, base64, { base64: true })
  }
  return { bytes: await zip.generateAsync({ type: 'uint8array', compression: 'DEFLATE' }), filename: `${stem}.zip`, imageCount }
}
