import React, { createContext, useContext, useEffect, useMemo, useRef, useState, useCallback } from 'react'
import { useSyncExternalStoreWithSelector } from 'use-sync-external-store/shim/with-selector'
import type {
  AgentRun, Artifact, Attachment, AuditEvent, Branch, ChatMessage, ChatThread, Decision,
  EvalCase, Integration, MemoryItem, Milestone, Mission, ModelEntry, Monitor, Plugin,
  MessageAttachment, Project, PromptTemplate, Prefs, ReportDef, Risk, Source, SourceAnnotation, SourceHighlight,
  Tag, Task, View, Workflow
} from '../../types'
import { api } from '../api/client'
import { setUnauthorizedHandler, resetSourceRegistry, accountApi } from '../api/ramaAdapter'
import type { ChatRequestOptions } from '../api/ramaAdapter'
import type { ContentBlock } from '../rich/protocol'
import type { RamaUser } from '../api/ramaAdapter'
import { pathForView, parseRoute, surfaceForView } from '../navigation/routes'
import { conversations } from '../chat/conversations'
import { normalizeThreadId } from '../chat/canvas'
import { artifactEvents, onArtifactEvent } from '../artifacts/artifactEvents'
import { createArtifactActions } from './artifactActions'
import { createProjectActions } from './projectActions'
import { createWorkspaceActions } from './workspaceActions'
import { createA9Actions } from './a9Actions'
import { createUiActions } from './uiActions'
import { createSessionActions } from './sessionActions'
import { createThreadActions } from './threadActions'
import { StreamDraft, STREAMING_ID } from '../chat/streamDraft'
import { createActivityGroup, reduceActivityGroup } from '../chat/activity'
import { knowledgeSources } from '../sources/sources'

interface Undo { message: string; undo?: () => void }
interface FailedSend { threadId: string | null; body: string; projectId?: string;
  requestOptions?: ChatRequestOptions }
interface ConfirmRequest { title: string; detail?: string;
  confirmLabel?: string; destructive?: boolean;
  run: () => void | Promise<void> }
interface EditingMessage { serverId: string; text: string }

interface AppState {
  user: RamaUser | null
  authReady: boolean
  login: (username: string, password: string) => Promise<void>
  loginDev: () => Promise<void>
  register: (fields: { username: string; password: string; confirm_password: string; email: string; first_name?: string; last_name?: string }) => Promise<void>
  logout: () => Promise<void>
  view: View
  theme: Prefs['theme']
  dark: boolean
  prefs: Prefs
  sidebarOpen: boolean
  rightOpen: boolean
  rightWidth: number
  sidebarWidth: number
  activeThreadId: string | null
  threads: ChatThread[]
  messages: ChatMessage[]
  sources: Source[]
  projects: Project[]
  projectLoadState: 'idle' | 'loading' | 'ready' | 'unavailable' | 'error'
  tasks: Task[]
  artifacts: Artifact[]
  decisions: Decision[]
  risks: Risk[]
  milestones: Milestone[]
  streaming: boolean
  streamingThreadId: string | null
  activeSourceId: string | null
  previewAttachment: MessageAttachment | null
  readerQuote: string | null
  feedbackFor: ChatMessage | null
  feedbackRatings: Record<string, number>
  commandOpen: boolean
  onboardingOpen: boolean
  toast: Undo | null
  offline: boolean
  failedSends: FailedSend[]
  retryingFailed: boolean
  attachments: Attachment[]
  drafts: Record<string, string>
  templates: PromptTemplate[]
  branches: Branch[]
  activeBranch: string | null
  highlights: Record<string, SourceHighlight[]>
  savedInsights: string[]
  setView: (v: View, opts?: { replace?: boolean; url?: 'auto' | 'none' }) => void
  setTheme: (t: Prefs['theme']) => void
  toggleDark: () => void
  setSidebar: (open: boolean) => void
  setRight: (open: boolean) => void
  setRightWidth: (width: number) => void
  setPref: <K extends keyof Prefs>(key: K, value: Prefs[K]) => void
  openThread: (id: string, opts?: { replace?: boolean }) => Promise<void>
  newThread: () => Promise<ChatThread>
  deleteThread: (id: string) => void
  send: (text: string, projectId?: string,
    requestOptions?: ChatRequestOptions) => Promise<boolean>
  toggleActivity: (messageId: string) => void
  retryFailed: () => Promise<void>
  stop: () => void
  regenerate: (messageId?: string) => Promise<void>
  openSource: (id: string, quote?: string) => void
  closeSource: () => void
  openAttachmentPreview: (attachment: MessageAttachment) => void
  closeAttachmentPreview: () => void
  openFeedback: (m: ChatMessage) => void
  closeFeedback: () => void
  markFeedback: (messageId: string, rating: number | null) => void
  setCommandOpen: (open: boolean) => void
  dismissOnboarding: () => void
  showToast: (message: string, undo?: () => void) => void
  dismissToast: () => void
  refreshProjects: () => Promise<boolean>
  setDraft: (threadId: string | null, text: string) => void
  addAttachment: (a: Attachment) => void
  updateAttachment: (id: string, patch: Partial<Attachment>) => void
  removeAttachment: (id: string) => void
  clearAttachments: () => void
  saveTemplate: (label: string, body: string) => void
  createBranch: (label: string, upTo: number) => void
  setActiveBranch: (id: string | null) => void
  editingMessage: EditingMessage | null
  startEdit: (m: ChatMessage) => void
  cancelEdit: () => void
  switchBranch: (tipId: string) => Promise<void>
  branchFrom: (messageId: string) => Promise<void>
  branchIntoNewChat: (messageId: string) => Promise<void>
  pendingConfirm: ConfirmRequest | null
  requestConfirm: (req: ConfirmRequest) => void
  resolveConfirm: (approved: boolean) => void
  runTool: (tool: string, args: Record<string, unknown> | null) => Promise<void>
  decideTool: (messageId: string, decision: 'approve' | 'deny') => Promise<void>
  toolSpecs: { name: string; description: string; risk: string;
    approval: boolean; params: Record<string, unknown> }[]
  addHighlight: (sourceId: string, h: Omit<SourceHighlight, 'id' | 'createdAt'>) => void
  addSourceAnnotation: (sourceId: string, annotation: Omit<SourceAnnotation, 'id' | 'createdAt'>) => Promise<boolean>
  removeHighlight: (sourceId: string, id: string) => void
  saveInsight: (text: string) => void
  assignSourceToProject: (sourceId: string, projectId?: string) => void
  setThreadProject: (threadId: string, projectId?: string) => Promise<void>
  updateThreadMeta: (id: string, patch: { title?: string; pinned?: boolean; archived?: boolean }) => Promise<void>
  replayOnboarding: () => void
  createArtifactFromMessage: (m: ChatMessage, kind: Artifact['kind']) => Promise<void>
  createBlankDocument: () => string
  createBlockArtifact: (input: { kind: Artifact['kind']; title: string; spec: Record<string, unknown>; sourceMessageId?: string }) => Promise<void>
  createExportArtifact: (artifact: Artifact) => void
  addDecision: (projectId: string, d: Omit<Decision, 'id' | 'createdAt'>) => Promise<boolean>
  addRisk: (projectId: string, r: Omit<Risk, 'id'>) => Promise<boolean>
  addMilestone: (projectId: string, m: Omit<Milestone, 'id' | 'projectId'>) => Promise<boolean>
  setDecisionStatus: (id: string, status: Decision['status']) => void
  toggleMilestone: (id: string) => void
  updateProject: (id: string, patch: Partial<Project>) => Promise<boolean>
  saveArtifactVersion: (artifactId: string, content: string, label?: string) => void
  renameArtifact: (artifactId: string, title: string) => void
  deleteArtifact: (artifactId: string) => void
  branchArtifact: (artifactId: string) => void
  addArtifactToActiveCanvas: (artifactId: string) => string | null
  archiveLegacyShelfNoteCopies: (noteId: string) => boolean
  unpinArtifactFromActiveCanvas: (artifactId: string) => boolean
  createPlaceholderArtifact: (input: { title: string; kind?: Artifact['kind']; spec?: Record<string, unknown> }) => string
  updateArtifactProgress: (artifactId: string, content: string, title?: string) => void
  setArtifactStatus: (artifactId: string, status: 'ready' | 'failed', content?: string) => void
  moveTask: (id: string, status: Task['status']) => void
  createTask: (title: string, projectId?: string) => Promise<boolean>
  createProject: (name: string, description?: string) => Promise<Project>
  // Atlas 9
  workflows: Workflow[]; monitors: Monitor[]; agentRuns: AgentRun[]; evalCases: EvalCase[]
  models: ModelEntry[]; memories: MemoryItem[]; missions: Mission[]; reports: ReportDef[]
  auditLog: AuditEvent[]; integrations: Integration[]; plugins: Plugin[]; tags: Tag[]
  addWorkflow: (w: Omit<Workflow, 'id' | 'runs'>) => void
  toggleWorkflow: (id: string) => void
  runWorkflow: (id: string) => void
  deleteWorkflow: (id: string) => void
  addMonitor: (m: Omit<Monitor, 'id' | 'status' | 'lastCheck'>) => void
  checkMonitors: () => void
  deleteMonitor: (id: string) => void
  startAgent: (name: string, goal: string) => void
  addEvalCase: (c: Omit<EvalCase, 'id' | 'score' | 'ranAt'>) => void
  runEvals: () => void
  toggleModel: (id: string) => void
  addMemory: (kind: MemoryItem['kind'], text: string) => void
  toggleMemoryPin: (id: string) => void
  deleteMemory: (id: string) => void
  addMission: (title: string, objective: string) => void
  toggleMissionStep: (missionId: string, stepIdx: number) => void
  generateReport: (id: string) => void
  toggleIntegration: (id: string) => void
  togglePlugin: (id: string) => void
  addTag: (label: string, color: string) => void
  applyTag: (tagId: string, target: string) => void
  logAudit: (action: string, target: string, severity?: AuditEvent['severity']) => void
  exportWorkspaceJson: () => void
  importWorkspaceJson: (json: string) => void
  storageStats: () => { key: string; bytes: number }[]
}

