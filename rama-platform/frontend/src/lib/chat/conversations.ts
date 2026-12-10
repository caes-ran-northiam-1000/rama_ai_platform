// RG-I.1 — Conversations domain boundary.
// Backend owns durable conversation truth (/api/conversations*);
// this module is the typed frontend integration seam: it normalizes
// transport errors into explicit kinds so callers never collapse a
// 404, a 403 and a network failure into the same empty result.
// AppStore keeps state ownership (threads/messages are a reconciled
// server representation); this module owns request semantics only.
import type { ChatThread, ChatMessage } from '../../types'
import { api } from '../api/client'

import { callApi, type ApiResult, type ApiErrorKind } from '../api/result'

export type ConversationErrorKind = ApiErrorKind
export type ConversationResult<T> = ApiResult<T>

export const conversations = {
  list: () => callApi(() => api.chat.listThreads()),
  messages: (threadId: string) => callApi(() => api.chat.getMessages(threadId)),
  createPending: (title: string): Promise<ChatThread> => api.chat.createThread(title),
  remove: (threadId: string) => callApi(() => api.chat.deleteThread(threadId)),
  update: (threadId: string, patch: Parameters<typeof api.chat.updateThread>[1]) =>
    callApi(() => api.chat.updateThread(threadId, patch)),
  branch: (threadId: string, messageId: string) =>
    callApi(() => api.chat.branchThread(threadId, messageId)),
}

export type { ChatThread, ChatMessage }
