/**
 * system — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { rama } from '../http'
import type { ActivityItem, UsageStats } from '../../../types'

export const systemApi = {
  async readiness(): Promise<Record<string, unknown>> {
    return rama('/api/ready')
  },
  async activity(): Promise<ActivityItem[]> {
    const res = await rama<{ logs?: Record<string, unknown>[] }>('/api/logs?limit=30')
    return (res.logs ?? []).map((l, i) => {
      const ts = typeof l.ts === 'number' ? l.ts : Date.now() / 1000
      const category = String(l.category ?? 'event')
      const kind: ActivityItem['kind'] =
        /chat|message/i.test(category) ? 'chat'
        : /upload|knowledge|document/i.test(category) ? 'upload'
        : /export|artifact|report/i.test(category) ? 'artifact'
        : 'source'
      return {
        id: String(l.id ?? `act-${i}`), kind,
        title: String(l.action ?? category),
        detail: [l.path, l.detail].filter(Boolean).map(String).join(' · '),
        timestamp: new Date(ts * 1000).toISOString()
      }
    })
  },
  async usage(): Promise<UsageStats[]> {
    const u = await rama<{ tokens?: { total?: number }; requests?: { count?: number } }>('/api/account/usage')
    return [{
      chatsThisWeek: u.requests?.count ?? 0,
      sourcesConsulted: 0,
      filesProcessed: 0,
      savedInsights: 0
    }]
  },
  async exportThread(_threadId: string, _format: string): Promise<{ url: string }> {
    throw new Error('Server-side export is not available yet; use the client-side export menu.')
  }
}
