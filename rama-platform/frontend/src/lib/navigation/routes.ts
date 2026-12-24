// RG-I.0 — canonical surface registry + URL route model.
// Pure module (no React/component imports) so AppStore can consume it
// without import cycles. surfaces.tsx binds components on top of this.
import type { View } from '../../types'
// Type-only import: erased at build time, so this stays a pure module.
import type { IconName } from '../../components/common/Icon'

export type NavGroupId = 'home' | 'work' | 'apps-accessories' | 'knowledge' | 'automation' | 'system'

export interface SurfaceDef {
  view: View
  /** canonical first path segment; '' means root */
  key: string
  title: string
  icon: IconName
  hint: string
  /** shown in the primary sidebar nav, in `order` sequence */
  nav: boolean
  /** unique, display order within the whole registry */
  order: number
  /** sidebar section the surface is listed under */
  group: NavGroupId
  /** hidden from nav/palette when the signed-in user is explicitly not an admin */
  adminOnly?: boolean
  /** extra words the command palette matches against */
  keywords?: string
  /** extra accepted path segments mapping to this surface */
  aliases?: string[]
}

/** Sidebar sections, in display order. `home` has no visible heading. */
export const NAV_GROUPS: { id: NavGroupId; label: string }[] = [
  { id: 'home', label: '' },
  { id: 'work', label: 'Work' },
  { id: 'apps-accessories', label: 'Apps and Accessories' },
  { id: 'knowledge', label: 'Knowledge' },
  { id: 'automation', label: 'Automation' },
  { id: 'system', label: 'System' },
]