const A9_DEFAULTS = {
  // No fabricated defaults: every list starts empty and fills only from the
  // backend or from things the user actually created.
  workflows: [] as Workflow[],
  monitors: [] as Monitor[],
  agentRuns: [] as AgentRun[],
  evalCases: [] as EvalCase[],
  models: [] as ModelEntry[],
  memories: [] as MemoryItem[],
  missions: [] as Mission[],
  reports: [] as ReportDef[],
  auditLog: [] as AuditEvent[],
  integrations: [] as Integration[],
  plugins: [] as Plugin[],
  tags: [] as Tag[]
}
const Ctx = createContext<AppState | null>(null)

// Module-level subscription bus for useAppSelector — populated by AppProvider.
const storeBus = {
  listeners: new Set<() => void>(),
  snapshot: null as AppState | null,
}
function storeSubscribe(cb: () => void) {
  storeBus.listeners.add(cb)
  return () => { storeBus.listeners.delete(cb) }
}
function storeSnapshot() {
  return storeBus.snapshot as AppState
}

// Stable actions facade: identity never changes, every call delegates to the
// latest committed store value. Pair with useAppSelector(state) so components
// re-render only on their state slices while actions stay current.
const actionsFacade = new Proxy({} as AppState, {
  get: (_t, key) => {
    const fn = (storeBus.snapshot as AppState | null)?.[key as keyof AppState]
    return typeof fn === 'function' ? (...args: unknown[]) => (fn as (...a: unknown[]) => unknown)(...args) : fn
  },
})
export type A9State = typeof A9_DEFAULTS
const isDesktop = () => typeof window === 'undefined' || window.innerWidth > 900

// Merge incoming source rows over local state: server rows win on shared
// fields, fields only present locally (e.g. annotations added offline)
// survive, and rows the server no longer returns are dropped.
function mergeSourceRows(prev: Source[], rows: Source[]): Source[] {
  const merged = rows.map(row => ({ ...(prev.find(local => local.id === row.id) ?? {}), ...row }))
  return [...prev.filter(local => !rows.some(row => row.id === local.id)), ...merged]
}

const DEFAULT_PREFS: Prefs = {
  theme: 'blue', dark: false, sidebarOpen: isDesktop(), rightOpen: false, rightWidth: 420, canvasOpen: false, sidebarWidth: 276,
  textSize: 'm', typeface: 'sans', reducedMotion: false, highContrast: false,
  dyslexiaFont: false, onboardingDone: false, ttsEngine: 'piper',
  ttsFallback: 'none', ttsVoice: ''
}

function load<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return fallback
    const parsed: unknown = JSON.parse(raw)
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? { ...fallback as object, ...parsed as object } as T
      : fallback
  } catch { return fallback }
}
function loadArr<T>(key: string, fallback: T[]): T[] {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return fallback
    const parsed: unknown = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed as T[] : fallback
  } catch { return fallback }
}
// Quota failures used to vanish silently — the user kept typing while their
// drafts/artifacts never persisted. Surface the first failure per session as
// a one-shot window event the provider turns into a toast.
let storageWarned = false
function save(key: string, value: unknown) {
  try { localStorage.setItem(key, JSON.stringify(value)) }
  catch (err) {
    const name = err instanceof DOMException ? err.name : ''
    if (/quota/i.test(name) && !storageWarned && typeof window !== 'undefined') {
      storageWarned = true
      window.dispatchEvent(new CustomEvent('rama:storage-full'))
    }
  }
}

// ---- user-scoped storage (MA report 02 / P0 privacy) ----
// Private workspace data lives under rama.v1.user.<userId>.<resource>.
// App-wide prefs (theme/layout) stay global under rama.prefs — they are
// not private user data. Legacy global atlas.* keys are NEVER auto-
// assigned to whichever account logs in first; they are preserved
// untouched (see migration marker effect below).
function userKey(userId: string | null, resource: string): string | null {
  return userId ? `rama.v1.user.${userId}.${resource}` : null
}


