/**
 * Artifact store slice — create/update/delete/version actions for Canvas and
 * Deliverables. Extracted from AppStore so artifact logic lives in one place
 * and subscribes only to what it needs (setArtifacts + lookup context).
 */
import type { Dispatch, SetStateAction } from 'react'
import type { Artifact, ChatMessage, ChatThread } from '../../types'
import { api } from '../api/client'
import { artifactEvents } from '../artifacts/artifactEvents'
import { isArtifactPinnedToWorkspace, normalizeThreadId } from '../chat/canvas'

export interface ArtifactActionDeps {
  artifacts: Artifact[]
  threads: ChatThread[]
  activeThreadId: string | null
  setArtifacts: Dispatch<SetStateAction<Artifact[]>>
  showToast: (message: string) => void
}

export function createArtifactActions({
  artifacts, threads, activeThreadId, setArtifacts, showToast,
}: ArtifactActionDeps) {
  const activeScope = normalizeThreadId(activeThreadId)
  const projectIdFor = (threadId: string | null | undefined) =>
    threads.find(thread => normalizeThreadId(thread.id) === normalizeThreadId(threadId))?.projectId

  async function createArtifactFromMessage(m: ChatMessage, kind: Artifact['kind']) {
    // Artifacts are local workspace documents created from a message.
    const now = new Date().toISOString()
    const a: Artifact = {
      id: `art-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      title: m.content.slice(0, 48) || 'Untitled artifact', kind, content: m.content,
      updatedAt: now, threadId: m.threadId, messageId: m.id,
      projectId: projectIdFor(m.threadId),
      versions: [{ content: m.content, savedAt: now }]
    }
    setArtifacts(prev => [a, ...prev])
    artifactEvents.created(a)
    void api.artifacts.upsert(a).catch(() => undefined)
    showToast(`Saved as ${kind} in Deliverables`)
  }

  function createBlankDocument() {
    const now = new Date().toISOString()
    const a: Artifact = {
      id: `art-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      title: 'Untitled document',
      kind: 'document',
      content: '',
      spec: { lang: 'markdown' },
      updatedAt: now,
      threadId: activeThreadId ?? undefined,
      projectId: projectIdFor(activeThreadId),
      versions: [{ content: '', savedAt: now }],
    }
    setArtifacts(prev => [a, ...prev])
    artifactEvents.created(a)
    void api.artifacts.upsert(a).catch(() => undefined)
    showToast('Created a new document in Canvas')
    return a.id
  }

  async function createBlockArtifact({ kind, title, spec, sourceMessageId }: {
    kind: Artifact['kind']; title: string; spec: Record<string, unknown>; sourceMessageId?: string
  }) {
    // Typed artifact pinned from a rich fence block. `content` stores the
    // fenced source so existing previews/export re-render it as markdown;
    // `spec` carries { blockId, lang, code } for typed rendering later.
    const now = new Date().toISOString()
    const lang = typeof spec.lang === 'string' ? spec.lang : ''
    const code = typeof spec.code === 'string' ? spec.code : ''
    const content = code ? `\`\`\`${lang}\n${code}\n\`\`\`` : JSON.stringify(spec, null, 2)
    const a: Artifact = {
      id: `art-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      title: title.trim() || 'Untitled block', kind, content, spec,
      updatedAt: now, threadId: activeThreadId ?? undefined, messageId: sourceMessageId,
      projectId: projectIdFor(activeThreadId),
      versions: [{ content, savedAt: now }]
    }
    setArtifacts(prev => [a, ...prev])
    artifactEvents.created(a)
    void api.artifacts.upsert(a).catch(() => undefined)
    showToast(`Saved ${kind} artifact in Deliverables`)
  }

  /** Stores an export record (see lib/artifacts/exportArtifact.ts) in the library. */
  function createExportArtifact(artifact: Artifact) {
    setArtifacts(prev => [artifact, ...prev])
    artifactEvents.created(artifact)
    void api.artifacts.upsert(artifact).catch(() => undefined)
    showToast(`Saved ${artifact.title} to Deliverables`)
  }

  function saveArtifactVersion(artifactId: string, content: string, label?: string) {
    const savedAt = new Date().toISOString()
    const entry = label ? { content, savedAt, label } : { content, savedAt }
    const current = artifacts.find(a => a.id === artifactId)
    if (current) {
      artifactEvents.versioned({
        ...current, content, updatedAt: savedAt,
        versions: [...(current.versions ?? []), entry],
      })
    }
    setArtifacts(prev => prev.map(a => a.id === artifactId
      ? { ...a, content, updatedAt: savedAt, versions: [...(a.versions ?? []), entry] }
      : a))
    void api.artifacts.saveVersion(artifactId, content, label).then(() => {
      showToast(label ? `Saved "${label}"` : 'Version saved')
    }).catch(() => {
      showToast('Version is saved in this session, but server sync failed.')
    })
  }

  function renameArtifact(artifactId: string, title: string) {
    const normalizedTitle = title.trim()
    const current = artifacts.find(a => a.id === artifactId)
    if (!current || !normalizedTitle || normalizedTitle === current.title) return
    const renamed = { ...current, title: normalizedTitle, updatedAt: new Date().toISOString() }
    setArtifacts(prev => prev.map(a => a.id === artifactId ? renamed : a))
    artifactEvents.updated(renamed)
    void api.artifacts.upsert(renamed).catch(() => undefined)
    showToast('Artifact renamed')
  }

  /** "Try an alternative": clones an artifact as a new branch sharing lineage. */
  function branchArtifact(artifactId: string) {
    const source = artifacts.find(a => a.id === artifactId)
    if (!source) return
    const now = new Date().toISOString()
    const branch: Artifact = {
      ...source,
      id: `art-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      title: `${source.title || 'Untitled artifact'} (branch)`,
      updatedAt: now,
      spec: { ...(source.spec ?? {}), branchOf: source.id },
      versions: [{ content: source.content, savedAt: now }],
    }
    setArtifacts(prev => [branch, ...prev])
    artifactEvents.created(branch)
    void api.artifacts.upsert(branch).catch(() => undefined)
    showToast(`Branched "${source.title || 'artifact'}" — edits stay independent`)
  }

  function addArtifactToActiveCanvas(artifactId: string): string | null {
    const source = artifacts.find(a => a.id === artifactId)
    if (!source) return null
    const alreadyPinned = artifacts.find(artifact =>
      !artifact.archived &&
      normalizeThreadId(artifact.threadId) === activeScope &&
      isArtifactPinnedToWorkspace(source, [artifact]),
    )
    if (alreadyPinned) return alreadyPinned.id

    const now = new Date().toISOString()
    const added: Artifact = {
      ...source,
      id: `art-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      archived: false,
      threadId: activeScope || undefined,
      messageId: undefined,
      projectId: projectIdFor(activeScope),
      updatedAt: now,
      spec: { ...(source.spec ?? {}), branchOf: source.id, workspacePinOf: source.id },
      versions: [{ content: source.content, savedAt: now }],
    }
    setArtifacts(prev => [added, ...prev])
    artifactEvents.created(added)
    void api.artifacts.upsert(added).catch(() => {
      showToast('Pinned to workspace locally, but server sync failed')
    })
    showToast(`Pinned "${source.title || 'Untitled artifact'}" to workspace`)
    return added.id
  }

  function archiveLegacyShelfNoteCopies(noteId: string): boolean {
    const pinned = artifacts.filter(artifact =>
      !artifact.archived &&
      artifact.spec?.sourceShelfNoteId === noteId &&
      normalizeThreadId(artifact.threadId) === activeScope,
    )
    if (!pinned.length) return false

    const updatedAt = new Date().toISOString()
    const unpinned = pinned.map(artifact => ({ ...artifact, archived: true, updatedAt }))
    const updatesById = new Map(unpinned.map(artifact => [artifact.id, artifact]))
    setArtifacts(prev => prev.map(artifact => updatesById.get(artifact.id) ?? artifact))
    for (const artifact of unpinned) {
      artifactEvents.updated(artifact)
      void api.artifacts.upsert(artifact).catch(() => {
        showToast('Unpinned locally, but server sync failed')
      })
    }
    showToast(`Removed legacy Shelf note copy "${unpinned[0].title || 'Untitled note'}"`)
    return true
  }

  function unpinArtifactFromActiveCanvas(artifactId: string): boolean {
    const source = artifacts.find(artifact => artifact.id === artifactId)
    if (!source) return false
    const pinned = artifacts.filter(artifact =>
      !artifact.archived &&
      normalizeThreadId(artifact.threadId) === activeScope &&
      isArtifactPinnedToWorkspace(source, [artifact]),
    )
    if (!pinned.length) return false

    const updatedAt = new Date().toISOString()
    const unpinned = pinned.map(artifact => ({ ...artifact, archived: true, updatedAt }))
    const updatesById = new Map(unpinned.map(artifact => [artifact.id, artifact]))
    setArtifacts(prev => prev.map(artifact => updatesById.get(artifact.id) ?? artifact))
    for (const artifact of unpinned) {
      artifactEvents.updated(artifact)
      void api.artifacts.upsert(artifact).catch(() => {
        showToast('Unpinned locally, but server sync failed')
      })
    }
    showToast(`Unpinned "${source.title || 'Untitled artifact'}" from workspace`)
    return true
  }

  function deleteArtifact(artifactId: string) {
    setArtifacts(prev => prev.filter(a => a.id !== artifactId))
    artifactEvents.deleted(artifactId)
    void api.artifacts.remove(artifactId).catch(() => undefined)
    showToast('Artifact deleted')
  }

  /** Live placeholder: persistent identity while a generation job streams. */
  function createPlaceholderArtifact({ title, kind = 'document', spec }: {
    title: string; kind?: Artifact['kind']; spec?: Record<string, unknown>
  }) {
    const now = new Date().toISOString()
    const a: Artifact = {
      id: `art-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      title: title.trim() || 'Generating…', kind, content: '', spec,
      status: 'generating', updatedAt: now,
      threadId: activeThreadId ?? undefined, projectId: projectIdFor(activeThreadId),
      versions: []
    }
    setArtifacts(prev => [a, ...prev])
    artifactEvents.created(a)
    void api.artifacts.upsert(a).catch(() => undefined)
    return a.id
  }

  /** Progressive content while a job runs — throttled by callers. */
  function updateArtifactProgress(artifactId: string, content: string, title?: string) {
    const now = new Date().toISOString()
    const current = artifacts.find(a => a.id === artifactId)
    if (!current) return
    const next = { ...current, content, title: title ?? current.title, updatedAt: now, status: 'generating' as const }
    setArtifacts(prev => prev.map(a => a.id === artifactId ? next : a))
    artifactEvents.updated(next)
    void api.artifacts.upsert(next).catch(() => undefined)
  }

  function setArtifactStatus(artifactId: string, status: 'ready' | 'failed', content?: string) {
    const now = new Date().toISOString()
    const current = artifacts.find(a => a.id === artifactId)
    if (!current) return
    const next = { ...current, status, content: content ?? current.content, updatedAt: now }
    setArtifacts(prev => prev.map(a => a.id === artifactId ? next : a))
    artifactEvents.updated(next)
    void api.artifacts.upsert(next).catch(() => undefined)
  }

  return { createArtifactFromMessage, createBlankDocument, createBlockArtifact, createExportArtifact, saveArtifactVersion, renameArtifact, deleteArtifact, branchArtifact,
    addArtifactToActiveCanvas, archiveLegacyShelfNoteCopies, unpinArtifactFromActiveCanvas,
    createPlaceholderArtifact, updateArtifactProgress, setArtifactStatus }
}
