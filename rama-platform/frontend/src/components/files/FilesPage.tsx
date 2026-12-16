import { useEffect, useMemo, useState } from 'react'
import type { Artifact, MessageAttachment } from '../../types'
import { api } from '../../lib/api/client'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { formatFileSize } from '../composer/utils'
import Icon from '../common/Icon'
import './files-page.css'

type FileScope = 'all' | 'attachments' | 'created'
type FileCategory =
  | 'Documents'
  | 'Presentations'
  | 'Data & spreadsheets'
  | 'Images & diagrams'
  | 'Audio'
  | 'Video'
  | 'Other files'

type FileEntry = {
  id: string
  name: string
  category: FileCategory
  kindLabel: string
  source: 'attachment' | 'artifact'
  updatedAt: number
  attachment?: MessageAttachment
  artifact?: Artifact
}

type LibrarySnapshot = {
  attachments: MessageAttachment[]
  artifacts: Artifact[]
  errors: string[]
}

const CATEGORIES: FileCategory[] = [
  'Documents', 'Presentations', 'Data & spreadsheets', 'Images & diagrams',
  'Audio', 'Video', 'Other files',
]

function extensionOf(name: string): string {
  const index = name.lastIndexOf('.')
  return index < 0 ? '' : name.slice(index + 1).toLowerCase()
}

function attachmentCategory(item: MessageAttachment): FileCategory {
  const type = item.media_type.toLowerCase()
  const ext = extensionOf(item.name)
  if (type.startsWith('image/')) return 'Images & diagrams'
  if (type.startsWith('audio/')) return 'Audio'
  if (type.startsWith('video/')) return 'Video'
  if (ext === 'pptx' || ext === 'odp') return 'Presentations'
  if (/\.(xlsx?|ods|csv|tsv|jsonl?|ndjson)$/i.test(item.name)) return 'Data & spreadsheets'
  if (type === 'application/pdf'
      || /\.(docx?|epub|odt|rtf|txt|md|markdown|html?|zip)$/i.test(item.name)) {
    return 'Documents'
  }
  return 'Other files'
}

function artifactCategory(item: Artifact): FileCategory {
  if (item.kind === 'image' || item.kind === 'diagram') return 'Images & diagrams'
  if (item.kind === 'chart' || item.kind === 'table' || item.kind === 'dataset') {
    return 'Data & spreadsheets'
  }
  return 'Documents'
}

