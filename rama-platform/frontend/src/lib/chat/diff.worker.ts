/// <reference lib="webworker" />
// Myers/LCS line diff off the main thread. Long documents would otherwise
// block the UI for the O(n·m) table build.
import { diffLines, type DiffLine } from './canvas'

interface DiffRequest { type: 'diff'; id: number; before: string; after: string }

const scope = self as unknown as DedicatedWorkerGlobalScope

scope.onmessage = (event: MessageEvent<DiffRequest>) => {
  const { id, before, after } = event.data
  try {
    const lines: DiffLine[] = diffLines(before, after)
    scope.postMessage({ type: 'result', id, lines })
  } catch (error) {
    scope.postMessage({ type: 'error', id, message: error instanceof Error ? error.message : String(error) })
  }
}

export {}
