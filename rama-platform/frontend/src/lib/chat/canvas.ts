import { z } from 'zod'
import type { Artifact, ChatMessage } from '../../types'

// Artifact specs are model-produced JSON rendered by privileged previews
// (maps, molecules, Vega…). Gate them once at the boundary: plain object,
// bounded serialized size, bounded depth — anything else degrades to {}.
const SPEC_MAX_BYTES = 64 * 1024
const SPEC_MAX_DEPTH = 6

const specSchema = z.record(z.string(), z.unknown()).refine(
  spec => JSON.stringify(spec).length <= SPEC_MAX_BYTES,
  { message: 'spec too large' },
)

function specDepth(value: unknown, depth = 0): number {
  if (depth > SPEC_MAX_DEPTH || value === null || typeof value !== 'object') return depth
  let max = depth
  for (const v of Object.values(value as Record<string, unknown>)) {
    max = Math.max(max, specDepth(v, depth + 1))
  }
  return max
}

export function sanitizeSpec(spec: unknown): Record<string, unknown> | undefined {
  if (spec == null) return undefined
  const parsed = specSchema.safeParse(spec)
  if (!parsed.success || specDepth(parsed.data) > SPEC_MAX_DEPTH) return undefined
  return parsed.data
}

export type CanvasMode = 'preview' | 'edit' | 'versions' | 'compare'
export type CanvasKind =
  | 'document'
  | 'code'
  | 'html'
  | 'diagram'
  | 'chart'
  | 'math'
  | 'data'
  | 'image'
  | 'export'

export type CanvasItem = Artifact & { canvasKind: CanvasKind }

export interface CanvasVersion {
  n: number
  content: string
  savedAt: string
  label: string
}

export interface DiffLine {
  type: 'same' | 'add' | 'remove'
  text: string
  oldLine?: number
  newLine?: number
}

export interface DiffStats {
  added: number
  removed: number
  unchanged: number
}

export interface ParsedFence {
  language: string
  code: string
}

export interface ExportPayload {
  body: string
  mime: string
  extension: string
}

export const DEFAULT_WIDTH = 560
export const MIN_WIDTH = 360
export const MAX_WIDTH = 900

const KIND_MAP: Record<Artifact['kind'], CanvasKind> = {
  brief: 'document',
  table: 'data',
  checklist: 'document',
  timeline: 'document',
  chart: 'chart',
  document: 'document',
  diagram: 'diagram',
  image: 'image',
  dataset: 'data',
  export: 'export',
}

const SPEC_KINDS = new Set<CanvasKind>([
  'code', 'html', 'diagram', 'chart', 'math', 'data', 'document', 'image', 'export',
])

const FENCE = /^\s*```([^\n]*)\n([\s\S]*?)\n```\s*$/
const SAFE_DATA_IMAGE = /^data:image\/(png|jpe?g|gif|webp|avif|heic|heif|svg\+xml);base64,[a-z0-9+/=\s]+$/i

export function canvasKindOf(item: Artifact): CanvasKind {
  const specKind = typeof item.spec?.kind === 'string' ? item.spec.kind : ''
  if (SPEC_KINDS.has(specKind as CanvasKind)) return specKind as CanvasKind

  const language = String(item.spec?.lang ?? '').toLowerCase()
  if (language === 'html' || language === 'htm') return 'html'
  if (['ts', 'tsx', 'js', 'jsx', 'py', 'python', 'json', 'css', 'sql', 'sh']
    .includes(language)) return 'code'

  return KIND_MAP[item.kind] ?? 'document'
}

export function toCanvasItem(item: Artifact): CanvasItem {
  return { ...item, spec: sanitizeSpec(item.spec), canvasKind: canvasKindOf(item) }
}

export function normalizeThreadId(value?: string | null): string {
  let normalized = value?.trim() ?? ''
  for (let depth = 0; depth < 64 && normalized.startsWith('"'); depth += 1) {
    try {
      const decoded: unknown = JSON.parse(normalized)
      if (typeof decoded !== 'string' || decoded === normalized) break
      normalized = decoded.trim()
    } catch {
      break
    }
  }
  return normalized
}