export function AppProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<RamaUser | null>(null)
  const [authReady, setAuthReady] = useState(false)
  const [prefs, setPrefs] = useState<Prefs>(() => load('rama.prefs', DEFAULT_PREFS))
  const [view, setView] = useState<View>('home') // URL is authoritative (RG-I.0)
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null)
  const [threads, setThreads] = useState<ChatThread[]>([])
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [sources, setSources] = useState<Source[]>([])
  const [projects, setProjects] = useState<Project[]>([])
  const [projectLoadState, setProjectLoadState] = useState<AppState['projectLoadState']>('idle')
  const [tasks, setTasks] = useState<Task[]>([])
  const [artifacts, setArtifacts] = useState<Artifact[]>([])
  const [decisions, setDecisions] = useState<Decision[]>([])
  const [risks, setRisks] = useState<Risk[]>([])
  const [milestones, setMilestones] = useState<Milestone[]>([])
  const [streaming, setStreaming] = useState(false)
  const [streamingThreadId, setStreamingThreadId] = useState<string | null>(null)
  const [activeSourceId, setActiveSourceId] = useState<string | null>(null)
  const [previewAttachment, setPreviewAttachment] = useState<MessageAttachment | null>(null)
  const [readerQuote, setReaderQuote] = useState<string | null>(null)
  const [feedbackFor, setFeedbackFor] = useState<ChatMessage | null>(null)
  const [feedbackRatings, setFeedbackRatings] = useState<Record<string, number>>({})
  const [commandOpen, setCommandOpen] = useState(false)
  const [onboardingOpen, setOnboardingOpen] = useState(!load('rama.prefs', DEFAULT_PREFS).onboardingDone)
  const [toast, setToast] = useState<Undo | null>(null)
  const [offline, setOffline] = useState(typeof navigator !== 'undefined' && !navigator.onLine)
  const [failedSends, setFailedSends] = useState<FailedSend[]>([])
  const [retryingFailed, setRetryingFailed] = useState(false)
  const [attachments, setAttachments] = useState<Attachment[]>([])
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [templates, setTemplates] = useState<PromptTemplate[]>([
    { id: 't1', label: 'Executive brief', body: '/brief Summarize the key findings, decisions needed, and risks into a one-page executive brief.' },
    { id: 't2', label: 'Competitor scan', body: '/compare Compare the main competitors across pricing, positioning, and strengths.' }
  ])
  const [branches, setBranches] = useState<Branch[]>([])
  const [editingMessage, setEditingMessage] = useState<EditingMessage | null>(null)
  const [pendingConfirm, setPendingConfirm] = useState<ConfirmRequest | null>(null)
  const [toolSpecs, setToolSpecs] = useState<AppState['toolSpecs']>([])
  const [activeBranch, setActiveBranch] = useState<string | null>(null)
  const [highlights, setHighlights] = useState<Record<string, SourceHighlight[]>>({})
  const [savedInsights, setSavedInsights] = useState<string[]>([])

  const [a9, setA9] = useState<A9State>(() => A9_DEFAULTS)
  const patchA9 = (patch: Partial<A9State>) => setA9((prev) => ({ ...prev, ...patch }))
  const logAudit = (action: string, target: string, severity: AuditEvent['severity'] = 'info') => {
    setA9((prev) => ({ ...prev, auditLog: [{ id: `au${Date.now()}${Math.random().toString(36).slice(2, 6)}`, at: new Date().toISOString(), actor: 'You', action, target, severity }, ...prev.auditLog].slice(0, 200) }))
  }
  const cancelRef = useRef<(() => void) | null>(null)
  const streamEpochRef = useRef(0)
  const projectUpdateEpochRef = useRef<Record<string, number>>({})
  const projectLoadEpochRef = useRef(0)
  const projectUserIdRef = useRef<string | null>(null)
  const finishStreamRef = useRef<(() => void) | null>(null)
  const streamDraftRef = useRef<StreamDraft | null>(null)
  // thread ids whose title the user set manually — the backend `saved`
  // event must never clobber a rename with its auto-generated title
  const manualTitleRef = useRef<Set<string>>(new Set())
  const toastTimer = useRef<number | undefined>(undefined)

  const { theme, dark, sidebarOpen, rightOpen, rightWidth, sidebarWidth,  } = prefs

  useEffect(() => {
    const root = document.documentElement
    root.dataset.theme = prefs.theme
    root.dataset.mode = prefs.dark ? 'dark' : 'light'
    root.dataset.textSize = prefs.textSize
    root.dataset.typeface = prefs.typeface
    root.dataset.motion = prefs.reducedMotion ? 'reduced' : 'full'
    root.dataset.contrast = prefs.highContrast ? 'high' : 'normal'
    root.dataset.font = prefs.dyslexiaFont ? 'dyslexia' : 'default'
    save('rama.prefs', prefs)
  }, [prefs])

  useEffect(() => {
    try {
      for (const key of ['atlas.projects', 'atlas.tasks', 'atlas.decisions', 'atlas.risks', 'atlas.milestones', 'rama.projects', 'rama.tasks', 'rama.decisions', 'rama.risks', 'rama.milestones']) {
        localStorage.removeItem(key)
      }
    } catch { /* localStorage may be unavailable */ }
  }, [])

  // ---- auth bootstrap: session cookie + /api/auth/me ----
  useEffect(() => {
    let alive = true
    setUnauthorizedHandler(() => { if (alive) setUser(null) })
    api.auth.me()
      .then(session => { if (alive) setUser(session.user) })
      .catch(() => { if (alive) setUser(null) })
      .finally(() => { if (alive) setAuthReady(true) })
    return () => { alive = false; setUnauthorizedHandler(null) }
  }, [])

  // ---- per-user UI prefs: hydrate from the account store on login, and
  // persist changes back (debounced) so theme/layout follow the user across
  // devices. Server keys are snake_case; local Prefs are camelCase.
  const prefsLoadedFor = useRef<string | null>(null)
  const prefsDirty = useRef(false)
  useEffect(() => {
    if (!user) { prefsLoadedFor.current = null; prefsDirty.current = false; return }
    if (prefsLoadedFor.current === user.user_id) return
    prefsLoadedFor.current = user.user_id
    prefsDirty.current = false
    accountApi.getPreferences().then(remote => {
      if (prefsLoadedFor.current !== user.user_id) return
      const p = remote as Record<string, unknown>
      setPrefs(prev => ({
        ...prev,
        theme: (p.theme as Prefs['theme']) ?? prev.theme,
        dark: typeof p.dark === 'boolean' ? p.dark : prev.dark,
        sidebarOpen: typeof p.sidebar_open === 'boolean' ? p.sidebar_open : prev.sidebarOpen,
        rightOpen: typeof p.right_open === 'boolean' ? p.right_open : prev.rightOpen,
        rightWidth: typeof p.right_width === 'number' ? p.right_width : prev.rightWidth,
        canvasOpen: typeof p.canvas_open === 'boolean' ? p.canvas_open : prev.canvasOpen,
        sidebarWidth: typeof p.sidebar_width === 'number' ? p.sidebar_width : prev.sidebarWidth,
        textSize: (p.text_size as Prefs['textSize']) ?? prev.textSize,
        typeface: (p.typeface as Prefs['typeface']) ?? prev.typeface,
        reducedMotion: typeof p.reduced_motion === 'boolean' ? p.reduced_motion : prev.reducedMotion,
        highContrast: typeof p.high_contrast === 'boolean' ? p.high_contrast : prev.highContrast,
        dyslexiaFont: typeof p.dyslexia_font === 'boolean' ? p.dyslexia_font : prev.dyslexiaFont,
        onboardingDone: typeof p.onboarding_done === 'boolean' ? p.onboarding_done : prev.onboardingDone,
      }))
    }).catch(() => { /* offline or legacy account — keep local prefs */ })
  }, [user])

  useEffect(() => {
    if (!user || prefsLoadedFor.current !== user.user_id || !prefsDirty.current) return
    const t = setTimeout(() => {
      prefsDirty.current = false
      accountApi.updatePreferences({
        theme: prefs.theme, dark: prefs.dark,
        sidebar_open: prefs.sidebarOpen, right_open: prefs.rightOpen,
        right_width: prefs.rightWidth, canvas_open: prefs.canvasOpen,
        sidebar_width: prefs.sidebarWidth, text_size: prefs.textSize,
        typeface: prefs.typeface, reduced_motion: prefs.reducedMotion,
        high_contrast: prefs.highContrast, dyslexia_font: prefs.dyslexiaFont,
        onboarding_done: prefs.onboardingDone,
      }).catch(() => { /* best-effort sync */ })
    }, 800)
    return () => clearTimeout(t)
  }, [prefs, user])

  // ---- user-namespace hydration (runs once per authenticated identity) ----
  // Declared BEFORE the workspace-load effect: it bumps sessionGenRef, and
  // effects run in declaration order — the loader must capture the gen
  // AFTER this bump or every response is discarded as "stale" (empty sidebar).
  const storeUserRef = useRef<string | null | undefined>(undefined)
  const sessionGenRef = useRef(0)
  // Persistence must wait until the current identity's local namespace has
  // been hydrated; otherwise the first post-login effect can overwrite
  // stored drafts with the initial empty React state.
  const [hydratedUserId, setHydratedUserId] = useState<string | null>(null)
  useEffect(() => {
    if (!authReady) return
    const uid = user?.user_id ?? null
    if (storeUserRef.current === uid) return
    storeUserRef.current = uid
    sessionGenRef.current += 1
    // isolate: drop previous identity's in-memory workspace data first
    setSources([]); setArtifacts([]); setDrafts({}); setHighlights({})
    setSavedInsights([]); setA9(A9_DEFAULTS); setActiveThreadId(null)
    resetSourceRegistry()
    manualTitleRef.current = new Set()
    if (!uid) {
      setHydratedUserId(null)
      return
    }
    const k = (r: string) => `rama.v1.user.${uid}.${r}`
    setSources(loadArr(k('sources'), []))
    setArtifacts(loadArr(k('artifacts'), []))
    setDrafts(load(k('drafts'), {}))
    setTemplates(loadArr(k('templates'), [
      { id: 't1', label: 'Executive brief', body: '/brief Summarize the key findings, decisions needed, and risks into a one-page executive brief.' },
      { id: 't2', label: 'Competitor scan', body: '/compare Compare the main competitors across pricing, positioning, and strengths.' }
    ]))
    setHighlights(load(k('highlights'), {}))
    setSavedInsights(loadArr(k('insights'), []))
    try {
      const raw = localStorage.getItem(k('a9'))
      if (raw) setA9({ ...A9_DEFAULTS, ...(JSON.parse(raw) as Partial<A9State>) })
    } catch { /* corrupted record — keep defaults */ }
    try {
      const t = localStorage.getItem(k('thread'))
      if (t && !t.startsWith('pending:')) setActiveThreadId(normalizeThreadId(t) || null)
    } catch { /* ignore */ }
    setHydratedUserId(uid)
  }, [authReady, user])

  // ---- workspace data load (only once authenticated) ----
  useEffect(() => {
    if (!authReady) return
    const gen = sessionGenRef.current
    const userId = user?.user_id ?? null
    if (projectUserIdRef.current !== userId) {
      projectUserIdRef.current = userId
      projectLoadEpochRef.current += 1
      setProjects([])
      setTasks([])
      setDecisions([])
      setRisks([])
      setMilestones([])
      setProjectLoadState(userId ? 'loading' : 'idle')
    }
    if (!user) return
    conversations.list().then(async (res) => {
      if (gen !== sessionGenRef.current) return // stale identity — drop late response
      if (!res.ok) { showToast('Could not load conversations. Please try again.'); return }
      const rows = res.value
      setThreads(rows)
      // Restore the conversation the user was on before refresh.
      const savedThread = activeThreadId
      if (savedThread && !rows.some(t => t.id === savedThread)) {
        setActiveThreadId(null)
        if (view === 'chat') goView('home')
        return
      }
      if (view === 'chat' && savedThread) {
        const msgs = await conversations.messages(savedThread)
        if (msgs.ok) setMessages(msgs.value)
        else if (msgs.kind === 'not_found' || msgs.kind === 'forbidden') {
          setActiveThreadId(null); setMessages([])
          if (view === 'chat') goView('home')
        } else showToast('Could not restore the saved conversation.')
      }
    }).catch(() => showToast('Could not load conversations.'))
    void knowledgeSources.list().then((res) => {
      if (!res.ok) return // sources arrive via chat streams; list failure keeps prior state
      const rows = res.value
      setSources((prev: Source[]) => mergeSourceRows(prev, rows))
    })
    void refreshProjects()
    // Server-side artifact store is canonical; localStorage remains the
    // offline cache. Merge server rows over local ones by id.
    void api.artifacts.list().then(remote => {
      if (gen !== sessionGenRef.current) return
      setArtifacts((prev: Artifact[]) => {
        const byId = new Map(prev.map(a => [a.id, a]))
        for (const a of remote) byId.set(a.id, a)
        return [...byId.values()].sort((x, y) => Date.parse(y.updatedAt) - Date.parse(x.updatedAt))
      })
    }).catch(() => undefined)
    // Cross-tab sync: artifact events from other tabs trigger a canonical
    // refresh — the event is a hint, the server stays the source of truth.
    const offArtifactEvents = onArtifactEvent(event => {
      if (!event.remote) {
        if (event.type === 'artifact.deleted') {
          setArtifacts((prev: Artifact[]) => prev.filter(a => a.id !== event.artifactId))
        } else if (event.artifact) {
          setArtifacts((prev: Artifact[]) => {
            const byId = new Map(prev.map(a => [a.id, a]))
            byId.set(event.artifact!.id, event.artifact!)
            return [...byId.values()].sort((x, y) => Date.parse(y.updatedAt) - Date.parse(x.updatedAt))
          })
        }
        return
      }
      void api.artifacts.list().then(remote => {
        if (gen !== sessionGenRef.current) return
        setArtifacts((prev: Artifact[]) => {
          const byId = new Map(prev.map(a => [a.id, a]))
          for (const a of remote) byId.set(a.id, a)
          return [...byId.values()].sort((x, y) => Date.parse(y.updatedAt) - Date.parse(x.updatedAt))
        })
      }).catch(() => undefined)
    })
    api.memory.list().then(items => {
      setA9((prev) => {
        const pins = new Set(prev.memories.filter((m: MemoryItem) => m.pinned).map((m: MemoryItem) => m.id))
        const mapped: MemoryItem[] = items.map(item => ({
          id: item.memory_id,
          kind: (item.provenance?.match(/atlas:kind=(\w+)/)?.[1] as MemoryItem['kind']) ?? 'fact',
          text: item.content,
          createdAt: item.created_at ?? new Date().toISOString(),
          pinned: pins.has(item.memory_id)
        }))
        return { ...prev, memories: mapped }
      })
    }).catch(() => { /* v4 memory unavailable — keep local memories */ })
    return () => { window.clearTimeout(toastTimer.current); offArtifactEvents() }
  }, [authReady, user])

  // legacy atlas.* keys are preserved, never auto-assigned (one-time marker)
  useEffect(() => {
    try {
      if (!localStorage.getItem('rama.v1.migration.atlas')) {
        localStorage.setItem('rama.v1.migration.atlas', 'preserved-not-auto-assigned')
      }
    } catch { /* ignore */ }
  }, [])

  useEffect(() => {
    const on = () => setOffline(false), off = () => setOffline(true)
    window.addEventListener('online', on); window.addEventListener('offline', off)
    const onStorageFull = () => showToast('Browser storage is full — some local drafts and artifacts may not be saved on this device.')
    window.addEventListener('rama:storage-full', onStorageFull)
    return () => { window.removeEventListener('online', on); window.removeEventListener('offline', off); window.removeEventListener('rama:storage-full', onStorageFull) }
  }, [])

  const storeUserId = user?.user_id ?? null
  useEffect(() => {
    const k = userKey(storeUserId, 'drafts'); if (k && hydratedUserId === storeUserId && storeUserRef.current === storeUserId) save(k, drafts)
  }, [drafts, storeUserId, hydratedUserId])
  // view intentionally NOT persisted — the URL is authoritative (RG-I.0)
  useEffect(() => {
    const k = userKey(storeUserId, 'thread'); if (k && hydratedUserId === storeUserId && storeUserRef.current === storeUserId) save(k, activeThreadId ?? '')
  }, [activeThreadId, storeUserId, hydratedUserId])
  useEffect(() => {
    const k = userKey(storeUserId, 'artifacts'); if (k && hydratedUserId === storeUserId && storeUserRef.current === storeUserId) save(k, artifacts)
  }, [artifacts, storeUserId, hydratedUserId])
  useEffect(() => {
    const k = userKey(storeUserId, 'sources'); if (k && hydratedUserId === storeUserId && storeUserRef.current === storeUserId) save(k, sources)
  }, [sources, storeUserId, hydratedUserId])
  useEffect(() => {
    const k = userKey(storeUserId, 'highlights'); if (k && hydratedUserId === storeUserId && storeUserRef.current === storeUserId) save(k, highlights)
  }, [highlights, storeUserId, hydratedUserId])
  useEffect(() => {
    const k = userKey(storeUserId, 'insights'); if (k && hydratedUserId === storeUserId && storeUserRef.current === storeUserId) save(k, savedInsights)
  }, [savedInsights, storeUserId, hydratedUserId])
  useEffect(() => {
    const k = userKey(storeUserId, 'templates'); if (k && hydratedUserId === storeUserId && storeUserRef.current === storeUserId) save(k, templates)
  }, [templates, storeUserId, hydratedUserId])
  useEffect(() => {
    const k = userKey(storeUserId, 'a9')
    if (k && hydratedUserId === storeUserId && storeUserRef.current === storeUserId) {
      try { localStorage.setItem(k, JSON.stringify(a9)) } catch { /* full */ }
    }
  }, [a9, storeUserId, hydratedUserId])

  // ---- RG-I.0: URL is the authority for navigable surface state ----
  const routeRef = useRef({ view: 'home' as View, threadId: null as string | null })
  const threadReqRef = useRef(0)
  const apiRef = useRef<AppState | null>(null)
  useEffect(() => { routeRef.current = { view, threadId: activeThreadId } }, [view, activeThreadId])
  const pushUrl = (path: string, replace = false) => {
    try { (replace ? history.replaceState : history.pushState).call(history, null, '', path) } catch { /* non-browser */ }
  }
  const urlThread = (tid: string | null) => tid && !tid.startsWith('pending:') ? tid : null
  const goView = (v: View, opts?: { replace?: boolean; url?: 'auto' | 'none' }) => {
    // Route guard: admin-only surfaces bounce non-admins to Home. Mirrors
    // isSurfaceVisible — only an explicit is_admin === false is blocked;
    // the backend remains the real authorization boundary.
    if (surfaceForView(v).adminOnly && user?.is_admin === false) v = 'home'
    setView(v)
    if (opts?.url !== 'none' && typeof window !== 'undefined') {
      const tid = v === 'chat' ? urlThread(routeRef.current.threadId) : null
      pushUrl(pathForView(v, tid), !!opts?.replace)
    }
    if (window.innerWidth <= 900) setPref('sidebarOpen', false)
  }
  // popstate + initial application: explicit URLs always win over
  // localStorage. Legacy atlas.view migrates once at '/' then is
  // consumed so it can never override an explicit route again.
  useEffect(() => {
    if (!authReady || !user) return
    const apply = () => {
      const api = apiRef.current
      if (!api) return
      const r = parseRoute(window.location.pathname)
      if (!r) { history.replaceState(null, '', '/'); api.setView('home', { replace: true, url: 'none' }); return }
      if (r.invalidThread) {
        history.replaceState(null, '', '/chat')
        api.setView('chat', { replace: true, url: 'none' })
        return
      }
      if (r.view === 'chat' && r.threadId) {
        if (routeRef.current.threadId !== r.threadId) void api.openThread(r.threadId, { replace: true })
        else if (routeRef.current.view !== 'chat') api.setView('chat', { replace: true, url: 'none' })
        return
      }
      api.setView(r.view, { replace: true, url: 'none' })
    }
    apply()
    // one-time legacy migration: only at bare '/', only once
    if (window.location.pathname === '/') {
      try {
        const legacy = localStorage.getItem('atlas.view')
        if (legacy && legacy !== 'home') {
          const v = legacy as View
          if (['home','chat','projects','sources','settings','account','studio','ops','admin','search'].includes(v)) {
            apiRef.current?.setView(v, { replace: true })
          }
        }
        localStorage.removeItem('atlas.view')
      } catch { /* ignore */ }
    }
    window.addEventListener('popstate', apply)
    return () => window.removeEventListener('popstate', apply)
  }, [authReady, user])

  const showToast = (message: string, undo?: () => void) => {
    setToast({ message, undo })
    window.clearTimeout(toastTimer.current)
    toastTimer.current = window.setTimeout(() => setToast(null), undo ? 6000 : 2600)
  }
  const dismissToast = () => { window.clearTimeout(toastTimer.current); setToast(null) }

  const setPref = <K extends keyof Prefs>(key: K, value: Prefs[K]) => {
    prefsDirty.current = true
    setPrefs((p: any) => ({ ...p, [key]: value }))
  }

  const refreshProjects = async () => {
    const requestId = ++projectLoadEpochRef.current
    setProjectLoadState('loading')
    try {
      const rows = await api.projects.list()
      const details = []
      for (const row of rows) details.push(await api.projects.get(row.id))
      if (projectLoadEpochRef.current !== requestId) return false
      setProjects(details.map(detail => detail.project))
      setTasks(details.flatMap(detail => detail.tasks))
      setDecisions(details.flatMap(detail => detail.decisions))
      setRisks(details.flatMap(detail => detail.risks))
      setMilestones(details.flatMap(detail => detail.milestones))
      setProjectLoadState('ready')
      return true
    } catch (error: any) {
      if (projectLoadEpochRef.current !== requestId) return false
      const status = error?.status
      if (status === 404) {
        setProjectLoadState('unavailable')
        showToast('The Projects feature is not enabled in this environment.')
      } else {
        setProjectLoadState('error')
        if (status === 401) showToast('Sign in again to restore your projects.')
        else showToast('Could not load projects from the backend. Your saved view is unchanged.')
      }
      return false
    }
  }

  // Swap a `pending:<title>` placeholder thread for the real conversation id
  // once the backend emits the `saved` SSE event.
  const adoptSavedThread = (pendingId: string, conversationId: string, title?: string) => {
    setThreads((prev: any) => prev.map((t: any) => t.id === pendingId
      ? { ...t, id: conversationId,
          // backend title wins only when the user hasn't renamed manually;
          // a mid-stream rename must survive the `saved` reconciliation
          title: manualTitleRef.current.has(pendingId)
            ? (t.title || title || 'Untitled conversation')
            : ((title && title !== 'New chat') ? title : t.title) || t.title || 'Untitled conversation',
          updatedAt: new Date().toISOString() }
      : t))
    if (manualTitleRef.current.delete(pendingId)) manualTitleRef.current.add(conversationId)
    setActiveThreadId((prev: any) => prev === pendingId ? conversationId : prev)
    setStreamingThreadId((prev: any) => prev === pendingId ? conversationId : prev)
    setMessages((prev: any) => prev.map((m: any) => m.threadId === pendingId ? { ...m, threadId: conversationId } : m))
    setDrafts((prev: any) => {
      if (!(pendingId in prev)) return prev
      const next = { ...prev, [conversationId]: prev[pendingId] }
      delete next[pendingId]
      return next
    })
    pushUrl(pathForView('chat', conversationId), true)
  }

  const runSend = async (threadId: string, body: string, display = true,
                        requestOptions: ChatRequestOptions = {}) => {
    // First question becomes the conversation title unless the user
    // already renamed the thread — backend `saved` may override later.
    setThreads((prev: any) => prev.map((t: any) =>
      t.id === threadId && (!t.title || t.title === 'New chat')
        ? { ...t, title: body.trim().slice(0, 200) || t.title } : t))
    const userMsg = await api.chat.sendMessage(threadId, body, requestOptions.attachments)
    if (display) setMessages((prev: any) => {
      // retry path: the user bubble may already be on screen from the
      // failed attempt — never render the same turn twice
      const last = prev[prev.length - 1]
      if (last?.role === 'user' && last.threadId === threadId && last.content === body) return prev
      return [...prev, userMsg]
    })
    setStreaming(true)
    setStreamingThreadId(threadId)
    const epoch = ++streamEpochRef.current
    const live = () => streamEpochRef.current === epoch
    streamDraftRef.current?.dispose()
    const draft = new StreamDraft(setMessages, live)
    streamDraftRef.current = draft
    if (display) setMessages((prev: any) => [...prev, {
      id: STREAMING_ID, clientKey: crypto.randomUUID(), threadId,
      role: 'assistant', content: '', createdAt: new Date().toISOString(),
      status: 'streaming', activity: createActivityGroup() }])
    await new Promise<void>((resolve, reject) => {
      finishStreamRef.current = resolve
      try {
        void Promise.resolve(api.chat.streamAnswer(
          threadId,
          body,
          {
            onToken: (token: string) => draft.onToken(token),
            onReplace: (text: string) => draft.onReplace(text),
            onActivity: (event: unknown) => draft.onActivity(event),
            onSources: (rows: Source[]) => {
              setSources((prev: Source[]) => mergeSourceRows(prev, rows))
              draft.setActivity(`Reading ${rows.length} source${rows.length === 1 ? '' : 's'}…`)
            },
            onPlan: () => draft.setActivity('Planning the answer…'),
            onRichUpdate: (blocks: ContentBlock[]) => draft.onRichUpdate(blocks),
            onSaved: (info: { conversationId: string; title?: string }) => {
              if (threadId.startsWith('pending:') && info.conversationId !== threadId) {
                adoptSavedThread(threadId, info.conversationId, info.title)
              } else {
                // Server list refresh must not clobber the first-question
                // title with a stale "New chat" — keep the local title when
                // the server hasn't generated a better one yet.
                void conversations.list().then((res) => {
                  if (!res.ok) return
                  setThreads((prev: any) => res.value.map((t: any) => {
                    const local = prev.find((x: any) => x.id === t.id)
                    return (!t.title || t.title === 'New chat') && local?.title && local.title !== 'New chat'
                      ? { ...t, title: local.title } : t
                  }))
                })
              }
            },
            onDone: (final: ChatMessage) => {
              if (!live()) return
              draft.finish(final, threadId)
              setStreaming(false)
              setStreamingThreadId(null)
              cancelRef.current = null
              if (streamDraftRef.current === draft) streamDraftRef.current = null
              finishStreamRef.current = null
              resolve()
            },
            onError: (message: string) => {
              if (!live()) return
              draft.onActivity({ type: 'error' })
              setMessages((prev: any) => prev.map((m: any) => m.id === STREAMING_ID
                ? { ...m, status: 'error' as const, content: m.content || message }
                : m))
            }
          }, requestOptions
        )).then((fn: any) => { cancelRef.current = fn })
          // streamAnswer can reject before returning the cancel fn
          // (e.g. CSRF fetch fails) — mark the draft and settle the send
          // instead of hanging in `streaming` forever
          .catch((err: unknown) => {
            draft.onActivity({ type: 'error' })
            draft.dispose()
            if (streamDraftRef.current === draft) streamDraftRef.current = null
            setStreaming(false)
            setStreamingThreadId(null)
            setMessages((prev: any) => prev.map((m: any) => m.id === STREAMING_ID
              ? { ...m, status: 'error' as const,
                  content: m.content || (err instanceof Error ? err.message : 'Stream failed') }
              : m))
            finishStreamRef.current = null
            reject(err)
          })
      } catch (error) {
        draft.onActivity({ type: 'error' })
        draft.dispose()
        if (streamDraftRef.current === draft) streamDraftRef.current = null
        setStreaming(false)
        setStreamingThreadId(null)
        cancelRef.current = null
        finishStreamRef.current = null
        reject(error)
      }
    })
  }

  const value = useMemo<Omit<AppState, keyof typeof storeApi>>(() => ({
    user, authReady,
    ...createSessionActions({ goView, setUser, setAuthReady, setThreads, setMessages, setActiveThreadId }),
    view, theme, dark, prefs, sidebarOpen, rightOpen, rightWidth, sidebarWidth, 
    activeThreadId, threads, messages, sources, projects, projectLoadState, tasks, artifacts, decisions, risks, milestones,
    streaming, streamingThreadId, activeSourceId, previewAttachment, readerQuote, feedbackFor, feedbackRatings, commandOpen, onboardingOpen, toast, offline,
    failedSends, retryingFailed, attachments, drafts, templates, branches, activeBranch, highlights, savedInsights,
    editingMessage, pendingConfirm, toolSpecs, ...a9,
    setView: goView,
    setTheme: (t: any) => setPref('theme', t),
    toggleDark: () => setPref('dark', !prefs.dark),
    setSidebar: (open: any) => setPref('sidebarOpen', open),
    setRight: (open: any) => setPref('rightOpen', open),
    setRightWidth: width => setPref('rightWidth', width),
    setPref,
    openAttachmentPreview(attachment: MessageAttachment) {
      setPreviewAttachment(attachment)
      setPref('rightOpen', false)
    },
    closeAttachmentPreview() { setPreviewAttachment(null) },
    toggleActivity(messageId: string) {
      setMessages((prev: ChatMessage[]) => prev.map(message =>
        message.id === messageId && message.activity
          ? { ...message, activity: reduceActivityGroup(message.activity, { type: 'toggle' }) }
          : message))
    },
    ...createThreadActions({ threads, messages, activeThreadId, setThreads, setMessages, setActiveThreadId, setBranches, setActiveBranch, setDrafts, setFailedSends, setPref, goView, setView: goView, showToast, threadReqRef, streaming, streamingThreadId, pushUrl }),
    async send(text, projectId, requestOptions = {}) {
      const body = text.trim()
      if (!body || streaming) return false
      let threadId = requestOptions.forceNew ? null : activeThreadId
      try {
        if (!threadId) {
          const created = await api.chat.createThread(body.slice(0, 200))
          const linked = projectId ? await api.chat.updateThread(created.id, { projectId }) : created
          setThreads((prev: any) => [linked, ...prev.filter((x: any) => x.id !== linked.id)]); setActiveThreadId(linked.id); goView('chat'); setMessages([])
          setDrafts((prev: any) => {
            const pendingDraft = prev.new ?? body
            const next = { ...prev, [linked.id]: pendingDraft }
            delete next.new
            return next
          })
          threadId = linked.id
        } else if (projectId !== undefined) {
          const updated = await api.chat.updateThread(threadId, { projectId: projectId || undefined })
          setThreads((prev: any) => prev.map((thread: any) => thread.id === threadId ? { ...thread, ...updated } : thread))
        }
        if (!threadId) throw new Error('conversation could not be created')
        if (offline) throw new Error('offline')
        const sendThreadId = threadId
        await runSend(sendThreadId, body, true, { ...requestOptions,
          projectId })
        setDrafts((prev: any) => ({ ...prev, [sendThreadId]: '' }))
        return true
      } catch {
        setFailedSends((prev: any) => prev.some((item: any) => item.threadId === threadId && item.body === body) ? prev : [...prev, { threadId, body, projectId, requestOptions }])
        showToast('Message not sent. Your draft is saved; retry when the connection is available.')
        return false
      }
    },
    async retryFailed() {
      if (failedSends.length === 0 || offline || streaming) return
      const pending = [...failedSends]
      setFailedSends([])
      setRetryingFailed(true)
      try {
        for (const item of pending) {
        try {
          let targetThreadId = item.threadId
          let showInCurrent = targetThreadId !== null && activeThreadId === targetThreadId
          if (!targetThreadId) {
            const created = await api.chat.createThread(item.body.slice(0, 200))
            const linked = item.projectId ? await api.chat.updateThread(created.id, { projectId: item.projectId }) : created
            targetThreadId = linked.id
            showInCurrent = true
            setThreads((prev: any) => [linked, ...prev.filter((x: any) => x.id !== linked.id)])
            setActiveThreadId(linked.id)
            goView('chat')
            setMessages([])
            setDrafts((prev: any) => ({ ...prev, [linked.id]: item.body }))
          }
          await runSend(targetThreadId, item.body, showInCurrent,
            { ...item.requestOptions, projectId: item.projectId })
        } catch {
          setFailedSends((prev: any) => [...prev, item])
          showToast('A message could not be retried. It remains queued.')
        }
        }
      } finally {
        setRetryingFailed(false)
      }
    },
    stop() {
      const threadId = streamingThreadId
      streamEpochRef.current += 1
      cancelRef.current?.(); cancelRef.current = null
      const draft = streamDraftRef.current
      streamDraftRef.current = null
      const partial = draft?.content ?? ''
      draft?.dispose()
      setStreaming(false); setStreamingThreadId(null)
      // `incomplete` drives the "response stopped" banner — the partial is
      // kept for this session only (the backend never persisted it)
      setMessages((prev: any) => prev.map((m: any) => m.id === STREAMING_ID
        ? { ...m, id: `stopped-${Date.now()}`, status: 'complete', incomplete: true } : m))
      if (threadId) void api.chat.commitStoppedMessage(threadId, partial).catch(() => undefined)
      finishStreamRef.current?.(); finishStreamRef.current = null
      showToast('Generation stopped · partial response kept for this session')
    },
    async regenerate(messageId?: string) {
      if (!activeThreadId || streaming) return
      // Persisted regeneration (Grace Mini 2): re-issues the question that
      // produced the target assistant message; the backend appends a sibling
      // under the same user turn and reuses the recorded effective scope.
      // After `saved`, the conversation reloads so both branch variants and
      // their per-message context are visible (persisted-state reconciliation).
      const target = messageId
        ? messages.find((m: any) => m.serverId === messageId)
        : [...messages].reverse().find((m: any) => m.role === 'assistant')
      const question = (target as any)?.question
        ?? [...messages].reverse().find((m: any) => m.role === 'user')?.content
      if (!question) { showToast('Nothing to regenerate yet.'); return }
      const targetId = activeThreadId
      setStreaming(true); setStreamingThreadId(targetId)
      streamDraftRef.current?.dispose()
      const epoch = ++streamEpochRef.current
      const live = () => streamEpochRef.current === epoch
      const draft = new StreamDraft(setMessages, live)
      streamDraftRef.current = draft
      // void the old response: the regenerated answer replaces it in place
      // rather than appending a sibling beneath it
      const voided = new Set<string>()
      if (messageId) voided.add(messageId)
      else {
        const lastA = [...messages].reverse().find((m: any) => m.role === 'assistant')
        if (lastA) voided.add((lastA as any).serverId ?? (lastA as any).id)
      }
      setMessages((prev: any) => [...prev.filter((m: any) => !voided.has(m.serverId ?? m.id)), {
        id: STREAMING_ID, clientKey: crypto.randomUUID(), threadId: targetId,
        role: 'assistant', content: '', createdAt: new Date().toISOString(),
        status: 'streaming', activity: createActivityGroup() }])
      const reload = () => {
        void conversations.messages(targetId).then((res) => {
          if (res.ok && activeThreadId === targetId) setMessages(res.value)
        })
      }
      const endStream = () => {
        setStreaming(false); setStreamingThreadId(null); cancelRef.current = null
        if (streamDraftRef.current === draft) streamDraftRef.current = null
      }
      try {
        const cancel = await api.chat.regenerate(targetId, question, {
          onToken: (token: string) => draft.onToken(token),
          onReplace: (text: string) => draft.onReplace(text),
          onActivity: (event: unknown) => draft.onActivity(event),
          onSources: (rows: Source[]) => {
            setSources((prev: Source[]) => mergeSourceRows(prev, rows))
            draft.setActivity(`Reading ${rows.length} source${rows.length === 1 ? '' : 's'}…`)
          },
          onPlan: () => draft.setActivity('Planning the answer…'),
          onRichUpdate: (blocks: ContentBlock[]) => draft.onRichUpdate(blocks),
          onSaved: () => { reload() },
          onDone: (final: ChatMessage) => {
            if (!live()) return
            draft.finish({ ...final, context: final.context ?? (target as any)?.context }, targetId)
            endStream()
          },
          onError: (message: string) => {
            if (!live()) return
            draft.onActivity({ type: 'error' })
            setMessages((prev: any) => prev.map((m: any) => m.id === STREAMING_ID
              ? { ...m, status: 'error' as const, content: m.content || message } : m))
            endStream()
          }
        }, (target as any)?.serverId)
        cancelRef.current = cancel
      } catch {
        draft.dispose()
        endStream()
        setMessages((prev: any) => prev.filter((m: any) => m.id !== STREAMING_ID))
        showToast('Regenerate is not available for this conversation.')
      }
    },
    startEdit(m: ChatMessage) {
      if (m.role !== 'user') return
      // editing an old user message = new prompt, not a revision:
      // prefill the composer; the send lands as a normal new message
      setEditingMessage(null)
      const tid = m.threadId || activeThreadId
      if (tid) {
        setActiveThreadId(tid)
        setDrafts((prev: any) => ({ ...prev, [tid]: m.content }))
      }
      setView('chat')
    },
    cancelEdit() {
      setEditingMessage(null)
      if (activeThreadId) setDrafts((prev: any) => ({ ...prev, [activeThreadId]: '' }))
    },
    async switchBranch(tipId: string) {
      if (!activeThreadId) return
      try {
        await api.chat.updateThread(activeThreadId, { activeLeafId: tipId } as Partial<ChatThread>)
        const res = await conversations.messages(activeThreadId)
        if (res.ok) setMessages(res.value)
        else showToast('Could not switch branches.')
      } catch { showToast('Could not switch branches.') }
    },
    async branchFrom(messageId: string) {
      // Persisted "branch from here": make this message the active leaf so
      // the NEXT send continues from it; prior descendants stay on their
      // own branch (turn-tree, nothing is deleted).
      if (!activeThreadId || !messageId) return
      try {
        await api.chat.updateThread(activeThreadId, { activeLeafId: messageId } as Partial<ChatThread>)
        const res = await conversations.messages(activeThreadId)
        if (res.ok) setMessages(res.value)
        showToast('New messages will continue from this point.')
      } catch { showToast('Could not create a branch here.') }
    },
    async branchIntoNewChat(messageId: string) {
      // Fork the conversation at this message into a brand-new chat via the
      // v3 branch endpoint, then navigate to it.
      if (!activeThreadId || !messageId) { showToast('This message is not synced yet.'); return }
      const res = await conversations.branch(activeThreadId, messageId)
      if (!res.ok) { showToast('Could not branch into a new chat.'); return }
      void conversations.list().then(r => { if (r.ok) setThreads(r.value) })
      await apiRef.current?.openThread(res.value)
      showToast('Branched into a new chat.')
    },
    requestConfirm(req: ConfirmRequest) { setPendingConfirm(req) },
    resolveConfirm(approved: boolean) {
      const req = pendingConfirm
      setPendingConfirm(null)
      if (approved && req) void Promise.resolve(req.run()).catch(() => showToast('The action could not be completed.'))
    },
    // Grace Mini 2 item 7 — typed tool-call loop v1. Read tools run inline;
    // write/external tools pause on an Approve/Reject card. Cards are
    // session-ephemeral (v1 limitation, documented); the pending action and
    // its decision are audited server-side.
    async runTool(tool: string, args: Record<string, unknown> | null) {
      const threadId = activeThreadId ?? `pending-${Date.now()}`
      const cardId = `tool-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`
      const card: ChatMessage = {
        id: cardId, clientKey: cardId, threadId,
        role: 'system', content: '', createdAt: new Date().toISOString(),
        status: 'complete',
        tool: { name: tool, args: args ?? {}, status: 'running' },
      }
      setMessages((prev: any) => [...prev, card])
      const patch = (p: Partial<NonNullable<ChatMessage['tool']>>) =>
        setMessages((prev: any) => prev.map((m: any) =>
          m.id === cardId ? { ...m, tool: { ...m.tool, ...p } } : m))
      try {
        const res = await api.chat.callTool(tool, args, activeThreadId ?? undefined)
        if (res.status === 'pending_approval') {
          patch({ status: 'pending_approval', pendingId: String(res.pending_id),
                  description: String(res.description ?? ''), risk: String(res.risk ?? '') })
        } else {
          patch({ status: 'completed', result: res.result as Record<string, unknown> })
        }
      } catch (e: any) {
        patch({ status: 'error' })
        setMessages((prev: any) => prev.map((m: any) =>
          m.id === cardId ? { ...m, content: e?.message ?? 'Tool call failed.' } : m))
      }
    },
    async decideTool(messageId: string, decision: 'approve' | 'deny') {
      const msg = messages.find((m: any) => m.id === messageId)
      const pendingId = msg?.tool?.pendingId
      if (!pendingId) return
      const patch = (p: Partial<NonNullable<ChatMessage['tool']>>) =>
        setMessages((prev: any) => prev.map((m: any) =>
          m.id === messageId ? { ...m, tool: { ...m.tool, ...p } } : m))
      patch({ status: 'running' })
      try {
        const res = await api.chat.decideTool(pendingId, decision)
        if (res.status === 'denied') {
          patch({ status: 'denied' })
        } else {
          patch({ status: 'completed', result: res.result as Record<string, unknown> })
        }
      } catch {
        patch({ status: 'error' })
      }
    },
    ...createUiActions({ showToast, dismissToast, refreshProjects, logAudit, setActiveSourceId, setReaderQuote, setFeedbackFor, setFeedbackRatings, setOnboardingOpen, setCommandOpen, setPref, setDrafts, setProjects, setTasks, setSources, sources }),
    ...createWorkspaceActions({ attachments, templates, branches, activeBranch, activeThreadId, messages, threads, sources, projects, setAttachments, setTemplates, setBranches, setActiveBranch, setMessages, setHighlights, setSavedInsights, setSources, setThreads, setArtifacts, artifacts, manualTitleRef, showToast }),
    ...createArtifactActions({ artifacts, threads, activeThreadId, setArtifacts, showToast }),
    ...createProjectActions({ projects, tasks, decisions, risks, milestones, setProjects, setTasks, setDecisions, setRisks, setMilestones, showToast, projectUpdateEpochRef }),
  }), [view, prefs, activeThreadId, threads, messages, sources, projects, projectLoadState, tasks, artifacts, decisions, risks, milestones,
      streaming, streamingThreadId, activeSourceId, previewAttachment, readerQuote, feedbackFor, feedbackRatings, commandOpen, onboardingOpen, toast, offline, failedSends, retryingFailed, pendingConfirm,
      attachments, drafts, templates, branches, activeBranch, highlights, savedInsights, a9, user, authReady])

  
  // ----- Atlas 9 actions -----
  const storeApi = createA9Actions({ a9, setA9, setTasks, setArtifacts, threads, sources, artifacts, tasks, risks, decisions, highlights, showToast, logAudit })

  const mergedValue = { ...value, ...storeApi } as AppState
  apiRef.current = mergedValue
  storeBus.snapshot = mergedValue

  // Selector subscriptions: notify after every commit; consumers whose
  // selected slice is unchanged bail out via isEqual/shallow compare.
  useEffect(() => {
    storeBus.snapshot = mergedValue
    for (const l of storeBus.listeners) l()
  })

