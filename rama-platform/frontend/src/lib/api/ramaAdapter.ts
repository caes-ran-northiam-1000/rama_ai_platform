// Rama platform adapter for the V5 webapp.
// Backed by the live rama_server FastAPI backend (same origin via the Vite
// /api proxy). Session-cookie auth + X-CSRF-Token on mutations.
//
// Real endpoints used:
//   GET    /api/auth/me|config, POST /api/auth/login|register|logout
//   GET    /api/conversations[/{id}], PATCH/DELETE /api/conversations/{id}
//   POST   /api/chat/stream  (SSE), POST /api/chat/{request_id}/cancel
//   GET    /api/knowledge/collections, /api/knowledge/collections/{id}/documents,
//          /api/knowledge/documents/{id}[/preview]
//   GET/POST /api/sydney/workspace/projects, PATCH/POST .../archive
//   GET    /api/logs, GET /api/account/usage
//   GET/POST/DELETE /api/v4/memory (Studio memory tab)
//   POST   /api/v4/evidence/entries (source annotations)
import type {
  ActivityItem, Artifact, ChatMessage, ChatThread, Citation,
  Decision, Milestone, Project, Risk, Source, SourceAnnotation, Task, UsageStats
} from '../../types'
import { RichReducer, type ContentBlock, type StreamEvent } from '../rich/protocol'
import { drainSseBlocks, parseSsePayload, mergeTokenReplay } from './sse'
import { uiCapabilities } from '../chat/capabilities'

import {
  rama, timedFetch, ensureCsrfToken, getCsrfToken, setCsrfToken,
  setUnauthorizedHandler, API_TIMEOUT_MS, LONG_TIMEOUT_MS,
  authHeaders, parseError, ensureCsrf, handleUnauthorized,
  type RamaUser, type RamaSession,
} from './http'

export {
  rama, timedFetch, ensureCsrfToken, getCsrfToken, setCsrfToken,
  setUnauthorizedHandler, API_TIMEOUT_MS, LONG_TIMEOUT_MS,
}
export type { RamaUser, RamaSession }
export { resetSourceRegistry } from './chatKit'
export { knowledgeApi } from './domains/knowledge'
export type { StreamHandlers, ChatRequestOptions } from './chatKit'
import { projectApi } from './domains/projects'
import { artifactApi } from './domains/artifacts'
import { chatApi } from './domains/chat'
import { sourceApi } from './domains/sources'
import { objectLibraryApi } from './domains/objectLibrary'
import { intakeApi } from './domains/intake'
import { knowledgeApi } from './domains/knowledge'
import { evalApi } from './domains/eval'
import { modelApi } from './domains/models'
import { notificationApi } from './domains/notifications'
import { researchApi } from './domains/research'
import { claimApi } from './domains/claims'
import { missionApi } from './domains/missions'
import { documentApi } from './domains/documents'
import { studioApi } from './domains/studio'
import { systemApi } from './domains/system'

// ---------------------------------------------------------------------------
// auth
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// auth
// ---------------------------------------------------------------------------

export const authApi = {
  async me(): Promise<RamaSession> {
    const res = await timedFetch('/api/auth/me', { credentials: 'same-origin' })
    if (!res.ok) throw await parseError(res)
    const body = (await res.json()) as RamaSession
    setCsrfToken(body.csrf_token ?? getCsrfToken())
    return body
  },
  async login(username: string, password: string, remember = true): Promise<RamaSession> {
    const res = await timedFetch('/api/auth/login', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password, remember })
    })
    if (!res.ok) throw await parseError(res)
    const body = (await res.json()) as RamaSession & { expires_in?: number }
    setCsrfToken(body.csrf_token ?? null)
    return body
  },
  async devLogin(): Promise<RamaSession> {
    const res = await timedFetch('/api/auth/dev-login', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: '{}'
    })
    if (!res.ok) throw await parseError(res)
    const body = (await res.json()) as RamaSession
    setCsrfToken(body.csrf_token ?? null)
    return body
  },
  async register(fields: {
    username: string; password: string; confirm_password: string
    email: string; first_name?: string; last_name?: string
  }): Promise<RamaSession> {
    const res = await timedFetch('/api/auth/register', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        username: fields.username, password: fields.password,
        confirm_password: fields.confirm_password, email: fields.email,
        first_name: fields.first_name ?? '', last_name: fields.last_name ?? ''
      })
    })
    if (!res.ok) throw await parseError(res)
    const body = (await res.json()) as RamaSession
    setCsrfToken(body.csrf_token ?? null)
    return body
  },
  async logout(): Promise<void> {
    try {
      await rama('/api/auth/logout', { method: 'POST', body: {} })
    } finally {
      setCsrfToken(null)
    }
  }
}

