export type AIBEvent = { event_id: string; topic: string; timestamp: number; request_id?: string | null; status: string; duration_ms?: number | null; payload: Record<string, unknown> }
export type AIBState = {
  generated_at: number
  overview: Record<string, any>
  components: { name: string; status: string; detail: string; last_updated: number }[]
  config: Record<string, any>
  pipeline: Record<string, any>
  storage: Record<string, any>
  metrics: Record<string, any>
  events: AIBEvent[]
  alerts: { rule: string; severity: string; message: string; value?: number }[]
}