export function selectThreadItems(
  artifacts: Artifact[],
  threadId?: string | null,
): CanvasItem[] {
  const activeThreadId = normalizeThreadId(threadId)
  const visible = threadId !== undefined && threadId !== null
    ? activeThreadId
      ? artifacts.filter(item =>
        !item.archived && normalizeThreadId(item.threadId) === activeThreadId)
      : []
    : artifacts

  return [...visible]
    .sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt))
    .map(toCanvasItem)
}

export function selectActiveThreadItems(
  artifacts: Artifact[],
  threadId?: string | null,
): CanvasItem[] {
  const activeThreadId = normalizeThreadId(threadId)
  if (activeThreadId) return selectThreadItems(artifacts, activeThreadId)
  return selectThreadItems(artifacts, null)
    .filter(item => !item.archived && !normalizeThreadId(item.threadId))
}

export function isArtifactPinnedToWorkspace(
  source: Artifact | null,
  activeItems: Artifact[],
): boolean {
  if (!source) return false
  return activeItems.some(item =>
    item.id === source.id ||
    item.spec?.workspacePinOf === source.id ||
    (item.spec?.branchOf === source.id &&
      item.title === source.title &&
      item.content === source.content),
  )
}

export function versionOf(item: Artifact): CanvasVersion[] {
  const versions = (item.versions ?? []).map((version, index) => ({
    n: index + 1,
    content: version.content,
    savedAt: version.savedAt,
    label: version.label || `Version ${index + 1}`,
  }))

  const latest = versions.at(-1)
  if (!latest || latest.content !== item.content) {
    versions.push({
      n: versions.length + 1,
      content: item.content,
      savedAt: item.updatedAt,
      label: 'Current',
    })
  } else {
    latest.label = 'Current'
  }

  return versions
}

export function head<T>(items: T[]): T | undefined {
  return items[0]
}

export function downloadName(title: string, extension: string): string {
  const safe = title
    .normalize('NFKD')
    .replace(/[^\w\s.-]/g, '')
    .trim()
    .replace(/\s+/g, '-')
    .replace(/-+/g, '-')
    .slice(0, 72)

  return `${safe || 'rama-artifact'}.${extension.replace(/^\./, '')}`
}

export function extensionFor(kind: CanvasKind, language?: string): string {
  if (kind === 'html') return 'html'
  if (kind === 'diagram') return 'mmd'
  if (kind === 'chart') return 'json'
  if (kind === 'math') return 'tex'
  if (kind === 'data') return 'csv'
  if (kind === 'image') return 'txt'

  const lang = (language ?? '').toLowerCase()
  const known: Record<string, string> = {
    ts: 'ts', tsx: 'tsx', js: 'js', jsx: 'jsx', py: 'py', python: 'py',
    json: 'json', css: 'css', sql: 'sql', sh: 'sh', md: 'md', markdown: 'md',
    html: 'html',
  }
  return known[lang] ?? (kind === 'code' ? 'txt' : 'md')
}

const MIME_BY_EXTENSION: Record<string, string> = {
  html: 'text/html',
  md: 'text/markdown',
  json: 'application/json',
  csv: 'text/csv',
  css: 'text/css',
  js: 'text/javascript',
  py: 'text/x-python',
  sql: 'application/sql',
  sh: 'text/x-shellscript',
  tex: 'application/x-tex',
  mmd: 'text/plain',
}

const KIND_LABELS: Record<CanvasKind, string> = {
  document: 'Document',
  code: 'Code',
  html: 'HTML preview',
  diagram: 'Diagram',
  chart: 'Chart',
  math: 'Math',
  data: 'Data',
  image: 'Image',
  export: 'Export',
}

export function canvasKindLabel(kind: CanvasKind): string {
  return KIND_LABELS[kind] ?? 'Artifact'
}

export function inferLanguageFromArtifact(item: Artifact): string | undefined {
  const language = String(item.spec?.lang ?? item.spec?.language ?? '').toLowerCase()
  if (language) return language
  if (item.spec?.filename && typeof item.spec.filename === 'string') {
    const extension = item.spec.filename.split('.').pop()?.toLowerCase()
    if (extension) return extension
  }
  return undefined
}

export function normalizeCanvasContent(content: string): string {
  return content
    .replace(/^```[^\n]*\n?/, '')
    .replace(/```\s*$/, '')
    .trim()
}

