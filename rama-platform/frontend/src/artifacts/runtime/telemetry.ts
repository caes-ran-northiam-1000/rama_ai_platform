export interface ArtifactTelemetryEvent {
  type: string
  outcome: 'ready' | 'failed'
  reason?: string
  at: number
}
const MAX_EVENTS = 100
const events: ArtifactTelemetryEvent[] = []

/** Keep a bounded, in-memory diagnostic trail; never persist artifact content. */
export function trackArtifact(event: Omit<ArtifactTelemetryEvent, 'at'>): void {
  events.push({ ...event, at: Date.now() })
  if (events.length > MAX_EVENTS) events.splice(0, events.length - MAX_EVENTS)
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('rama:artifact-telemetry', { detail: { ...event } }))
  }
}
export function readArtifactTelemetry(): readonly ArtifactTelemetryEvent[] {
  return events.slice()
}
export function clearArtifactTelemetry(): void {
  events.length = 0
}
