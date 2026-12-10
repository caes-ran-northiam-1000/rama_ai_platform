/**
 * UI/session store slice — source reader, feedback, onboarding, quick-create
 * and draft text. Extracted from AppStore; no stream/thread lifecycle deps.
 */
import type { Dispatch, SetStateAction } from 'react'
import type { ChatMessage, Prefs, Project, Source, Task } from '../../types'
import { knowledgeSources } from '../sources/sources'
import { api } from '../api/client'

export interface UiActionDeps {
  showToast: (message: string, undo?: () => void) => void
  dismissToast: () => void
  refreshProjects: () => Promise<boolean>
  logAudit: (action: string, target: string, severity?: any) => void
  setActiveSourceId: Dispatch<SetStateAction<string | null>>
  setReaderQuote: Dispatch<SetStateAction<string | null>>
  setFeedbackFor: Dispatch<SetStateAction<ChatMessage | null>>
  setFeedbackRatings: Dispatch<SetStateAction<Record<string, number>>>
  setOnboardingOpen: Dispatch<SetStateAction<boolean>>
  setCommandOpen: Dispatch<SetStateAction<boolean>>
  setPref: <K extends keyof Prefs>(key: K, value: Prefs[K]) => void
  setDrafts: Dispatch<SetStateAction<Record<string, string>>>
  setProjects: Dispatch<SetStateAction<Project[]>>
  setTasks: Dispatch<SetStateAction<Task[]>>
  setSources: Dispatch<SetStateAction<Source[]>>
  sources: Source[]
}

export function createUiActions({
  showToast, dismissToast, refreshProjects, logAudit,
  setActiveSourceId, setReaderQuote, setFeedbackFor, setFeedbackRatings,
  setOnboardingOpen, setCommandOpen, setPref, setDrafts, setProjects, setTasks, setSources, sources,
}: UiActionDeps) {
  return {
    openSource(id: string, quote?: string) {
      setFeedbackFor(null)
      setActiveSourceId(id); setReaderQuote(quote ?? null); setPref('rightOpen', true)
      if (!sources.some((s: any) => s.id === id)) {
        void knowledgeSources.get(id).then((res) => {
          if (!res.ok) { showToast(res.kind === 'not_found' || res.kind === 'forbidden'
            ? 'This source is not available anymore.' : 'Could not load this source.'); return }
          const src = res.value
          setSources((prev: any) => prev.some((s: any) => s.id === id) ? prev : [...prev, src])
        })
      }
    },
    closeSource() { setActiveSourceId(null); setReaderQuote(null) },
    openFeedback(m: ChatMessage) {
      setActiveSourceId(null); setReaderQuote(null)
      setFeedbackFor(m); setPref('rightOpen', true)
    },
    closeFeedback() { setFeedbackFor(null) },
    markFeedback(id: string, rating: number | null) {
      setFeedbackRatings(prev => {
        const next = { ...prev }
        if (rating == null) delete next[id]; else next[id] = rating
        return next
      })
    },
    setCommandOpen,
    dismissOnboarding() { setOnboardingOpen(false); setPref('onboardingDone', true) },
    replayOnboarding() { setOnboardingOpen(true); setPref('onboardingDone', false) },
    showToast, dismissToast, refreshProjects, logAudit,
    async createProject(name: string, description = '') {
      const project = await api.projects.create(name, description)
      setProjects((prev: any) => [project, ...prev.filter((p: any) => p.id !== project.id)])
      showToast(`Created “${project.name}”`)
      return project
    },
    async createTask(title: string, projectId?: string) {
      if (!projectId) { showToast('Select a project before adding a task.'); return false }
      try {
        const task = await api.tasks.create(title, projectId)
        setTasks((prev: any) => [task, ...prev.filter((item: Task) => item.id !== task.id)])
        showToast('Task added')
        return true
      } catch (error: any) {
        showToast(error?.status === 403
          ? 'Only project owners and administrators can add tasks.'
          : 'The task could not be saved. Please try again.')
        return false
      }
    },
    setDraft(threadId: string | null, text: string) {
      if (!threadId) return
      setDrafts((prev: any) => ({ ...prev, [threadId]: text }))
    },
  }
}