// ---------------------------------------------------------------------------
// Rama response shapes (subset of the real backend)
// ---------------------------------------------------------------------------


export const ramaApi = {
  ...chatApi,
  ...sourceApi,
  // ---- v5 object library (persisted capability assets) ----
  ...objectLibraryApi,  // v5 object library (persisted capability assets)
  // ---- v5 intake sources (FE-03.1 Sources & Library) ----
  ...intakeApi,  // v5 intake sources (FE-03.1 Sources & Library)
  // ---- knowledge library (FE-03.2) ----
  ...knowledgeApi,  // knowledge library (FE-03.2)
  // ---- evaluation dashboard (/api/eval, admin session) ----
  ...evalApi,  // evaluation dashboard (/api/eval, admin session)
  // ---- model management (/api/models, admin) ----
  ...modelApi,  // model management (/api/models, admin)
  // ---- sydney notifications (flag: sydney_notifications_v1) ----
  ...notificationApi,  // sydney notifications (flag: sydney_notifications_v1)
  // ---- v5 research missions (FE-04.1) ----
  ...researchApi,  // v5 research missions (FE-04.1)
  // ---- v5 claim → evidence lineage (Plan 12 inspector) ----
  ...claimApi,  // v5 claim → evidence lineage (Plan 12 inspector)
  // ---- v5 execution missions (Prompt 10 workbench) ----
  ...missionApi,  // v5 execution missions (Prompt 10 workbench)
  // ---- v5 content documents (Plan 11 RG-00) ----
  ...documentApi,  // v5 content documents (Plan 11 RG-00)
  // ---- studio resources (durable drafts; flag v5.studio_resources) ----
  ...studioApi,  // studio resources (durable drafts; flag v5.studio_resources)
  // ---- projects (Sydney workspace projects) ----
  ...projectApi,
  ...artifactApi,
  // ---- system ----
  ...systemApi,  // system
}

// ---------------------------------------------------------------------------
// v4 memory — Studio "Memory" tab (personal scope)
// ---------------------------------------------------------------------------

export interface RamaMemoryItem {
  memory_id: string
  content: string
  scope?: string
  provenance?: string
  review_status?: string
  created_at?: string
  updated_at?: string
}

export const memoryApi = {
  async list(): Promise<RamaMemoryItem[]> {
    const res = await rama<{ items?: RamaMemoryItem[] }>('/api/v4/memory?scope=personal&limit=200')
    return res.items ?? []
  },
  async create(content: string, kind: string): Promise<RamaMemoryItem> {
    return rama<RamaMemoryItem>('/api/v4/memory', {
      body: { content, scope: 'personal', source: 'user_stated', provenance: `atlas:kind=${kind}` }
    })
  },
  async remove(memoryId: string): Promise<void> {
    await rama(`/api/v4/memory/${memoryId}`, { method: 'DELETE' })
  }
}

// ---------------------------------------------------------------------------
// feedback — POST /api/feedback (thumb ratings + trusted corrections)
// ---------------------------------------------------------------------------

export interface FeedbackSubmission {
  feedback_type: 'rating' | 'correction' | 'report' | 'review' | 'evaluation'
  question?: string
  original_answer?: string
  correct_answer?: string
  alternate_answers?: { answer: string; rating: number | null }[]
  reasoning?: string
  context?: string
  user_comment?: string
  review_type?: string
  original_rating?: number | null
  corrected_rating?: number | null
  rating?: number | null
  language?: string
  topic?: string
  tags?: string[]
  conversation_id?: string
  turn_index?: number
  message_id?: string
  model?: string
  context_messages?: { role: string; text: string }[]
  possible_prompts?: string[]
  evidence_items?: { evidence_id: string; urls: string[]; retrieved_at: string }[]
  aspects?: string[]
  title?: string
  'title '?: string
  rating_scale?: { min: number; max: number }
}

export const feedbackApi = {
  submit(body: FeedbackSubmission): Promise<{ saved: boolean; feedback_id: string }> {
    return rama('/api/feedback', { body })
  }
}

// Per-user UI preferences persisted server-side in the user's directory.
export const accountApi = {
  getPreferences(): Promise<Record<string, unknown>> {
    return rama('/api/account/preferences')
  },
  updatePreferences(values: Record<string, unknown>): Promise<Record<string, unknown>> {
    return rama('/api/account/preferences', { method: 'PATCH', body: values })
  }
}

export { rama as ramaRequest }
