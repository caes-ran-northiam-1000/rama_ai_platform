import { useCallback, useEffect, useState } from 'react'
import { knowledgeApi } from '../../lib/api/domains/knowledge'

type ModelStatus = { model: string; status: string; count?: number; dimensions?: number }
type StoreStatus = {
  knowledge_folders: string[]
  models: ModelStatus[]
  active_model: string | null
  configured_model: string | null
  generation: { running?: boolean; status?: string; error?: string | null; count?: number; model?: string }
}

function parseStatus(raw: Record<string, unknown>): StoreStatus {
  const folders = Array.isArray(raw.knowledge_folders)
    ? raw.knowledge_folders.filter((value): value is string => typeof value === 'string') : []
  const models = Array.isArray(raw.models) ? raw.models.flatMap(value => {
    if (!value || typeof value !== 'object') return []
    const item = value as Record<string, unknown>
    return typeof item.model === 'string'
      ? [{ model: item.model, status: String(item.status ?? 'unknown'),
          count: typeof item.count === 'number' ? item.count : undefined,
          dimensions: typeof item.dimensions === 'number' ? item.dimensions : undefined }]
      : []
  }) : []
  const generation = raw.generation && typeof raw.generation === 'object'
    ? raw.generation as StoreStatus['generation'] : {}
  return {
    knowledge_folders: folders, models,
    active_model: typeof raw.active_model === 'string' ? raw.active_model : null,
    configured_model: typeof raw.configured_model === 'string' ? raw.configured_model : null,
    generation,
  }
}

export default function VectorStorePanel() {
  const [status, setStatus] = useState<StoreStatus | null>(null)
  const refresh = useCallback(async () => {
    const next = parseStatus(await knowledgeApi.vectorStoreStatus())
    setStatus(next)
  }, [])

  useEffect(() => { void refresh().catch(() => undefined) }, [refresh])
  useEffect(() => {
    if (!status?.generation.running) return
    const timer = window.setInterval(() => {
      void refresh().catch(() => undefined)
    }, 2000)
    return () => window.clearInterval(timer)
  }, [refresh, status?.generation.running])

  return (
    <div className="settings-row vector-store-panel">
      <div className="vector-store-status" aria-live="polite">
        <strong>Active model:</strong> {status?.active_model ?? 'none'}
        {status?.models.map(item => (
          <span key={item.model}> · {item.model}: {item.status}{item.count ? ` (${item.count} vectors)` : ''}</span>
        ))}
      </div>
    </div>
  )
}
