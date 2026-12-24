export type View = 'home' | 'chat' | 'projects' | 'files' | 'sources' | 'research' | 'missions' | 'workflows' | 'activity' | 'shelf' | 'artifacts' | 'compute' | 'engineering' | 'settings' | 'account' | 'studio' | 'ops' | 'admin' | 'eval' | 'models' | 'pastetome' | 'presentations' | 'let-the-self-be-reminded' | 'repository-hub'
export type Role = 'user' | 'assistant' | 'system'
export type MessageStatus = 'complete' | 'streaming' | 'error'
export type ThemeName = 'paris' | 'graphite' | 'midnight' | 'blue'

export interface RichBlock {
  block_id: string
  type: string
  schema_version?: string
  state: 'streaming' | 'complete' | 'error'
  text: string
  data?: Record<string, unknown>
  provenance?: Record<string, unknown>
  truncated?: boolean
}

export interface MessageContext {
  scope?: {
    mode?: 'all' | 'selected' | 'project' | 'none'
    collection_ids?: string[]
    collection_count?: number
    project_id?: string | null
  }
  request?: {
    use_knowledge?: boolean
    depth?: string
    response_format?: string
    comprehensive?: boolean
    image_path?: 'native' | 'helper' | 'preview' | 'unsupported_too_many' | null
    image_source?: string | null
  }
  history_turns?: number
  memory_items?: number
  attachments?: { count?: number; names?: string[]; chars?: number }
  retrieval?: Record<string, unknown>
  regenerated_from?: string | null
  supersedes_message_id?: string | null
}

export interface GuardFinding {
  kind: string
  severity: 'low' | 'medium' | 'high'
  source: string
  excerpt?: string
}

export interface GuardReport {
  findings?: GuardFinding[]
  scanned?: number
  flagged?: number
  max_severity?: 'low' | 'medium' | 'high' | null
}

export interface BranchOption {
  messageId: string
  tipId: string
  index: number
  total: number
}

export interface ChatActivityDiff {
  added?: number
  removed?: number
  changed?: number
}

export interface ChatActivityItem {
  id: string
  kind: 'thinking' | 'tool' | 'status'
  label: string
  summary?: string
  status: 'running' | 'complete' | 'error'
  details?: string
  diff?: ChatActivityDiff
  startedAt?: number
  completedAt?: number
  durationMs?: number
}

export interface ChatActivityGroup {
  order: string[]
  itemsById: Record<string, ChatActivityItem>
  expanded: boolean
  userToggled: boolean
  finalSeen: boolean
  status: 'running' | 'complete' | 'error'
}

export interface ChatMessage {
  id: string
  clientKey?: string
  threadId: string
  role: Role
  content: string
  blocks?: RichBlock[]
  createdAt: string
  status: MessageStatus
  incomplete?: boolean
  /** Transient status line while streaming ("Reading 3 sources…"). */
  streamNote?: string
  /** In-memory activity for the active/completed stream; never persisted as chat history. */
  activity?: ChatActivityGroup
  citations?: Citation[]
  /** All retrieved source records (not just cited ones) — numbered cards. */
  sources?: Source[]
  groundingStatus?: string
  citationTrailAdded?: boolean
  /** Sydney advisory: citation validation report. */
  citationReport?: Record<string, unknown>
  /** Sydney advisory: cross-source disagreement candidates. */
  conflicts?: { a?: string; b?: string; source_a?: string; source_b?: string;
    signal?: string; note?: string; kind?: string }[]
  branches?: string[]
  branchOptions?: BranchOption[]
  attachments?: MessageAttachment[]
  serverId?: string
  model?: string
  question?: string
  context?: MessageContext
  guard?: GuardReport
  lineage?: { regenerated_from?: string; supersedes_message_id?: string }
  followUps?: string[]
  telemetry?: ChatTelemetry
  assessment?: { evaluation?: Record<string, unknown>; grounding?: Record<string, unknown> }
  tool?: {
    name: string
    args?: Record<string, unknown>
    risk?: string
    status: 'running' | 'pending_approval' | 'completed' | 'denied' | 'error'
    pendingId?: string
    result?: Record<string, unknown>
    description?: string
  }
}

export interface ChatTelemetry {
  engine?: string
  model?: string
  stop_reason?: string
  retrieval?: string
  records?: number
  ttft_ms?: number
  tok_s?: number
  est_prompt_tokens?: number
  est_output_tokens?: number
  stage_ms?: Record<string, number>
}

export interface Citation {
  id: string
  sourceId: string
  title: string
  publisher?: string
  url?: string
  quote?: string
  page?: number
  confidence: 'direct' | 'paraphrased' | 'indirect'
}

export interface Source {
  id: string
  projectId?: string
  title: string
  publisher?: string
  url?: string
  type: 'web' | 'pdf' | 'doc' | 'note'
  date?: string
  reliability: 'high' | 'medium' | 'low'
  excerpt: string
  content?: string
  annotations: SourceAnnotation[]
}

export interface SourceAnnotation {
  id: string
  quote: string
  note: string
  tag: 'key-claim' | 'contradiction' | 'action' | 'quote' | 'question'
  createdAt: string
}

export interface SourceHighlight {
  id: string
  text: string
  color: 'amber' | 'rose' | 'sky' | 'moss' | 'violet'
  note?: string
  createdAt: string
}

export interface ChatThread {
  id: string
  title: string
  projectId?: string
  pinned: boolean
  archived: boolean
  updatedAt: string
  preview: string
}

export interface Project {
  id: string
  name: string
  description: string
  updatedAt: string
  threadCount: number
  objective?: string
  status?: 'planning' | 'active' | 'review' | 'done'
  keyQuestions?: string[]
  nextMilestone?: string
}

