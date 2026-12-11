export type PasteContentType = 'text' | 'code'
export type PasteSort = 'recent' | 'title' | 'size'
export type PasteFilter = 'all' | PasteContentType

export interface Paste {
  id: string
  title: string
  titleIsCustom: boolean
  content: string
  plainText: string
  contentType: PasteContentType
  language?: string
  pinned: boolean
  size: number
  createdAt: number
  updatedAt: number
  deletedAt?: number
}

export type PasteDraft = Pick<Paste, 'title' | 'content' | 'contentType' | 'language'>

export interface PasteStore {
  list: () => Paste[]
  trash: () => Paste[]
  get: (id: string) => Paste | undefined
  save: (paste: Paste) => void
  remove: (id: string) => void
  restore: (id: string) => void
  purge: (id: string) => void
  clear: () => void
  emptyTrash: () => void
  subscribe: (listener: () => void) => () => void
  error: () => string | null
  syncStatus: () => 'local' | 'idle' | 'syncing' | 'synced' | 'error'
  sync: () => Promise<void>
  dispose: () => void
}

export interface PasteCloudRecord {
  id: string
  updatedAt: number
  paste?: Paste
  deleted?: true
}

export interface PasteCloudAdapter {
  list: () => Promise<PasteCloudRecord[]>
  save: (paste: Paste) => Promise<void>
  purge: (id: string, deletedAt: number) => Promise<void>
}

export interface PasteStorage {
  getItem: (key: string) => string | null
  setItem: (key: string, value: string) => void
}

const SCHEMA_VERSION = 2
const TRASH_RETENTION_MS = 30 * 24 * 60 * 60 * 1000
const registry = new Map<string, PasteStore>()
const memoryStorage = new Map<string, string>()

export function pasteStorageKey(workspaceId: string): string {
  return `hotmt:${workspaceId}:pastes`
}

export function stripPasteHtml(html: string): string {
  return html
    .replace(/<(br|\/p|\/div|\/li|\/h[1-6]|\/pre)\b[^>]*>/gi, '\n')
    .replace(/<[^>]*>/g, '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&amp;/gi, '&')
    .replace(/\r/g, '')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

export function derivePasteTitle(plainText: string): string {
  const firstLine = plainText.split('\n').find(line => line.trim().length > 0)?.trim()
  if (!firstLine) return 'Untitled'
  return firstLine.length > 60 ? `${firstLine.slice(0, 59)}…` : firstLine
}

export function createPaste(draft: PasteDraft, now = Date.now()): Paste {
  const plainText = stripPasteHtml(draft.content)
  const customTitle = draft.title.trim()
  return {
    id: createPasteId(),
    title: customTitle || derivePasteTitle(plainText),
    titleIsCustom: customTitle.length > 0,
    content: draft.content,
    plainText,
    contentType: draft.contentType,
    language: draft.language,
    pinned: false,
    size: draft.content.length,
    createdAt: now,
    updatedAt: now,
  }
}

export function updatePaste(paste: Paste, patch: Partial<PasteDraft>, now = Date.now()): Paste {
  const next = { ...paste, ...patch, updatedAt: now }
  if (patch.title !== undefined) {
    const title = patch.title.trim()
    next.titleIsCustom = title.length > 0
    next.title = title || derivePasteTitle(paste.plainText)
  }
  if (patch.content !== undefined) {
    next.plainText = stripPasteHtml(patch.content)
    next.size = patch.content.length
    if (!next.titleIsCustom) next.title = derivePasteTitle(next.plainText)
  }
  return next
}

export function filterPastes(pastes: readonly Paste[], filter: PasteFilter): Paste[] {
  return filter === 'all' ? [...pastes] : pastes.filter(paste => paste.contentType === filter)
}

export function searchPastes(pastes: readonly Paste[], query: string): Paste[] {
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
  if (!terms.length) return [...pastes]
  return pastes.filter(paste => {
    const searchable = `${paste.title}\n${paste.plainText}`.toLocaleLowerCase()
    return terms.every(term => searchable.includes(term))
  })
}

export function sortPastes(pastes: readonly Paste[], sort: PasteSort): Paste[] {
  const compare: Record<PasteSort, (a: Paste, b: Paste) => number> = {
    recent: (a, b) => b.updatedAt - a.updatedAt,
    title: (a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: 'base' }),
    size: (a, b) => b.size - a.size,
  }
  return [...pastes].sort((a, b) => Number(b.pinned) - Number(a.pinned) || compare[sort](a, b))
}

export function highlightMatches(text: string, query: string): { text: string; match: boolean }[] {
  const terms = [...new Set(query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean))]
  if (!terms.length) return [{ text, match: false }]
  const ranges = terms.flatMap(term => {
    const found: { start: number; end: number }[] = []
    let from = 0
    while (from <= text.length - term.length) {
      const start = text.toLocaleLowerCase().indexOf(term, from)
      if (start < 0) break
      found.push({ start, end: start + term.length })
      from = start + 1
    }
    return found
  }).sort((a, b) => a.start - b.start || a.end - b.end)
  const merged: { start: number; end: number }[] = []
  for (const range of ranges) {
    const last = merged[merged.length - 1]
    if (last && range.start <= last.end) last.end = Math.max(last.end, range.end)
    else merged.push(range)
  }
  const parts: { text: string; match: boolean }[] = []
  let cursor = 0
  for (const range of merged) {
    if (range.start > cursor) parts.push({ text: text.slice(cursor, range.start), match: false })
    parts.push({ text: text.slice(range.start, range.end), match: true })
    cursor = range.end
  }
  if (cursor < text.length) parts.push({ text: text.slice(cursor), match: false })
  return parts.length ? parts : [{ text, match: false }]
}

