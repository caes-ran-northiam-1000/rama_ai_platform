/**
 * Composer constants — all magic numbers and thresholds in one place.
 */

// ---- Attachment limits ----
export const MAX_TEXT_ATTACHMENT_SIZE = 1024 * 1024 // 1 MB
export const MAX_ATTACHMENT_TEXT_LENGTH = 20000
export const MAX_ATTACHMENT_CHIP_WIDTH = 220

// ---- UI limits ----
export const MAX_COMPOSER_HEIGHT = 240
export const MAX_VOICE_TRANSCRIPT_HEIGHT = 140
export const MAX_MENU_OPTIONS = 8
export const MAX_MENTION_OPTIONS = 7

// ---- Token estimation ----
export const CHARS_PER_TOKEN = 4
export const ATTACHMENT_TOKEN_ESTIMATE = 1200
export const TOKEN_WARNING_THRESHOLD = 15000
// Counter stays hidden below this so short messages stay clean.
export const TOKEN_COUNTER_MIN = 4000
// Model context window used by the composer context meter.
export const CONTEXT_WINDOW_TOKENS = 200_000

// ---- Debounce / timing ----
export const DRAFT_DEBOUNCE_MS = 400
export const AUTOCOMPLETE_DEBOUNCE_MS = 150
export const TOOL_COOLDOWN_MS = 1000

// ---- Context persistence ----
export const CTX_STORAGE_KEY = 'rama.composer.ctx'
export const CTX_MAX_THREADS = 50

// ---- Slash commands ----
export const SLASH_COMMANDS = ['summarize', 'compare', 'actions', 'brief', 'risks', 'timeline', 'artifact'] as const
export type SlashCommand = typeof SLASH_COMMANDS[number]

// ---- Translation languages ----
export const TRANSLATION_LANGUAGES = [
  'French', 'Spanish', 'German', 'Japanese', 'Chinese', 'Arabic', 'Nepali',
] as const

// ---- Depth levels ----
export const DEPTH_LEVELS = ['auto', 'brief', 'standard', 'detailed', 'comprehensive'] as const
export type Depth = typeof DEPTH_LEVELS[number]
export const DEPTH_LABEL: Record<Depth, string> = {
  auto: 'Server default',
  brief: 'Brief',
  standard: 'Balanced',
  detailed: 'Detailed',
  comprehensive: 'Deep',
}

// ---- Scope modes ----
export const SCOPE_MODES = ['all', 'selected', 'none'] as const
export type ScopeMode = typeof SCOPE_MODES[number]

// ---- Default context ----
export const DEFAULT_CTX: ComposerContext = {
  depth: 'auto',
  scopeMode: 'all',
  selected: [],
}

export interface ComposerContext {
  depth: Depth
  scopeMode: ScopeMode
  selected: string[]
}