export interface Task {
  id: string
  title: string
  projectId?: string
  threadId?: string
  status: 'todo' | 'doing' | 'done'
  dueDate?: string
  owner?: string
}

export interface Decision {
  id: string
  projectId?: string
  title: string
  rationale: string
  owner?: string
  status: 'open' | 'decided'
  evidence?: string
  createdAt: string
}

export interface Risk {
  id: string
  projectId?: string
  title: string
  severity: 'low' | 'medium' | 'high'
  likelihood: 'low' | 'medium' | 'high'
  mitigation?: string
  owner?: string
}

export interface Milestone {
  id: string
  projectId?: string
  title: string
  date?: string
  done: boolean
}

export interface Artifact {
  id: string
  threadId?: string
  messageId?: string
  projectId?: string
  title: string
  kind: 'brief' | 'table' | 'checklist' | 'timeline' | 'chart' | 'document' | 'diagram' | 'image' | 'dataset' | 'export'
  content: string
  // typed block artifacts: { blockId, lang, code } captured from a rich fence
  spec?: Record<string, unknown>
  updatedAt: string
  versions?: { content: string; savedAt: string; label?: string }[]
  archived?: boolean
  /** Lifecycle for in-flight generation jobs — absent means ready. */
  status?: 'generating' | 'ready' | 'failed'
}

export interface ActivityItem {
  id: string
  kind: 'chat' | 'upload' | 'source' | 'task' | 'artifact'
  title: string
  detail: string
  timestamp: string
}

export interface UsageStats {
  chatsThisWeek: number
  sourcesConsulted: number
  filesProcessed: number
  savedInsights: number
}

export interface Attachment {
  id: string
  name: string
  kind: 'file' | 'image' | 'link' | 'audio'
  size?: string
  byteSize?: number
  mediaType?: string
  url?: string
  text?: string
  status?: 'reading' | 'ready' | 'unsupported' | 'failed'
  note?: string
  routePlan?: AttachmentRoutePlan
  routePending?: boolean
  originalStatus?: 'saving' | 'saved' | 'failed'
  storedAttachment?: MessageAttachment
  intakeSourceId?: string
  intakeSnapshotId?: string
  intakeCaptured?: boolean
  artifactId?: string
}

export interface AttachmentRoutePlan {
  plan_id: string
  filename: string
  media_type: string
  size_bytes: number
  modality: 'image' | 'audio' | 'video' | 'document' | 'unknown'
  status: 'ready' | 'degraded' | 'blocked'
  label: string
  steps: Array<{ stage: string; engine: string; reason: string }>
  reasons: string[]
  alternatives: string[]
  max_bytes: number
}

export interface MessageAttachment {
  id: string
  name: string
  media_type: string
  size: number
  sha256?: string
  uploaded_at?: number
  conversation_ids?: string[]
}

export interface PromptTemplate {
  id: string
  label: string
  body: string
}

export interface Branch {
  id: string
  label: string
  messages: ChatMessage[]
}

export interface Prefs {
  theme: ThemeName
  dark: boolean
  sidebarOpen: boolean
  rightOpen: boolean
  rightWidth: number
  canvasOpen: boolean
  sidebarWidth: number
  textSize: 's' | 'm' | 'l'
  typeface: 'sans' | 'serif' | 'system'
  reducedMotion: boolean
  highContrast: boolean
  dyslexiaFont: boolean
  onboardingDone: boolean
  ttsEngine: 'kokoro' | 'piper' | 'macos' | 'espeak'
  ttsFallback: 'none' | 'kokoro' | 'piper' | 'macos' | 'espeak'
  ttsVoice: string
}

// ================= Atlas 9 module types =================
export interface Workflow { id: string; name: string; trigger: 'on-message' | 'on-source' | 'on-artifact' | 'manual'; condition: string; action: 'notify' | 'create-task' | 'tag' | 'export'; payload: string; enabled: boolean; runs: number; lastRun?: string }
export interface Monitor { id: string; name: string; target: string; metric: 'reliability' | 'freshness' | 'activity' | 'errors'; threshold: number; status: 'ok' | 'warning' | 'critical'; lastCheck: string }
export interface AgentRun { id: string; name: string; goal: string; status: 'queued' | 'running' | 'done' | 'failed'; steps: { label: string; status: 'done' | 'running' | 'pending' }[]; startedAt: string; finishedAt?: string }
export interface EvalCase { id: string; name: string; prompt: string; expected: string; score: number; model: string; ranAt: string }
export interface ModelEntry { id: string; name: string; provider: string; context: number; costPer1k: number; speed: 'fast' | 'balanced' | 'deep'; enabled: boolean }
export interface MemoryItem { id: string; kind: 'fact' | 'preference' | 'decision' | 'context'; text: string; createdAt: string; pinned: boolean }
export interface Mission { id: string; title: string; objective: string; status: 'active' | 'paused' | 'complete'; progress: number; steps: { label: string; done: boolean }[]; createdAt: string }
export interface ReportDef { id: string; title: string; kind: 'usage' | 'research' | 'delivery' | 'risk'; schedule: 'manual' | 'daily' | 'weekly'; lastGenerated?: string }
export interface AuditEvent { id: string; at: string; actor: string; action: string; target: string; severity: 'info' | 'notice' | 'alert' }
export interface Integration { id: string; name: string; category: string; connected: boolean; description: string }
export interface Plugin { id: string; name: string; version: string; enabled: boolean; description: string }
export interface Tag { id: string; label: string; color: string; targets: string[] }
export interface Claim { id: string; text: string; sourceId?: string; quote?: string; confidence: 'verified' | 'supported' | 'weak' | 'unverified'; createdAt: string }