export function pasteToMarkdown(paste: Paste): string {
  const codeBlocks: string[] = []
  let markdown = paste.content.replace(
    /<pre[^>]*>\s*<code(?:\s+class="language-([\w+-]+)")?[^>]*>([\s\S]*?)<\/code>\s*<\/pre>/gi,
    (_match, language: string | undefined, code: string) => {
      codeBlocks.push(`\n\`\`\`${language ?? paste.language ?? ''}\n${decodeEntities(code).replace(/\n$/, '')}\n\`\`\`\n`)
      return `@@@HOTMT_CODE_${codeBlocks.length - 1}@@@`
    },
  )
  markdown = markdown
    .replace(/<h1[^>]*>([\s\S]*?)<\/h1>/gi, '\n# $1\n')
    .replace(/<h2[^>]*>([\s\S]*?)<\/h2>/gi, '\n## $1\n')
    .replace(/<h3[^>]*>([\s\S]*?)<\/h3>/gi, '\n### $1\n')
    .replace(/<(strong|b)[^>]*>([\s\S]*?)<\/\1>/gi, '**$2**')
    .replace(/<(em|i)[^>]*>([\s\S]*?)<\/\1>/gi, '*$2*')
    .replace(/<code[^>]*>([\s\S]*?)<\/code>/gi, '`$1`')
    .replace(/<li[^>]*>([\s\S]*?)<\/li>/gi, '- $1\n')
    .replace(/<\/?(ul|ol)[^>]*>/gi, '\n')
    .replace(/<br\s*\/?\s*>/gi, '\n')
    .replace(/<\/p>\s*/gi, '\n\n')
    .replace(/<[^>]+>/g, '')
  markdown = decodeEntities(markdown).replace(/\n{3,}/g, '\n\n')
  markdown = markdown.replace(/@@@HOTMT_CODE_(\d+)@@@/g, (_match, index: string) => codeBlocks[Number(index)] ?? '')
  return `# ${paste.title}\n\n${markdown.trim()}\n`
}

export function pasteExportJson(pastes: readonly Paste[]): string {
  return JSON.stringify({ format: 'hotmt-export', version: 1, exportedAt: new Date().toISOString(), pastes }, null, 2)
}

export function safeFilename(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'paste'
}

export function textToPasteHtml(text: string): string {
  return text.split(/\r?\n/).map(line => `<p>${escapeHtml(line) || '<br>'}</p>`).join('')
}

export function escapeHtml(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;')
}

