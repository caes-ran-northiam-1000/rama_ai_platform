/**
 * Chat domain — threads, messages, streaming answers, tools, media.
 * Extracted from ramaAdapter; composes on ./chatKit + ../http.
 */
import { rama, timedFetch, LONG_TIMEOUT_MS, authHeaders, parseError, getCsrfToken } from '../http'
import {
  PENDING, streamChat, toThread, toMessage, activePath, branchOptionsFor,
  descendantTip, toSourceRecord, sourceRegistry, registerSource,
  docKindToType, sourceDisplayText, citationsFor,
  type StreamHandlers, type ChatRequestOptions,
} from '../chatKit'
import type {
  ChatMessage, ChatThread, MessageAttachment, Source, BranchOption, MessageContext, GuardReport,
} from '../../../types'
import type { RamaConversationEntry, RamaConversationTree, RamaMessage, RamaSourceRecord } from '../chatKit'
import { routedCapabilities } from '../../chat/intentRoute'
import type { ContentBlock, StreamEvent } from '../../rich/protocol'

function savedModelPreferences(): { generation: Record<string, number>; assistantInstructions: string } {
  if (typeof localStorage === 'undefined') return { generation: {}, assistantInstructions: '' }
  try {
    const prefs = JSON.parse(localStorage.getItem('ramaModelPreferences') || '{}') as Record<string, unknown>
    const generation: Record<string, number> = {}
    if (!prefs.auto) {
      const temperature = Number(prefs.temperature)
      const maxTokens = Number(prefs.maxTokens)
      if (Number.isFinite(temperature)) generation.temperature = temperature
      if (Number.isFinite(maxTokens)) generation.max_new_tokens = maxTokens
    }
    return { generation, assistantInstructions: String(prefs.style || '').slice(0, 8000) }
  } catch { return { generation: {}, assistantInstructions: '' } }
}