export const SURFACES: SurfaceDef[] = [
  { view: 'home',        key: '',            title: 'Home',        icon: 'home',        group: 'home',       hint: 'Your workspace overview',                   nav: true,  order: 0 },
  { view: 'chat',        key: 'chat',        title: 'Chats',       icon: 'chat',        group: 'work',       hint: 'Conversations and drafts',                  nav: true,  order: 1,  keywords: 'conversations threads messages' },
  { view: 'projects',    key: 'projects',    title: 'Projects',    icon: 'projects',    group: 'work',       hint: 'Plans and deliverables',                    nav: true,  order: 2,  keywords: 'tasks board decisions risks' },
  { view: 'activity',    key: 'activity',    title: 'Activity & jobs', icon: 'activity', group: 'work',     hint: 'Processing jobs and workspace events',       nav: true,  order: 2.2, keywords: 'jobs status progress processing uploads' },
  { view: 'files',       key: 'files',       title: 'Files & Attachments', icon: 'folder', group: 'work',    hint: 'Sent attachments and created files, grouped by type', nav: true, order: 2.5, keywords: 'documents uploads downloads files attachments' },
  { view: 'shelf',       key: 'shelf',       title: 'Shelf',       icon: 'shelf',       group: 'work',       hint: 'Personal knowledge notes and revisions',    nav: true,  order: 3,  keywords: 'notes personal context memory' },
  { view: 'artifacts',   key: 'artifacts',   title: 'Artifacts',   icon: 'shelf',       group: 'work',       hint: 'Artifact library, relationships and exports', nav: true,  order: 3,  keywords: 'artifacts canvas documents briefs tables deliverables' },
  { view: 'pastetome',   key: 'pastetome',   title: 'PasteToMe',   icon: 'clipboard',   group: 'apps-accessories', hint: 'Capture, organize and edit pasted text and code', nav: true, order: 4, keywords: 'paste clipboard snippets text code' },
  { view: 'presentations', key: 'my-presentations', title: 'My Presentations', icon: 'presentation', group: 'apps-accessories', hint: 'Create, edit and present slide decks', nav: true, order: 5, keywords: 'slides decks slideshow powerpoint' },
  { view: 'let-the-self-be-reminded', key: 'let-the-self-be-reminded', title: 'Let The Self Be Reminded', icon: 'missions', group: 'apps-accessories', hint: 'Private reminders, lists and daily intentions', nav: true, order: 6, keywords: 'reminders lists intentions habits mindful daily' },
  { view: 'sources',     key: 'sources',     title: 'Rama library', icon: 'sources',   group: 'knowledge',  hint: 'Knowledge library — files, URLs and indexed sources',     nav: true,  order: 4,  keywords: 'library collections documents import' },
  { view: 'research',    key: 'research',    title: 'Research',    icon: 'research',    group: 'automation', hint: 'Durable research missions',                 nav: true,  order: 6,  keywords: 'claims evidence report' },
  { view: 'workflows',   key: 'workflows',   title: 'Workflow builder', icon: 'missions', group: 'automation', hint: 'Build and run multi-step AI workflows', nav: true, order: 6.5, keywords: 'orchestration tasks steps agent' },
  { view: 'missions',    key: 'missions',    title: 'Missions',    icon: 'missions',    group: 'automation', hint: 'Execution missions and task graphs',        nav: true,  order: 7,  keywords: 'jobs tasks run' },
  { view: 'studio',      key: 'studio',      title: 'Studio',      icon: 'studio',      group: 'automation', hint: 'Research studio, graph, memory, documents', nav: true,  order: 8,  keywords: 'graph documents reports' },
  { view: 'eval',        key: 'evaluation',  title: 'Evaluation', icon: 'activity',    group: 'system',     hint: 'Quality metrics and repeatable benchmarks',      nav: true,  order: 9,  adminOnly: true, keywords: 'eval benchmark metrics retrieval answers quality', aliases: ['eval'] },
  { view: 'models',      key: 'models',      title: 'Models',      icon: 'ops',         group: 'system',     hint: 'Language model backend and profiles',       nav: true,  order: 9,  adminOnly: true, keywords: 'model backend ollama llama activat', aliases: ['models'] },
  { view: 'ops',         key: 'operations',  title: 'Operations',  icon: 'ops',         group: 'system',     hint: 'Workflows, monitors, agents, evals',        nav: true,  order: 11, adminOnly: true, keywords: 'workflows monitors agents evals models', aliases: ['ops'] },
  { view: 'engineering', key: 'engineering', title: 'Engineering', icon: 'engineering', group: 'system',     hint: 'Repos, intel and gated patch proposals',    nav: true,  order: 12, keywords: 'repos patches code' },
  { view: 'repository-hub', key: 'repository-hub', title: 'Repository Hub', icon: 'engineering', group: 'system', hint: 'AI copilot, multi-forge collaboration, Git intelligence and releases', nav: true, order: 12.5, keywords: 'copilot github gitlab bitbucket gitea forgejo pull requests actions pipelines worktrees bisect merge quality security releases updates desktop' },
  { view: 'compute',     key: 'compute',     title: 'Compute',     icon: 'compute',     group: 'system',     hint: 'Tabular datasets and compute runs',         nav: true,  order: 13, keywords: 'datasets csv tables' },
  { view: 'admin',       key: 'admin',       title: 'Users, trust & admin', icon: 'admin', group: 'system', hint: 'Accounts, feedback trust, recovery, audit', nav: false, order: 14, adminOnly: true, keywords: 'users admin trust feedback recovery audit keys' },
  { view: 'settings',    key: 'settings',    title: 'Settings',    icon: 'settings',    group: 'system',     hint: 'Appearance and workspace preferences',      nav: false, order: 16, keywords: 'theme appearance accessibility preferences' },
  { view: 'account',     key: 'account',     title: 'Account and access', icon: 'user', group: 'system', hint: 'Profile, preferences, usage, devices and API access', nav: false, order: 17, keywords: 'account profile API keys devices password usage' },
]

const BY_VIEW = new Map<View, SurfaceDef>(SURFACES.map(s => [s.view, s]))
const BY_SEGMENT = new Map<string, SurfaceDef>()
for (const s of SURFACES) {
  if (s.key) BY_SEGMENT.set(s.key, s)
  for (const a of s.aliases ?? []) BY_SEGMENT.set(a, s)
}

export function surfaceForView(view: View): SurfaceDef {
  return BY_VIEW.get(view) ?? SURFACES[0]
}