export function createPasteStore(
  workspaceId: string,
  storageOverride?: PasteStorage,
  cloud?: PasteCloudAdapter,
): PasteStore {
  const key = pasteStorageKey(workspaceId)
  let storage = storageOverride
  let persistent = Boolean(storageOverride)
  let error: string | null = null
  if (!storage) {
    try {
      storage = window.localStorage
      persistent = true
    } catch {
      storage = {
        getItem: storageKey => memoryStorage.get(storageKey) ?? null,
        setItem: (storageKey, value) => { memoryStorage.set(storageKey, value) },
      }
      error = 'Browser storage is unavailable; new changes will not survive a page reload.'
    }
  }

  const listeners = new Set<() => void>()
  const notify = () => { for (const listener of [...listeners]) listener() }
  const initialRead = readStorage(storage, key)
  const raw = initialRead.value
  const parsed = deserializePastes(raw)
  let all = parsed.pastes.filter(paste => paste.deletedAt === undefined || Date.now() - paste.deletedAt < TRASH_RETENTION_MS)
  if (initialRead.error) {
    error = 'PasteToMe could not read browser storage. Existing data was left untouched.'
    persistent = false
  }
  if (parsed.error) {
    error = parsed.error
    persistent = false
  }
  let lastRaw = raw
  let views = deriveViews(all)
  let cloudError: string | null = null
  let cloudStatus: 'local' | 'idle' | 'syncing' | 'synced' | 'error' = cloud ? 'idle' : 'local'
  let syncPromise: Promise<void> | null = null
  let syncTimer: ReturnType<typeof setTimeout> | null = null
  const outboxKey = `${key}:rama-outbox`
  const pendingUpserts = new Map<string, Paste>()
  const pendingDeletes = new Map<string, number>()
  const cloudDeletedIds = new Set<string>()

  if (cloud) {
    try {
      const saved = storage.getItem(outboxKey)
      const outbox = saved ? JSON.parse(saved) as { upserts?: unknown[]; deletes?: unknown[] } : {}
      for (const item of outbox.upserts ?? []) {
        if (isPaste(item)) pendingUpserts.set(item.id, item)
      }
      for (const item of outbox.deletes ?? []) {
        if (isRecord(item) && typeof item.id === 'string'
          && typeof item.deletedAt === 'number' && Number.isFinite(item.deletedAt)) {
          pendingDeletes.set(item.id, item.deletedAt)
        }
      }
    } catch {
      cloudError = 'PasteToMe could not read its pending Rama sync queue.'
      cloudStatus = 'error'
    }
  }

  const persistOutbox = () => {
    if (!cloud) return
    try {
      storage.setItem(outboxKey, JSON.stringify({
        upserts: [...pendingUpserts.values()],
        deletes: [...pendingDeletes].map(([id, deletedAt]) => ({ id, deletedAt })),
      }))
    } catch {
      cloudError = 'PasteToMe could not save its pending Rama sync queue.'
      cloudStatus = 'error'
    }
  }

  const writeLocal = () => {
    if (!persistent) return
    try {
      lastRaw = serializePastes(all)
      storage.setItem(key, lastRaw)
      error = null
    } catch {
      persistent = false
      error = 'PasteToMe could not save to browser storage. Rama cloud sync will retry.'
    }
  }

  const commit = (next: Paste[]) => {
    all = next
    views = deriveViews(all)
    writeLocal()
    notify()
  }

  const scheduleSync = (delay = 500) => {
    if (!cloud) return
    if (syncTimer) clearTimeout(syncTimer)
    syncTimer = setTimeout(() => {
      syncTimer = null
      void sync()
    }, delay)
  }

  const sync = (): Promise<void> => {
    if (!cloud) return Promise.resolve()
    if (syncPromise) return syncPromise
    if (syncTimer) clearTimeout(syncTimer)
    syncTimer = null
    cloudStatus = 'syncing'
    cloudError = null
    notify()
    syncPromise = (async () => {
      const remote = await cloud.list()
      const remoteById = new Map(remote.map(record => [record.id, record]))
      const deleted = new Set(remote.filter(record => record.deleted).map(record => record.id))
      const merged = new Map(all.map(paste => [paste.id, paste]))

      for (const id of deleted) {
        cloudDeletedIds.add(id)
        merged.delete(id)
        pendingUpserts.delete(id)
        pendingDeletes.delete(id)
      }
      for (const record of remote) {
        if (record.deleted || pendingDeletes.has(record.id) || pendingUpserts.has(record.id) || !record.paste) continue
        const local = merged.get(record.id)
        if (!local || record.updatedAt >= local.updatedAt) merged.set(record.id, record.paste)
        else pendingUpserts.set(local.id, local)
      }
      for (const local of merged.values()) {
        if (!remoteById.has(local.id) && !pendingDeletes.has(local.id)) pendingUpserts.set(local.id, local)
      }

      all = [...merged.values()]
      views = deriveViews(all)
      writeLocal()
      persistOutbox()
      notify()

      for (const [id, deletedAt] of [...pendingDeletes]) {
        await cloud.purge(id, deletedAt)
        pendingDeletes.delete(id)
        persistOutbox()
      }
      for (const [id, paste] of [...pendingUpserts]) {
        await cloud.save(paste)
        if (pendingUpserts.get(id) === paste) pendingUpserts.delete(id)
        persistOutbox()
      }
      cloudStatus = pendingUpserts.size || pendingDeletes.size ? 'syncing' : 'synced'
    })().catch(cause => {
      cloudStatus = 'error'
      cloudError = `PasteToMe could not sync with Rama: ${cause instanceof Error ? cause.message : 'network error'}. Local changes are retained and will retry.`
    }).finally(() => {
      syncPromise = null
      notify()
      if (pendingUpserts.size || pendingDeletes.size) scheduleSync()
    })
    return syncPromise
  }

  const queueUpsert = (paste: Paste) => {
    if (!cloud || pendingDeletes.has(paste.id) || cloudDeletedIds.has(paste.id)) return
    pendingUpserts.set(paste.id, paste)
    persistOutbox()
    scheduleSync()
  }

  const queueDelete = (id: string, deletedAt: number) => {
    if (!cloud) return
    cloudDeletedIds.add(id)
    pendingUpserts.delete(id)
    pendingDeletes.set(id, deletedAt)
    persistOutbox()
    scheduleSync(0)
  }

  const onStorage = (event: StorageEvent) => {
    if (event.storageArea && event.storageArea !== storage) return
    if (event.key !== key && event.key !== null) return
    const incomingRead = readStorage(storage, key)
    if (incomingRead.error) {
      error = 'PasteToMe could not read a storage update from another tab.'
      persistent = false
      notify()
      return
    }
    const incoming = incomingRead.value
    if (incoming === lastRaw) return
    const decoded = deserializePastes(incoming)
    if (decoded.error) {
      error = decoded.error
      persistent = false
      notify()
      return
    }
    lastRaw = incoming
    all = decoded.pastes.filter(paste => paste.deletedAt === undefined || Date.now() - paste.deletedAt < TRASH_RETENTION_MS)
    views = deriveViews(all)
    error = null
    notify()
  }
  const listeningStorage = typeof window !== 'undefined' && persistent && !storageOverride
  if (listeningStorage) window.addEventListener('storage', onStorage)

  const store: PasteStore = {
    list: () => views.active,
    trash: () => views.trashed,
    get: id => all.find(paste => paste.id === id),
    save: paste => {
      if (cloudDeletedIds.has(paste.id) || pendingDeletes.has(paste.id)) return
      commit(all.some(item => item.id === paste.id)
        ? all.map(item => item.id === paste.id ? paste : item)
        : [paste, ...all])
      queueUpsert(paste)
    },
    remove: id => {
      const paste = all.find(item => item.id === id)
      if (paste && paste.deletedAt === undefined) {
        const deleted = { ...paste, deletedAt: Date.now() }
        commit(all.map(item => item.id === id ? deleted : item))
        queueUpsert(deleted)
      }
    },
    restore: id => {
      const paste = all.find(item => item.id === id)
      if (!paste || paste.deletedAt === undefined) return
      const restored = { ...paste }
      delete restored.deletedAt
      commit(all.map(item => item.id === id ? restored : item))
      queueUpsert(restored)
    },
    purge: id => {
      if (!all.some(item => item.id === id)) return
      commit(all.filter(item => item.id !== id))
      queueDelete(id, Date.now())
    },
    clear: () => {
      const deletedAt = Date.now()
      if (views.active.length) {
        const changed = all.map(paste => paste.deletedAt === undefined ? { ...paste, deletedAt } : paste)
        commit(changed)
        changed.filter(paste => paste.deletedAt === deletedAt).forEach(queueUpsert)
      }
    },
    emptyTrash: () => {
      if (!views.trashed.length) return
      const removed = views.trashed.map(paste => paste.id)
      commit(views.active)
      removed.forEach(id => queueDelete(id, Date.now()))
    },
    subscribe: listener => { listeners.add(listener); return () => { listeners.delete(listener) } },
    error: () => cloudError ?? error,
    syncStatus: () => cloudStatus,
    sync,
    dispose: () => {
      if (syncTimer) clearTimeout(syncTimer)
      if (listeningStorage) window.removeEventListener('storage', onStorage)
      listeners.clear()
    },
  }
  if (all.length !== parsed.pastes.length && persistent) {
    try {
      lastRaw = serializePastes(all)
      storage.setItem(key, lastRaw)
    } catch {
      persistent = false
      error = 'PasteToMe could not save its cleaned-up bin to browser storage.'
    }
  }
  return store
}