export const chatApi = {
  async listThreads(): Promise<ChatThread[]> {
    const items = await rama<RamaConversationEntry[]>('/api/conversations')
    return (items ?? []).map(toThread)
  },
  async createThread(title: string): Promise<ChatThread> {
    // Rama creates conversations lazily on the first streamed message; the
    // `saved` SSE event reconciles the real id (see streamAnswer/onSaved).
    // id carries a unique nonce BEFORE the title — `pending:<title>` alone
    // collided across threads (every "New chat" shared one id → duplicate
    // React keys, shared drafts, adoptSavedThread renaming multiple threads).
    // streamAnswer strips the nonce when deriving body.title.
    return {
      id: `${PENDING}${crypto.randomUUID().slice(0, 8)}:${title}`, title: title || 'New chat',
      pinned: false, archived: false,
      updatedAt: new Date().toISOString(), preview: ''
    }
  },
  async deleteThread(threadId: string): Promise<void> {
    if (threadId.startsWith(PENDING)) return
    await rama(`/api/conversations/${threadId}`, { method: 'DELETE' })
  },
  async restoreThread(_thread: ChatThread): Promise<void> {
    // The backend has no undelete; callers should not offer restore for
    // server-persisted threads.
    throw new Error('Conversation restore is not supported by the backend.')
  },
  async getMessages(threadId: string): Promise<ChatMessage[]> {
    if (threadId.startsWith(PENDING)) return []
    // tree=true returns every node (incl. off-path branch siblings) plus
    // active_leaf_id; we compute the active path and sibling options here.
    const conv = await rama<RamaConversationTree>(`/api/conversations/${threadId}?tree=true`)
    const nodes = conv.messages ?? []
    const path = activePath(nodes, conv.active_leaf_id)
    const opts = branchOptionsFor(nodes, path)
    return path.map((m, i) => toMessage(threadId, m, i, m.id ? opts.get(m.id) : undefined))
  },
  async sendMessage(threadId: string, content: string,
                    attachments: MessageAttachment[] = []): Promise<ChatMessage> {
    return {
      id: `${threadId}-u${Date.now()}`, threadId, role: 'user', content,
      createdAt: new Date().toISOString(), status: 'complete',
      attachments: attachments.length ? attachments : undefined,
    }
  },
  async uploadAttachment(file: File): Promise<MessageAttachment> {
    const form = new FormData()
    form.append('file', file, file.name)
    const response = await timedFetch('/api/chat/attachments', {
      method: 'POST', credentials: 'same-origin',
      headers: authHeaders(false), body: form,
    }, LONG_TIMEOUT_MS)
    if (!response.ok) throw await parseError(response)
    const result = await response.json() as { attachment: MessageAttachment }
    return result.attachment
  },
  async listAttachments(params?: { limit?: number; offset?: number }): Promise<{
    attachments: MessageAttachment[]
    count: number
  }> {
    const query = new URLSearchParams()
    if (params?.limit !== undefined) query.set('limit', String(params.limit))
    if (params?.offset !== undefined) query.set('offset', String(params.offset))
    const suffix = query.toString()
    const result = await rama<{
      attachments?: MessageAttachment[]
      count?: number
    }>(`/api/chat/attachments${suffix ? `?${suffix}` : ''}`)
    return {
      attachments: Array.isArray(result.attachments) ? result.attachments : [],
      count: Number(result.count) || 0,
    }
  },
  async getAttachment(id: string): Promise<MessageAttachment> {
    const result = await rama<{ attachment: MessageAttachment }>(
      `/api/chat/attachments/${encodeURIComponent(id)}`)
    return result.attachment
  },
  async deleteAttachment(id: string): Promise<void> {
    await rama(`/api/chat/attachments/${encodeURIComponent(id)}`, { method: 'DELETE' })
  },
  attachmentContentUrl(id: string): string {
    return `/api/chat/attachments/${encodeURIComponent(id)}/content`
  },
  async extractAttachmentText(id: string): Promise<Record<string, unknown>> {
    const response = await timedFetch(
      `/api/chat/attachments/${encodeURIComponent(id)}/extract-text`,
      { method: 'POST', credentials: 'same-origin', headers: authHeaders(false) },
      LONG_TIMEOUT_MS)
    if (!response.ok) throw await parseError(response)
    return response.json()
  },
  streamAnswer(
    threadId: string,
    question: string,
    handlers: StreamHandlers,
    options: ChatRequestOptions = {}
  ): Promise<() => void> {
    const pending = threadId.startsWith(PENDING)
    const modelPrefs = savedModelPreferences()
    const body: Record<string, unknown> = {
      question,
      conversation_id: pending ? null : threadId,
      depth: options.depth ?? 'auto',
      use_knowledge: options.useKnowledge ?? true,
      collection_ids: options.collectionIds ?? null,
      document_scope: options.documentScope ? {
        document_id: options.documentScope.documentId,
        ...(options.documentScope.page === undefined ? {} : { page: options.documentScope.page }),
        ...(options.documentScope.quote ? { quote: options.documentScope.quote } : {}),
      } : undefined,
      attachments_text: options.attachmentsText ?? '',
      attachment_ids: options.attachmentIds ?? [],
      image_attachments: options.imageAttachments ?? [],
      generation: modelPrefs.generation,
      assistant_instructions: modelPrefs.assistantInstructions,
      project_id: options.projectId,
      model_profile_id: options.modelProfileId,
      regenerate_message_id: options.regenerateMessageId,
      supersedes_message_id: options.supersedesMessageId,
      route_plans: options.routePlans ?? [],
      save: true,
      // rich fenced blocks the renderer supports (backend emits matching rules)
      ui_capabilities: routedCapabilities(question),
      // RG-00.2: canonical content-protocol events alongside legacy SSE
      rich_stream: true
    }
    if (pending) {
      // id format: pending:<nonce>:<title> — title may itself contain ':'
      const rest = threadId.slice(PENDING.length)
      const sep = rest.indexOf(':')
      body.title = sep >= 0 ? rest.slice(sep + 1) : rest
    }
    return streamChat(body, handlers, threadId)
  },
  async regenerate(threadId: string, question: string, handlers: StreamHandlers,
                   regenerateMessageId?: string): Promise<() => void> {
    const modelPrefs = savedModelPreferences()
    // Persisted regeneration (Grace Mini 2): the backend appends a sibling
    // assistant message under the same user turn and reuses the recorded
    // effective scope. Falls back to the legacy unsaved re-issue when no
    // server message id is available (pending/local threads).
    if (regenerateMessageId && !threadId.startsWith(PENDING)) {
      return streamChat({
        question, conversation_id: threadId,
        regenerate_message_id: regenerateMessageId,
        depth: 'auto', use_knowledge: true, collection_ids: null,
        generation: modelPrefs.generation, assistant_instructions: modelPrefs.assistantInstructions,
        save: true, rich_stream: true
      }, handlers, threadId)
    }
    return streamChat({
      question, conversation_id: threadId.startsWith(PENDING) ? null : threadId,
      depth: 'auto', use_knowledge: true, collection_ids: null,
      generation: modelPrefs.generation, assistant_instructions: modelPrefs.assistantInstructions,
      save: false
    }, handlers, threadId)
  },
  async commitStoppedMessage(_threadId: string, _content: string): Promise<ChatMessage> {
    // Stopped streams are not persisted server-side; the partial text stays
    // client-side only. Return a marker the store can ignore.
    return {
      id: `stopped-${Date.now()}`, threadId: _threadId, role: 'assistant',
      content: _content, createdAt: new Date().toISOString(), status: 'complete'
    }
  },
  async share(_threadId: string): Promise<{ url: string }> {
    throw new Error('Conversation sharing is not available yet.')
  },
  // Grace Mini 2 item 7 — typed chat tool calls
  async listChatTools(): Promise<{ tools: { name: string; description: string;
      risk: string; approval: boolean; params: Record<string, unknown> }[] }> {
    return rama('/api/chat/tools')
  },
  async callChatTool(tool: string, args: Record<string, unknown> | null,
                     conversationId?: string): Promise<Record<string, unknown>> {
    return rama('/api/chat/tools/call', {
      method: 'POST',
      body: { tool, args, conversation_id: conversationId ?? null },
    })
  },
  async decideChatTool(pendingId: string,
                       decision: 'approve' | 'deny'): Promise<Record<string, unknown>> {
    return rama(`/api/chat/tools/${encodeURIComponent(pendingId)}/decide`, {
      method: 'POST', body: { decision },
    })
  },
  // Grace Mini 2 items 5/6 — media extraction (OCR / STT)
  async mediaEngines(): Promise<{ ocr_available: boolean; stt_available: boolean;
      location: string; engines: { ocr: string | null; stt: string | null } }> {
    return rama('/api/media/engines')
  },
  async attachmentRoutePlan(body: {
    filename: string
    media_type: string
    size_bytes: number
    model_profile_id?: string
  }): Promise<Record<string, unknown>> {
    return rama('/api/chat/route-plan', {
      method: 'POST',
      body,
    })
  },
  async mediaVisionHealth(): Promise<{ available: boolean; enabled: boolean }> {
    return rama('/api/media/vision-health')
  },
  async mediaOcr(file: File): Promise<Record<string, unknown>> {
    const fd = new FormData()
    fd.append('file', file)
    const res = await timedFetch('/api/media/ocr', { method: 'POST', credentials: 'same-origin',
      headers: authHeaders(false), body: fd }, LONG_TIMEOUT_MS)
    if (!res.ok) throw await parseError(res)
    return res.json()
  },
  async mediaGenerateImage(body: {
    prompt: string
    profile_id: string
    model?: string
    size?: string
    n?: number
  }): Promise<Record<string, unknown>> {
    return rama('/api/media/images/generations', {
      method: 'POST',
      body,
      timeoutMs: LONG_TIMEOUT_MS,
    })
  },
  async mediaEditImage(file: File, body: {
    prompt: string
    profile_id: string
    model?: string
    size?: string
  }): Promise<Record<string, unknown>> {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('prompt', body.prompt)
    fd.append('profile_id', body.profile_id)
    if (body.model) fd.append('model', body.model)
    if (body.size) fd.append('size', body.size)
    const res = await timedFetch('/api/media/images/edits', {
      method: 'POST',
      credentials: 'same-origin',
      headers: authHeaders(false),
      body: fd,
    }, LONG_TIMEOUT_MS)
    if (!res.ok) throw await parseError(res)
    return res.json()
  },
  async mediaDocumentText(file: File): Promise<Record<string, unknown>> {
    const fd = new FormData()
    fd.append('file', file)
    const res = await timedFetch('/api/media/document-text', { method: 'POST',
      credentials: 'same-origin', headers: authHeaders(false), body: fd }, LONG_TIMEOUT_MS)
    if (!res.ok) throw await parseError(res)
    return res.json()
  },
  async mediaTranscribe(file: File | Blob, filename = 'audio.webm'):
      Promise<Record<string, unknown>> {
    const fd = new FormData()
    fd.append('file', file, filename)
    const res = await timedFetch('/api/media/transcribe', { method: 'POST',
      credentials: 'same-origin', headers: authHeaders(false), body: fd }, LONG_TIMEOUT_MS)
    if (!res.ok) throw await parseError(res)
    return res.json()
  },
  async mediaVideoFrames(file: File | Blob, filename = 'video.mp4', frameCount = 4):
      Promise<Record<string, unknown>> {
    const fd = new FormData()
    fd.append('file', file, filename)
    fd.append('frame_count', String(frameCount))
    const res = await timedFetch('/api/media/video-frames', { method: 'POST',
      credentials: 'same-origin', headers: authHeaders(false), body: fd }, LONG_TIMEOUT_MS)
    if (!res.ok) throw await parseError(res)
    return res.json()
  },
  async updateThread(threadId: string, patch: Partial<ChatThread>): Promise<ChatThread> {
    const body: Record<string, unknown> = {}
    if (patch.title !== undefined) body.title = patch.title
    if (patch.pinned !== undefined) body.pinned = patch.pinned
    if (patch.archived !== undefined) body.folder = patch.archived ? 'archived' : ''
    if (patch.projectId !== undefined) body.project_id = patch.projectId || null
    if ((patch as { activeLeafId?: string | null }).activeLeafId !== undefined)
      body.active_leaf_id = (patch as { activeLeafId?: string | null }).activeLeafId
    const updated = await rama<RamaConversationEntry>(`/api/conversations/${threadId}`, {
      method: 'PATCH', body
    })
    return toThread({ ...updated, id: threadId })
  },
  // v3 turn-tree fork: creates a NEW conversation keeping messages up to
  // the given message id; returns the new conversation id.
  async branchThread(threadId: string, messageId: string): Promise<string> {
    const res = await rama<{ conversation_id: string }>(
      `/api/v3/chat/threads/${encodeURIComponent(threadId)}/branch`,
      { body: { message_id: messageId } })
    return res.conversation_id
  },

}
