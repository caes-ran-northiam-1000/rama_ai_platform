import { DEFAULT_WIDTH, MAX_WIDTH, MIN_WIDTH, type CanvasMode } from './canvas'

export interface CanvasWorkspaceState {
  selectedId: string | null
  mode: CanvasMode
  width: number
  pinnedShelfNoteIds: string[]
}

const PREFIX = 'rama.canvasWorkspace.'
const MODES = new Set<CanvasMode>(['preview', 'edit', 'versions', 'compare'])

export function canvasWorkspaceKey(threadId?: string | null): string {
  return `${PREFIX}${threadId ?? 'global'}`
}

export function readCanvasWorkspace(threadId?: string | null): CanvasWorkspaceState {
  const fallback: CanvasWorkspaceState = {
    selectedId: null,
    mode: 'preview',
    width: DEFAULT_WIDTH,
    pinnedShelfNoteIds: [],
  }
  try {
    const raw = window.localStorage.getItem(canvasWorkspaceKey(threadId))
    if (!raw) return fallback
    const parsed = JSON.parse(raw) as Partial<CanvasWorkspaceState>
    return {
      selectedId: typeof parsed.selectedId === 'string' ? parsed.selectedId : null,
      mode: MODES.has(parsed.mode as CanvasMode) ? parsed.mode as CanvasMode : 'preview',
      width: typeof parsed.width === 'number' ? Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, parsed.width)) : DEFAULT_WIDTH,
      pinnedShelfNoteIds: Array.isArray(parsed.pinnedShelfNoteIds)
        ? [...new Set(parsed.pinnedShelfNoteIds.filter((id): id is string => typeof id === 'string'))]
        : [],
    }
  } catch {
    return fallback
  }
}

export function writeCanvasWorkspace(threadId: string | null | undefined, state: CanvasWorkspaceState): void {
  try {
    window.localStorage.setItem(canvasWorkspaceKey(threadId), JSON.stringify({
      selectedId: state.selectedId,
      mode: state.mode,
      width: Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, state.width)),
      pinnedShelfNoteIds: [...new Set(state.pinnedShelfNoteIds)],
    }))
  } catch {
    // Storage can be unavailable or full; the in-memory workspace still works.
  }
}

export function selectWorkspaceArtifact(state: CanvasWorkspaceState, artifactId: string): CanvasWorkspaceState {
  return { ...state, selectedId: artifactId, mode: 'preview' }
}

export function setWorkspaceShelfNotePinned(
  state: CanvasWorkspaceState,
  noteId: string,
  pinned: boolean,
): CanvasWorkspaceState {
  const noteIds = new Set(state.pinnedShelfNoteIds)
  if (pinned) noteIds.add(noteId)
  else noteIds.delete(noteId)
  return { ...state, pinnedShelfNoteIds: [...noteIds] }
}

// Cross-surface "open this artifact in Canvas" requests (e.g. artifact chips
// on a chat message). CanvasPanel's workspace hook listens and applies them.
export const ARTIFACT_SELECT_EVENT = 'rama:select-artifact'

export function requestArtifactSelection(threadId: string | null | undefined, artifactId: string): void {
  window.dispatchEvent(new CustomEvent(ARTIFACT_SELECT_EVENT, {
    detail: { threadId: threadId ?? null, artifactId },
  }))
}

export function recentCanvasItems<T extends { id: string; updatedAt: string }>(items: T[], limit = 6): T[] {
  return [...items]
    .sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt))
    .slice(0, limit)
}
