/**
 * Workspace store slice — attachments, templates, branches, highlights,
 * insights, source annotations and thread metadata. Extracted from
 * AppStore; subscribes only to workspace-domain state.
 */
import type { Dispatch, SetStateAction } from 'react'
import type {
  Artifact, Attachment, Branch, ChatMessage, ChatThread, Project, Source,
  SourceAnnotation, SourceHighlight,
} from '../../types'
import { api } from '../api/client'
import { conversations } from '../chat/conversations'
import { knowledgeSources } from '../sources/sources'

export interface WorkspaceActionDeps {
  attachments: Attachment[]
  templates: { id: string; label: string; body: string }[]
  branches: Branch[]
  activeBranch: string | null
  activeThreadId: string | null
  messages: ChatMessage[]
  threads: ChatThread[]
  sources: Source[]
  projects: Project[]
  setAttachments: Dispatch<SetStateAction<Attachment[]>>
  setTemplates: Dispatch<SetStateAction<{ id: string; label: string; body: string }[]>>
  setBranches: Dispatch<SetStateAction<Branch[]>>
  setActiveBranch: Dispatch<SetStateAction<string | null>>
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>
  setHighlights: Dispatch<SetStateAction<Record<string, SourceHighlight[]>>>
  setSavedInsights: Dispatch<SetStateAction<string[]>>
  setSources: Dispatch<SetStateAction<Source[]>>
  setThreads: Dispatch<SetStateAction<ChatThread[]>>
  setArtifacts: Dispatch<SetStateAction<Artifact[]>>
  artifacts: Artifact[]
  manualTitleRef: { current: Set<string> }
  showToast: (message: string, undo?: () => void) => void
}

export function createWorkspaceActions({
  attachments, templates, branches, activeBranch, activeThreadId, messages,
  threads, sources, projects,
  setAttachments, setTemplates, setBranches, setActiveBranch, setMessages,
  setHighlights, setSavedInsights, setSources, setThreads, setArtifacts, artifacts, manualTitleRef, showToast,
}: WorkspaceActionDeps) {
  return {
    addAttachment(a: Attachment) { setAttachments((prev: any) => [...prev, a]) },
    updateAttachment(id: string, patch: Partial<Attachment>) {
      setAttachments((prev: any) => prev.map((item: Attachment) =>
        item.id === id ? { ...item, ...patch } : item))
    },
    removeAttachment(id: string) {
      const removed = attachments.find((a: any) => a.id === id)
      setAttachments((prev: any) => prev.filter((a: any) => a.id !== id))
      if (removed) showToast(`Removed ${removed.name}`, () => setAttachments((prev: any) => [...prev, removed]))
    },
    clearAttachments() {
      attachments.forEach((item: any) => { if (item.url?.startsWith('blob:')) URL.revokeObjectURL(item.url) })
      setAttachments([])
    },
    saveTemplate(label: string, body: string) {
      setTemplates((prev: any) => [...prev, { id: `t${Date.now()}`, label, body }])
      showToast(`Saved template “${label}”`)
    },
    createBranch(label: string, upTo: number) {
      if (!activeThreadId) return
      const b: Branch = { id: `b${Date.now()}`, label, messages: messages.slice(0, upTo) }
      setBranches((prev: any) => [...prev, b]); setActiveBranch(b.id); setMessages(b.messages)
      showToast(`Branched from message ${upTo}`)
    },
    setActiveBranch(id: string | null) {
      setActiveBranch(id)
      const b = branches.find((x: any) => x.id === id)
      if (b) setMessages(b.messages)
      else if (activeThreadId) void api.chat.getMessages(activeThreadId).then(setMessages)
    },
    addHighlight(sourceId: string, h: Omit<SourceHighlight, 'id' | 'createdAt'>) {
      setHighlights((prev: any) => ({ ...prev, [sourceId]: [...(prev[sourceId] ?? []), { ...h, id: `h${Date.now()}`, createdAt: new Date().toISOString() }] }))
      showToast('Highlight saved')
    },
    removeHighlight(sourceId: string, id: string) {
      setHighlights((prev: any) => ({ ...prev, [sourceId]: (prev[sourceId] ?? []).filter((x: any) => x.id !== id) }))
    },
    async addSourceAnnotation(sourceId: string, annotation: Omit<SourceAnnotation, 'id' | 'createdAt'>) {
      try {
        const res = await knowledgeSources.annotate(sourceId, annotation)
        if (!res.ok) { showToast(res.kind === 'unauthorized' ? 'Your session expired.' : 'This annotation could not be saved. Please try again.'); return false }
        const created = res.value
        setSources((prev: any) => prev.map((source: any) => source.id === sourceId
          ? { ...source, annotations: [...(source.annotations ?? []), created] }
          : source))
        showToast('Source annotation saved')
        return true
      } catch { showToast('This annotation could not be saved. Please try again.'); return false }
    },
    saveInsight(text: string) {
      const clean = text.trim()
      if (!clean) return
      setSavedInsights((prev: any) => [clean, ...prev.filter((item: any) => item !== clean)].slice(0, 100))
      showToast('Insight saved to your library')
    },
    assignSourceToProject(sourceId: string, projectId?: string) {
      setSources((prev: any) => prev.map((source: any) => source.id === sourceId ? { ...source, projectId: projectId || undefined } : source))
      const project = projects.find((item: any) => item.id === projectId)
      showToast(project ? `Source added to ${project.name}` : 'Source removed from project')
    },
    async updateThreadMeta(id: string, patch: { title?: string; pinned?: boolean; archived?: boolean }) {
      if (patch.title !== undefined) {
        if (patch.title.trim()) manualTitleRef.current.add(id)
        else manualTitleRef.current.delete(id)
      }
      const res = await conversations.update(id, patch)
      if (res.ok) setThreads((prev: any) => prev.map((thread: any) => thread.id === id ? { ...thread, ...res.value } : thread))
      else showToast(res.kind === 'not_found' || res.kind === 'forbidden'
        ? 'That conversation is not available to you.'
        : 'The conversation could not be updated. Please try again.')
    },
    async setThreadProject(threadId: string, projectId?: string) {
      const res = await conversations.update(threadId, { projectId })
      if (res.ok) {
        setThreads((prev: any) => prev.map((thread: any) => thread.id === threadId ? { ...thread, ...res.value } : thread))
        showToast(projectId ? 'Conversation linked to project' : 'Conversation unlinked from project')
      } else showToast(res.kind === 'not_found' || res.kind === 'forbidden'
        ? 'That conversation is not available to you.'
        : 'The project link could not be updated. Please try again.')
    },
  }
}
