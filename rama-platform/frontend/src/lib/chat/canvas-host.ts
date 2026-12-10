/**
 * CanvasHost — the seam between the Canvas UI and the app store/API.
 *
 * Everything here is typed against what exists today: store actions in
 * AppStore (saveArtifactVersion, deleteArtifact, createArtifactFromMessage,
 * send, requestConfirm). Server-gated capabilities are optional members;
 * the UI shows them only when the host provides them.
 */
import { useMemo } from 'react'
import type { ChatMessage } from '../../types'
import { useApp } from '../store/AppStore'
import { api } from '../api/client'

export interface CanvasConfirmRequest {
  title: string
  detail?: string
  confirmLabel?: string
  destructive?: boolean
  run: () => void | Promise<void>
}

export interface AiEditRequest {
  artifactId: string
  /** Full working copy the user is looking at. */
  content: string
  selection?: { from: number; to: number; text: string }
  /** Preset ("shorten", "fix bugs") or free text. */
  instruction: string
  signal?: AbortSignal
  /** Progressive raw reply while the edit streams (for live placeholders). */
  onPartial?: (text: string) => void
}

export interface AiEditResult {
  /** Full patched content. Applied as a new version, never in place. */
  content: string
  summary: string
}

export interface CanvasHost {
  /** Appends a version (store: saveArtifactVersion → api.artifacts.saveVersion). */
  saveVersion(artifactId: string, content: string, label?: string): void
  /** Removes the artifact from Canvas and Deliverables. */
  remove(artifactId: string): void
  /** Clones the artifact as an independent branch (named versions take two). */
  branch(artifactId: string): void
  /** Saves an assistant message as a document artifact. */
  addLatestAnswer(message: ChatMessage): Promise<void>
  /** Sends a prompt to Rama in the current thread. */
  askRama(prompt: string, projectId?: string): Promise<void>
  /** In-app confirmation dialog (replaces window.confirm). */
  confirm(request: CanvasConfirmRequest): void
  projectIdFor(threadId: string | null | undefined): string | undefined
  /**
   * Server-gated AI edit. Leave undefined until an endpoint exists; when it
   * exists, either the chat stream (api.chat.stream) or the planned
   * POST /api/v5/artifacts/{id}/edit can back it.
   */
  edit?(request: AiEditRequest): Promise<AiEditResult>
}

const EDIT_OPEN = '<artifact-edit>'
const EDIT_CLOSE = '</artifact-edit>'

/** Prompt contract: the model returns SUMMARY + a single fenced replacement. */
export function buildEditPrompt(request: AiEditRequest): string {
  const parts = [
    'You are editing an artifact in a canvas workspace.',
    'Apply the instruction to the FULL artifact content and return the complete replacement — never a diff, never commentary outside the required format.',
    '',
    `INSTRUCTION: ${request.instruction}`,
  ]
  if (request.selection?.text) {
    parts.push('', `SELECTION (edit primarily this region, keep the rest intact):`,
      '```', request.selection.text.slice(0, 4000), '```')
  }
  parts.push('', 'ARTIFACT CONTENT:', '<artifact-content>', request.content.slice(0, 60_000), '</artifact-content>', '',
    'Respond with EXACTLY this format:', 'SUMMARY: <one line describing the change>',
    EDIT_OPEN, '<the complete new artifact content>', EDIT_CLOSE)
  return parts.join('\n')
}

export function parseEditReply(reply: string): AiEditResult {
  const start = reply.indexOf(EDIT_OPEN)
  const end = reply.lastIndexOf(EDIT_CLOSE)
  if (start < 0 || end <= start) {
    throw new Error('The model did not return an editable artifact. Try rephrasing the instruction.')
  }
  const content = reply.slice(start + EDIT_OPEN.length, end).replace(/^\n+|\n+$/g, '')
  if (!content.trim()) throw new Error('The model returned an empty artifact.')
  const summaryMatch = /SUMMARY:\s*([^\n]+)/.exec(reply.slice(0, start))
  return { content, summary: summaryMatch?.[1]?.trim() ?? 'Edit applied' }
}

async function runEditStream(threadId: string, prompt: string, onPartial?: (text: string) => void): Promise<string> {
  let text = ''
  let streamError: Error | null = null
  await new Promise<void>(resolve => {
    void api.chat.streamAnswer(threadId, prompt, {
      onToken: (t: string) => { text += t; onPartial?.(text) },
      onReplace: (t: string) => { text = t; onPartial?.(text) },
      onDone: () => resolve(),
      onError: (e: unknown) => {
        streamError = new Error(typeof e === 'string' && e ? e : 'The edit stream failed.')
        resolve()
      },
    }).catch((e: unknown) => {
      streamError = e instanceof Error ? e : new Error('The edit stream failed.')
      resolve()
    })
  })
  if (streamError) throw streamError
  return text
}

export function useCanvasHost(): CanvasHost {
  const app = useApp()
  return useMemo<CanvasHost>(() => ({
    saveVersion: (artifactId, content, label) => app.saveArtifactVersion(artifactId, content, label),
    remove: artifactId => app.deleteArtifact(artifactId),
    branch: artifactId => app.branchArtifact(artifactId),
    addLatestAnswer: async message => { await app.createArtifactFromMessage(message, 'document') },
    askRama: async (prompt, projectId) => { await app.send(prompt, projectId) },
    confirm: request => app.requestConfirm(request),
    projectIdFor: threadId => app.threads.find(thread => thread.id === threadId)?.projectId,
    edit: async request => {
      // Chat-stream-backed AI edit: the exchange lands in the active thread
      // (audit trail), and the model's replacement returns as a new version —
      // never applied in place, so every edit is undoable via Versions.
      let threadId = app.activeThreadId
      if (!threadId) {
        const created = await api.chat.createThread(`Edit: ${request.instruction.slice(0, 60)}`)
        threadId = created.id
      }
      const reply = await runEditStream(threadId, buildEditPrompt(request), request.onPartial)
      return parseEditReply(reply)
    },
  }), [app])
}