export function buildBlocks(content: string): string[] {
  return content
    .replace(/\r\n/g, '\n')
    .split(/\n(?=#{1,6}\s)/g)
    .map(part => part.trim())
    .filter(Boolean)
}

export function collapseBlocks(content: string): string {
  return content.replace(/\n{3,}/g, '\n\n').trim()
}

export function blockHash(content: string): string {
  let hash = 2166136261
  for (let i = 0; i < content.length; i += 1) {
    hash ^= content.charCodeAt(i)
    hash = Math.imul(hash, 16777619)
  }
  return (hash >>> 0).toString(16).padStart(8, '0')
}

/** Splits a single enclosing ``` fence into its language and code. */
export function parseFence(content: string): ParsedFence | null {
  const match = content.match(FENCE)
  if (!match) return null
  return { language: match[1].trim() || 'text', code: match[2] }
}

/** The code inside one enclosing fence, or the content unchanged. */
export function unwrapFence(content: string): string {
  return parseFence(content)?.code ?? content
}

export function parseJson(body: string): { ok: true; value: unknown } | { ok: false; error: string } {
  try {
    return { ok: true, value: JSON.parse(body) }
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : 'Invalid JSON' }
  }
}

/** Only https and blob URLs may be loaded by media viewers. */
export function isSafeMediaUrl(url: string): boolean {
  try {
    const parsed = new URL(url, window.location.href)
    return parsed.protocol === 'https:' || parsed.protocol === 'blob:'
  } catch {
    return false
  }
}

/** Images: https, or a base64 data URI for a mainstream browser image format. */
export function isSafeImageSrc(src: string): boolean {
  if (SAFE_DATA_IMAGE.test(src)) return true
  try {
    return new URL(src).protocol === 'https:'
  } catch {
    return false
  }
}

/** Body, mime type and extension for copy and export. Fences are stripped from code, charts and diagrams. */
export function exportPayload(kind: CanvasKind, content: string, language?: string): ExportPayload {
  let body = kind === 'document' ? content : unwrapFence(content)
  const extension = extensionFor(kind, language)
  if (kind === 'chart') {
    const parsed = parseJson(body)
    if (parsed.ok) body = `${JSON.stringify(parsed.value, null, 2)}\n`
  }
  return { body, extension, mime: MIME_BY_EXTENSION[extension] ?? 'text/plain' }
}

export function parseDelimited(source: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false

  for (let i = 0; i < source.length; i += 1) {
    const char = source[i]
    const next = source[i + 1]

    if (char === '"' && quoted && next === '"') {
      cell += '"'
      i += 1
    } else if (char === '"') {
      quoted = !quoted
    } else if (char === ',' && !quoted) {
      row.push(cell)
      cell = ''
    } else if ((char === '\n' || char === '\r') && !quoted) {
      if (char === '\r' && next === '\n') i += 1
      row.push(cell)
      if (row.some(value => value.length > 0)) rows.push(row)
      row = []
      cell = ''
    } else {
      cell += char
    }
  }

  row.push(cell)
  if (row.some(value => value.length > 0)) rows.push(row)
  return rows
}

export function diffLines(before: string, after: string): DiffLine[] {
  const a = before.replace(/\r\n/g, '\n').split('\n')
  const b = after.replace(/\r\n/g, '\n').split('\n')

  if (a.length * b.length > 250_000) {
    const out: DiffLine[] = []
    const max = Math.max(a.length, b.length)
    for (let i = 0; i < max; i += 1) {
      if (a[i] === b[i]) {
        if (a[i] !== undefined) out.push({ type: 'same', text: a[i], oldLine: i + 1, newLine: i + 1 })
      } else {
        if (a[i] !== undefined) out.push({ type: 'remove', text: a[i], oldLine: i + 1 })
        if (b[i] !== undefined) out.push({ type: 'add', text: b[i], newLine: i + 1 })
      }
    }
    return out
  }

  const n = a.length
  const m = b.length
  const table: number[][] = Array.from({ length: n + 1 }, () => Array<number>(m + 1).fill(0))

  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      table[i][j] = a[i] === b[j]
        ? table[i + 1][j + 1] + 1
        : Math.max(table[i + 1][j], table[i][j + 1])
    }
  }

  const result: DiffLine[] = []
  let i = 0
  let j = 0

  while (i < n && j < m) {
    if (a[i] === b[j]) {
      result.push({ type: 'same', text: a[i], oldLine: i + 1, newLine: j + 1 })
      i += 1
      j += 1
    } else if (table[i + 1][j] >= table[i][j + 1]) {
      result.push({ type: 'remove', text: a[i], oldLine: i + 1 })
      i += 1
    } else {
      result.push({ type: 'add', text: b[j], newLine: j + 1 })
      j += 1
    }
  }

  while (i < n) {
    result.push({ type: 'remove', text: a[i], oldLine: i + 1 })
    i += 1
  }
  while (j < m) {
    result.push({ type: 'add', text: b[j], newLine: j + 1 })
    j += 1
  }

  return result
}

