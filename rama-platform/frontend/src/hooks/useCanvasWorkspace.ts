import { useCallback, useEffect, useMemo, useState } from 'react'
import type { CanvasMode } from '../lib/chat/canvas'
import {
  ARTIFACT_SELECT_EVENT,
  readCanvasWorkspace,
  setWorkspaceShelfNotePinned,
  selectWorkspaceArtifact,
  writeCanvasWorkspace,
  type CanvasWorkspaceState,
} from '../lib/chat/artifact-workspace'

const GLOBAL = 'global'

export function useCanvasWorkspace(threadId?: string | null) {
  const key = threadId ?? GLOBAL
  const [states, setStates] = useState<Record<string, CanvasWorkspaceState>>({})

  // Storage is read once per thread (on the first miss), not on every render.
  const state = useMemo(
    () => states[key] ?? readCanvasWorkspace(key === GLOBAL ? null : key),
    [states, key],
  )

  useEffect(() => {
    writeCanvasWorkspace(key === GLOBAL ? null : key, state)
  }, [key, state])

  const update = useCallback((
    patch: (current: CanvasWorkspaceState) => CanvasWorkspaceState,
  ) => {
    setStates(current => {
      const base = current[key] ?? readCanvasWorkspace(key === GLOBAL ? null : key)
      return { ...current, [key]: patch(base) }
    })
  }, [key])

  const setSelectedId = useCallback(
    (selectedId: string | null) => update(current => ({ ...current, selectedId })),
    [update],
  )
  const setShelfNotePinned = useCallback(
    (noteId: string, pinned: boolean) =>
      update(current => setWorkspaceShelfNotePinned(current, noteId, pinned)),
    [update],
  )
  // External selection requests (artifact chips in chat, share links, etc.)
  useEffect(() => {
    const onSelect = (event: Event) => {
      const detail = (event as CustomEvent<{ threadId?: string | null; artifactId?: string }>).detail
      if (!detail?.artifactId) return
      const want = detail.threadId ?? null
      const have = key === GLOBAL ? null : key
      if (want !== have) return
      update(current => selectWorkspaceArtifact(current, detail.artifactId!))
    }
    window.addEventListener(ARTIFACT_SELECT_EVENT, onSelect)
    return () => window.removeEventListener(ARTIFACT_SELECT_EVENT, onSelect)
  }, [key, update])

  const setMode = useCallback(
    (mode: CanvasMode) => update(current => ({ ...current, mode })),
    [update],
  )
  const setWidth = useCallback(
    (width: number | ((current: number) => number)) => update(current => ({
      ...current,
      width: typeof width === 'function' ? width(current.width) : width,
    })),
    [update],
  )
  const openArtifact = useCallback(
    (artifactId: string) => update(current => selectWorkspaceArtifact(current, artifactId)),
    [update],
  )

  return {
    selectedId: state.selectedId,
    mode: state.mode,
    width: state.width,
    setSelectedId,
    setShelfNotePinned,
    setMode,
    setWidth,
    openArtifact,
    state,
  }
}
