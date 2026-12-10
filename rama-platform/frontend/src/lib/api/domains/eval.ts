/**
 * evaluation dashboard (/api/eval, admin session) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { LONG_TIMEOUT_MS, rama } from '../http'

export const evalApi = {
  async evalMetrics(days: number): Promise<Record<string, unknown>> {
    return rama(`/api/eval/metrics?days=${days}`)
  },
  async evalRuns(): Promise<Record<string, unknown>[]> {
    return rama('/api/eval/runs')
  },
  async evalRun(runId: string): Promise<Record<string, unknown>> {
    return rama(`/api/eval/runs/${encodeURIComponent(runId)}`)
  },
  async runRetrievalEval(body: { name?: string; collection_ids: string[];
      cases?: unknown[]; auto_cases?: number; k?: number;
      mode?: string }): Promise<Record<string, unknown>> {
    return rama('/api/eval/retrieval', { method: 'POST', body, timeoutMs: LONG_TIMEOUT_MS })
  },
  async runAnswerEval(body: { name?: string; collection_ids: string[];
      cases: unknown[]; max_new_tokens?: number }): Promise<Record<string, unknown>> {
    return rama('/api/eval/answers', { method: 'POST', body, timeoutMs: LONG_TIMEOUT_MS })
  },
}