export function diffStats(lines: DiffLine[]): DiffStats {
  return lines.reduce<DiffStats>((stats, line) => {
    stats[line.type === 'add' ? 'added' : line.type === 'remove' ? 'removed' : 'unchanged'] += 1
    return stats
  }, { added: 0, removed: 0, unchanged: 0 })
}

export function syncState(item: Artifact, draft: string): 'saved' | 'dirty' {
  return item.content === draft ? 'saved' : 'dirty'
}

/** Telemetry hook: renderer failures are reported as a window event and a console warning. */
export function reportRendererFailure(
  label: string,
  error: unknown,
  meta?: { view?: string; kind?: string },
): void {
  const message = error instanceof Error ? error.message : String(error)
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('rama:canvas-renderer-error', {
      detail: { label, message, view: meta?.view ?? 'canvas', kind: meta?.kind },
    }))
  }
  console.warn(`[canvas] ${label} failed: ${message}`)
}

export function messagesForArtifact(
  messages: ChatMessage[],
  item: Artifact,
): ChatMessage[] {
  return messages.filter(message =>
    message.id === item.messageId ||
    message.serverId === item.messageId ||
    (item.threadId && message.threadId === item.threadId),
  )
}

/** A contiguous group of changes in a diff, bounded by >=3 unchanged lines. */
export interface DiffHunk {
  /** Index range [start, end) into the DiffLine array. */
  start: number
  end: number
  added: number
  removed: number
}

const HUNK_CONTEXT = 3

/** Group diff lines into hunks: change runs separated by <HUNK_CONTEXT sames merge. */
export function diffHunks(lines: DiffLine[]): DiffHunk[] {
  const hunks: DiffHunk[] = []
  let start = -1
  let lastChange = -1
  let added = 0
  let removed = 0
  const flush = (end: number) => {
    if (start >= 0) hunks.push({ start, end, added, removed })
    start = -1; added = 0; removed = 0
  }
  for (let i = 0; i < lines.length; i += 1) {
    const t = lines[i].type
    if (t === 'same') {
      if (start >= 0 && i - lastChange >= HUNK_CONTEXT) flush(i)
      continue
    }
    if (start < 0) start = i
    lastChange = i
    if (t === 'add') added += 1
    else removed += 1
  }
  flush(lines.length)
  return hunks
}

/**
 * Rebuild content from a diff, reverting chosen hunks to the old side.
 * `reject` holds hunk indices to keep as the ORIGINAL text; everything else
 * takes the new side. Line numbers in DiffLine are 1-based.
 */
export function applyHunkSelection(
  lines: DiffLine[],
  reject: ReadonlySet<number>,
): string {
  const out: string[] = []
  const hunks = diffHunks(lines)
  // hunk index per diff-line position
  const hunkAt = new Array<number>(lines.length).fill(-1)
  hunks.forEach((h, idx) => { for (let i = h.start; i < h.end; i += 1) hunkAt[i] = idx })
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i]
    const rej = hunkAt[i] >= 0 && reject.has(hunkAt[i])
    if (line.type === 'same') { out.push(line.text); continue }
    if (rej) {
      // keep old side: removes survive, adds dropped
      if (line.type === 'remove') out.push(line.text)
    } else {
      // keep new side: adds survive, removes dropped
      if (line.type === 'add') out.push(line.text)
    }
  }
  return out.join('\n')
}