return <Ctx.Provider value={mergedValue}>{children}</Ctx.Provider>
}

/**
 * Selector subscription — re-renders only when the selected slice changes
 * (shallow-compared by default). Prefer over useApp() in components that
 * read a narrow slice of state.
 */
export function useAppSelector<T>(
  selector: (s: AppState) => T,
  isEqual: (a: T, b: T) => boolean = Object.is,
): T {
  return useSyncExternalStoreWithSelector(storeSubscribe, storeSnapshot, storeSnapshot, selector, isEqual)
}

function shallowEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true
  if (typeof a !== 'object' || a === null || typeof b !== 'object' || b === null) return false
  const ka = Object.keys(a as object), kb = Object.keys(b as object)
  return ka.length === kb.length && ka.every(k => Object.is((a as never)[k], (b as never)[k]))
}

/** Multi-field state slice with shallow equality — one subscription per component. */
export function useAppState<T extends object>(pick: (s: AppState) => T): T {
  return useSyncExternalStoreWithSelector(storeSubscribe, storeSnapshot, storeSnapshot, pick, shallowEqual)
}

/** Latest actions without subscribing — safe in event handlers and effects. */
export function useAppActions(): AppState {
  return actionsFacade
}

export function useApp() {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useApp must be used inside AppProvider')
  return ctx
}
