/**
 * Artifact event stream — the single channel through which artifact changes
 * are announced. The store emits after every mutation; Canvas, the library
 * and any future panel subscribe instead of re-reading the whole array.
 *
 * Events are also forwarded over BroadcastChannel so a second tab sees the
 * same stream (it then refreshes from the server rather than trusting the
 * payload — the event is a hint, the API stays canonical).
 */
import type { Artifact } from '../../types'

export type ArtifactEventType =
  | 'artifact.created'
  | 'artifact.updated'
  | 'artifact.versioned'
  | 'artifact.deleted'
  | 'job.progress'

export interface ArtifactEvent {
  type: ArtifactEventType
  artifactId: string
  artifact?: Artifact
  /** Free-form progress payload for job.progress events. */
  detail?: unknown
  /** True when the event arrived from another tab. */
  remote?: boolean
  at: number
}

type Listener = (event: ArtifactEvent) => void

const listeners = new Set<Listener>()
const CHANNEL_NAME = 'rama.artifacts.v1'

let channel: BroadcastChannel | null = null
try {
  if (typeof BroadcastChannel !== 'undefined') {
    channel = new BroadcastChannel(CHANNEL_NAME)
    channel.onmessage = (event: MessageEvent<ArtifactEvent>) => {
      // Remote events are re-broadcast locally so in-tab subscribers see a
      // uniform stream; `remote` marks them so receivers can refresh instead
      // of applying the payload blindly.
      const incoming = event.data
      if (!incoming || typeof incoming.type !== 'string') return
      emitLocal({ ...incoming, remote: true })
    }
  }
} catch {
  channel = null
}

function emitLocal(event: ArtifactEvent) {
  for (const listener of listeners) {
    try {
      listener(event)
    } catch {
      // A broken subscriber must not break the stream for the others.
    }
  }
}

export function emitArtifactEvent(event: Omit<ArtifactEvent, 'at'>) {
  const full: ArtifactEvent = { ...event, at: Date.now() }
  emitLocal(full)
  try {
    channel?.postMessage(full)
  } catch {
    // Channel closed or payload not serialisable — local delivery already happened.
  }
}

export function onArtifactEvent(listener: Listener): () => void {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

/** Convenience emitters matching the event names chat/library already use. */
export const artifactEvents = {
  created: (artifact: Artifact) =>
    emitArtifactEvent({ type: 'artifact.created', artifactId: artifact.id, artifact }),
  updated: (artifact: Artifact) =>
    emitArtifactEvent({ type: 'artifact.updated', artifactId: artifact.id, artifact }),
  versioned: (artifact: Artifact) =>
    emitArtifactEvent({ type: 'artifact.versioned', artifactId: artifact.id, artifact }),
  deleted: (artifactId: string) =>
    emitArtifactEvent({ type: 'artifact.deleted', artifactId }),
  jobProgress: (jobId: string, detail: unknown) =>
    emitArtifactEvent({ type: 'job.progress', artifactId: jobId, detail }),
}