function formatDate(value: string | number | undefined): string {
  if (value === undefined || value === '') return 'Date unavailable'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? 'Date unavailable'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

async function loadAllAttachments(): Promise<MessageAttachment[]> {
  const attachments: MessageAttachment[] = []
  let offset = 0
  while (true) {
    const page = await api.chat.listAttachments({ limit: 500, offset })
    attachments.push(...page.attachments)
    if (!page.attachments.length || attachments.length >= page.count) return attachments
    offset += page.attachments.length
  }
}

async function loadAllArtifacts(): Promise<Artifact[]> {
  const artifacts: Artifact[] = []
  let offset = 0
  while (true) {
    const page = await api.artifacts.list({ limit: 500, offset })
    artifacts.push(...page)
    if (page.length < 500) return artifacts
    offset += page.length
  }
}

function attachmentLoadError(reason: unknown): string {
  const detail = reason instanceof Error ? reason.message : String(reason)
  if (/\b404\b|not found/i.test(detail)) {
    return 'Chat attachments are unavailable from this backend version. Restart Rama with the current backend, then refresh.'
  }
  return `Chat attachments could not be loaded: ${detail}`
}

async function loadLibrary(): Promise<LibrarySnapshot> {
  const [attachmentsResult, artifactsResult] = await Promise.allSettled([
    loadAllAttachments(),
    loadAllArtifacts(),
  ])
  return {
    attachments: attachmentsResult.status === 'fulfilled' ? attachmentsResult.value : [],
    artifacts: artifactsResult.status === 'fulfilled' ? artifactsResult.value : [],
    errors: [
      ...(attachmentsResult.status === 'rejected'
      ? [attachmentLoadError(attachmentsResult.reason)] : []),
      ...(artifactsResult.status === 'rejected'
        ? [`Created files could not be loaded: ${String(artifactsResult.reason)}`] : []),
    ],
  }
}

function toEntries(snapshot: LibrarySnapshot): FileEntry[] {
  const attachments: FileEntry[] = snapshot.attachments.map(item => ({
    id: `attachment:${item.id}`,
    name: item.name,
    category: attachmentCategory(item),
    kindLabel: extensionOf(item.name).toUpperCase() || item.media_type || 'File',
    source: 'attachment',
    updatedAt: item.uploaded_at ?? 0,
    attachment: item,
  }))
  const artifacts: FileEntry[] = snapshot.artifacts.map(item => ({
    id: `artifact:${item.id}`,
    name: item.title,
    category: artifactCategory(item),
    kindLabel: `${item.kind} artifact`,
    source: 'artifact',
    updatedAt: new Date(item.updatedAt).getTime() || 0,
    artifact: item,
  }))
  return [...attachments, ...artifacts].sort((a, b) => b.updatedAt - a.updatedAt)
}

export default function FilesPage() {
  const app = useAppActions()
  const localArtifacts = useAppState(state => state.artifacts)
  const [snapshot, setSnapshot] = useState<LibrarySnapshot | null>(null)
  const [refreshToken, setRefreshToken] = useState(0)
  const [refreshing, setRefreshing] = useState(false)
  const [scope, setScope] = useState<FileScope>('all')
  const [query, setQuery] = useState('')
  const [selectedArtifactId, setSelectedArtifactId] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    void loadLibrary().then(result => {
      if (active) {
        setSnapshot(result)
        setRefreshing(false)
      }
    })
    return () => { active = false }
  }, [refreshToken])

  const entries = useMemo(() => {
    if (!snapshot) return []
    const artifactsById = new Map(snapshot.artifacts.map(item => [item.id, item]))
    for (const item of localArtifacts) {
      const current = artifactsById.get(item.id)
      if (!current || new Date(item.updatedAt).getTime() > new Date(current.updatedAt).getTime()) {
        artifactsById.set(item.id, item)
      }
    }
    return toEntries({ ...snapshot, artifacts: [...artifactsById.values()] })
  }, [snapshot, localArtifacts])
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return entries.filter(entry => {
      if (scope === 'attachments' && entry.source !== 'attachment') return false
      if (scope === 'created' && entry.source !== 'artifact') return false
      return !needle || `${entry.name} ${entry.kindLabel} ${entry.category}`
        .toLowerCase().includes(needle)
    })
  }, [entries, query, scope])
  const selectedArtifact = entries.find(entry =>
    entry.artifact?.id === selectedArtifactId)?.artifact ?? null
  const loading = snapshot === null

  const refresh = () => {
    setRefreshing(true)
    setRefreshToken(value => value + 1)
  }
  const openEntry = (entry: FileEntry) => {
    if (entry.attachment) {
      app.openAttachmentPreview(entry.attachment)
      return
    }
    if (entry.artifact) setSelectedArtifactId(entry.artifact.id)
  }
  const openConversation = (conversationId: string) => {
    void app.openThread(conversationId)
      .then(() => app.setView('chat'))
      .catch(() => app.showToast('That conversation could not be opened.'))
  }

  return (
    <main className="files-page">
      <header className="files-page-head">
        <div>
          <span className="files-eyebrow">Workspace</span>
          <h1>Files &amp; Attachments</h1>
          <p>Chat attachments and created files, grouped by type.</p>
        </div>
        <button className="btn s files-refresh" type="button" onClick={refresh} disabled={refreshing}>
          <Icon name="refresh" size={14} /> {refreshing ? 'Refreshing…' : 'Refresh'}
        </button>
      </header>

      <div className="files-toolbar">
        <div className="files-scopes" role="tablist" aria-label="File source">
          {([
            ['all', 'All files'],
            ['attachments', 'Attachments'],
            ['created', 'Created files'],
          ] as const).map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={scope === value}
              className={scope === value ? 'is-active' : ''}
              onClick={() => setScope(value)}
            >
              {label}
            </button>
          ))}
        </div>
        <label className="files-search">
          <Icon name="search" size={14} />
          <input
            type="search"
            value={query}
            onChange={event => setQuery(event.target.value)}
            placeholder="Search files"
            aria-label="Search files"
          />
        </label>
      </div>

      {snapshot?.errors.map(error => (
        <div className="files-error" key={error} role="alert">{error}</div>
      ))}

      <div className={`files-content${selectedArtifact ? ' has-detail' : ''}`}>
        <div className="files-groups">
          {loading && <div className="files-state" role="status">Loading your files…</div>}
          {!loading && filtered.length === 0 && (
            <div className="files-state">
              <Icon name="folder" size={24} />
              <strong>{query ? 'No matching files' : 'No files here yet'}</strong>
              <span>
                {query
                  ? 'Try another name or file type.'
                  : 'Files attached to chats and saved artifacts will appear here.'}
              </span>
            </div>
          )}
          {CATEGORIES.map(category => {
            const group = filtered.filter(entry => entry.category === category)
            if (!group.length) return null
            return (
              <section className="files-group" key={category} aria-label={category}>
                <header>
                  <h2>{category}</h2>
                  <span>{group.length}</span>
                </header>
                <div className="files-grid">
                  {group.map(entry => {
                    const conversationId = entry.attachment?.conversation_ids?.[0]
                    return (
                      <article className="files-card" key={entry.id}>
                        <button
                          type="button"
                          className="files-card-main"
                          onClick={() => openEntry(entry)}
                          aria-label={`${entry.source === 'attachment' ? 'Preview' : 'View'} ${entry.name}`}
                        >
                          <span className="files-card-icon"><Icon name="folder" size={17} /></span>
                          <span className="files-card-copy">
                            <strong title={entry.name}>{entry.name}</strong>
                            <small>{entry.kindLabel} · {formatDate(entry.updatedAt || undefined)}</small>
                          </span>
                        </button>
                        <footer>
                          <span>
                            {entry.attachment
                              ? entry.attachment.conversation_ids?.length
                                ? `Attached to ${entry.attachment.conversation_ids.length} conversation${entry.attachment.conversation_ids.length === 1 ? '' : 's'}`
                                : 'Uploaded · not sent'
                              : 'Created in Rama'}
                          </span>
                          {entry.attachment && entry.attachment.size > 0
                            && <span>{formatFileSize(entry.attachment.size)}</span>}
                        </footer>
                        {conversationId && (
                          <button
                            className="files-open-chat"
                            type="button"
                            onClick={() => openConversation(conversationId)}
                          >
                            Open conversation
                          </button>
                        )}
                      </article>
                    )
                  })}
                </div>
              </section>
            )
          })}
        </div>

        {selectedArtifact && (
          <aside className="files-artifact-detail" aria-label="Created file details">
            <header>
              <div>
                <span className="files-eyebrow">{selectedArtifact.kind} artifact</span>
                <h2>{selectedArtifact.title}</h2>
              </div>
              <button
                type="button"
                className="icon-btn"
                aria-label="Close file details"
                onClick={() => setSelectedArtifactId(null)}
              >
                <Icon name="close" size={16} />
              </button>
            </header>
            <p>Updated {formatDate(selectedArtifact.updatedAt)}</p>
            {selectedArtifact.kind === 'image' && selectedArtifact.content.startsWith('data:image/')
              ? (
                <div className="files-image-preview">
                  <img src={selectedArtifact.content} alt={selectedArtifact.title} />
                  <a className="btn s" href={selectedArtifact.content} download={selectedArtifact.title}>
                    Download image
                  </a>
                  {selectedArtifact.spec && <small>Provenance: {JSON.stringify(selectedArtifact.spec)}</small>}
                </div>
              ) : (
                <>
                  <pre>{selectedArtifact.content.slice(0, 20_000)}</pre>
                  {selectedArtifact.content.length > 20_000
                    && <small>Preview limited to the first 20,000 characters.</small>}
                </>
              )}
            <button
              type="button"
              className="btn s"
              onClick={() => app.setView('artifacts')}
            >
              Open Artifact Studio
            </button>
          </aside>
        )}
      </div>
    </main>
  )
}