export interface ParsedRoute {
  view: View
  /** present only for /chat/:threadId */
  threadId?: string
  /** present only for /sources/document/:documentId */
  sourceDocumentId?: string
  /** /chat/<malformed-or-invalid-id>: recover to plain /chat */
  invalidThread?: boolean
}

/** pathname -> typed route. Returns null for unknown paths.
 *  RG-I.0-C1: never throws — malformed percent-encoding and invalid
 *  thread identifiers produce a controlled recovery result. */
export function parseRoute(pathname: string): ParsedRoute | null {
  const path = pathname.replace(/\/+$/, '') || '/'
  if (path === '/') return { view: 'home' }
  const seg = path.slice(1).split('/')
  const surface = BY_SEGMENT.get(seg[0])
  if (!surface) return null
  if (surface.view === 'chat' && seg.length === 2 && seg[1]) {
    let threadId: string
    try {
      threadId = decodeURIComponent(seg[1])
    } catch {
      return { view: 'chat', invalidThread: true }
    }
    // Pending IDs are local placeholders. Older deep links could stringify
    // the ID repeatedly before URL-encoding it; unwrap those JSON string
    // layers so the stream still recognizes `pending:` and does not send it
    // to the backend as if it were a persisted conversation ID.
    let unwrapped = threadId
    for (let i = 0; i < 5 && unwrapped.startsWith('"'); i += 1) {
      try {
        const value: unknown = JSON.parse(unwrapped)
        if (typeof value !== 'string' || value === unwrapped) break
        unwrapped = value
      } catch {
        break
      }
    }
    if (unwrapped.startsWith('pending:')) threadId = unwrapped
    if (!threadId || threadId.includes('/') || threadId.length > 200) {
      return { view: 'chat', invalidThread: true }
    }
    return { view: 'chat', threadId }
  }
  if (surface.view === 'sources' && seg.length === 3
      && seg[1] === 'document' && seg[2]) {
    try {
      const sourceDocumentId = decodeURIComponent(seg[2])
      if (sourceDocumentId && !sourceDocumentId.includes('/')
          && sourceDocumentId.length <= 200) {
        return { view: 'sources', sourceDocumentId }
      }
    } catch {
      // Invalid document identifiers recover to the Sources surface.
    }
    return { view: 'sources' }
  }
  // /missions/<id> — detail param is parsed by the Missions surface itself
  // from window.location; the route only needs to resolve the view.
  if (surface.view === 'missions' && seg.length === 2 && seg[1]) {
    return { view: 'missions' }
  }
  if (seg.length !== 1) return null
  return { view: surface.view }
}

/** Canonical URL for a surface; chat may carry a thread id. */
export function pathForView(view: View, threadId?: string | null): string {
  const s = surfaceForView(view)
  if (view === 'chat' && threadId) return `/chat/${encodeURIComponent(threadId)}`
  return s.key ? `/${s.key}` : '/'
}

/** Canonical standalone route for previewing a library document. */
export function sourceDocumentPath(documentId: string): string {
  return `/sources/document/${encodeURIComponent(documentId)}`
}

/** Sidebar nav entries in display order (flat list; kept for compatibility). */
export const NAV_SURFACES = SURFACES.filter(s => s.nav)
  .sort((a, b) => a.order - b.order)

type UserLike = { is_admin?: boolean } | null | undefined

/** Admin-only surfaces are hidden only when the backend explicitly says the
 *  user is NOT an admin. If `is_admin` is absent we show them, and the
 *  backend remains the real authorization boundary either way. */
export function isSurfaceVisible(surface: SurfaceDef, user: UserLike): boolean {
  return !surface.adminOnly || user?.is_admin !== false
}

/** Visible nav entries bucketed into their sidebar sections. */
export function navGroupsFor(user: UserLike): { id: NavGroupId; label: string; items: SurfaceDef[] }[] {
  return NAV_GROUPS
    .map(group => ({
      ...group,
      items: NAV_SURFACES.filter(s => s.group === group.id && isSurfaceVisible(s, user)),
    }))
    .filter(group => group.items.length > 0)
}