export function getPasteStore(workspaceId: string, cloud?: PasteCloudAdapter): PasteStore {
  let store = registry.get(workspaceId)
  if (!store) {
    store = createPasteStore(workspaceId, undefined, cloud)
    registry.set(workspaceId, store)
  }
  return store
}

function createPasteId(): string {
  return typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
}

function readStorage(storage: PasteStorage, key: string): { value: string | null; error: boolean } {
  try { return { value: storage.getItem(key), error: false } } catch { return { value: null, error: true } }
}

function deriveViews(pastes: readonly Paste[]): { active: Paste[]; trashed: Paste[] } {
  const active = pastes.filter(paste => paste.deletedAt === undefined)
  const trashed = pastes.filter(paste => paste.deletedAt !== undefined)
    .sort((a, b) => (b.deletedAt ?? 0) - (a.deletedAt ?? 0))
  return { active, trashed }
}

function serializePastes(pastes: readonly Paste[]): string {
  return JSON.stringify({ schemaVersion: SCHEMA_VERSION, pastes })
}

function deserializePastes(raw: string | null): { pastes: Paste[]; error: string | null } {
  if (!raw) return { pastes: [], error: null }
  let parsed: unknown
  try { parsed = JSON.parse(raw) as unknown } catch {
    return { pastes: [], error: 'PasteToMe found unreadable stored data and left it untouched. New changes will not be persisted.' }
  }
  if (!isRecord(parsed) || typeof parsed.schemaVersion !== 'number' || !Array.isArray(parsed.pastes)) {
    return { pastes: [], error: 'PasteToMe found unsupported stored data and left it untouched.' }
  }
  if (parsed.schemaVersion > SCHEMA_VERSION) {
    return { pastes: [], error: `PasteToMe data version ${parsed.schemaVersion} is newer than this app supports; it was left untouched.` }
  }
  const pastes = parsed.pastes.filter(isPaste).map(paste => ({
    ...paste,
    titleIsCustom: typeof paste.titleIsCustom === 'boolean' ? paste.titleIsCustom : paste.title !== derivePasteTitle(paste.plainText),
  }))
  return { pastes, error: null }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isPaste(value: unknown): value is Paste {
  if (!isRecord(value)) return false
  return typeof value.id === 'string'
    && typeof value.title === 'string'
    && typeof value.content === 'string'
    && typeof value.plainText === 'string'
    && (value.contentType === 'text' || value.contentType === 'code')
    && (value.language === undefined || typeof value.language === 'string')
    && typeof value.pinned === 'boolean'
    && typeof value.size === 'number' && Number.isFinite(value.size)
    && typeof value.createdAt === 'number' && Number.isFinite(value.createdAt)
    && typeof value.updatedAt === 'number' && Number.isFinite(value.updatedAt)
    && (value.deletedAt === undefined || (typeof value.deletedAt === 'number' && Number.isFinite(value.deletedAt)))
}

function decodeEntities(value: string): string {
  const entities: Record<string, string> = {
    '&nbsp;': ' ', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'", '&amp;': '&',
  }
  return value.replace(/&(nbsp|lt|gt|quot|#39|amp);/gi, match => entities[match.toLowerCase()] ?? match)
}
