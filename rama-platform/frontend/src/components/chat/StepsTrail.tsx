import { useEffect, useMemo, useRef, useState } from 'react'
import type { ChatMessage } from '../../types'
import { formatDuration } from '../../lib/chat/time'
import Icon from '../common/Icon'
import './execution.css'

interface Step { id: number; label: string; start: number; end?: number }
interface TrailRow { label: string; ms?: number; active?: boolean; source: 'live' | 'telemetry' }

const clean = (value: string) => value.replace(/…$/, '').replace(/\.\.\.$/, '').trim()

const STAGE_LABELS: Record<string, string> = {
  retrieval: 'Knowledge retrieval',
  generation: 'Answer generation',
  embedding: 'Embedding',
  reranking: 'Reranking',
  search: 'Search',
  planning: 'Planning',
  tool_execution: 'Tool execution',
  validation: 'Validation',
  total: 'Total execution',
}

function stageLabel(key: string): string {
  return STAGE_LABELS[key] ?? key.replace(/[_-]/g, ' ').replace(/\b\w/g, char => char.toUpperCase())
}

function telemetryRows(message: ChatMessage): TrailRow[] {
  const stages = message.telemetry?.stage_ms
  if (!stages) return []
  return Object.entries(stages)
    .filter(([key, value]) => key !== 'total' && typeof value === 'number' && Number.isFinite(value) && value >= 0)
    .map(([key, value]) => ({ label: stageLabel(key), ms: value, source: 'telemetry' as const }))
}

export default function StepsTrail({ message }: { message: ChatMessage }) {
  const streaming = message.status === 'streaming'
  const hasText = message.content.length > 0 || !!message.blocks?.length
  const [steps, setSteps] = useState<Step[]>([])
  const [now, setNow] = useState(() => Date.now())
  const seen = useRef('')
  const born = useRef(Date.now())
  const sequence = useRef(0)

  useEffect(() => {
    if (!streaming) {
      const endedAt = Date.now()
      setSteps(previous => previous.map(step => step.end ? step : { ...step, end: endedAt }))
      return
    }
    const label = message.streamNote ? clean(message.streamNote) : hasText ? 'Writing the answer' : ''
    if (!label || label === seen.current) return
    seen.current = label
    const timestamp = Date.now()
    setSteps(previous => [
      ...previous.map(step => step.end ? step : { ...step, end: timestamp }),
      { id: ++sequence.current, label, start: timestamp },
    ])
  }, [streaming, message.streamNote, hasText])

  useEffect(() => {
    if (!streaming) return
    const interval = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(interval)
  }, [streaming])

  const liveRows = useMemo<TrailRow[]>(() => steps.map(step => ({
    label: step.label,
    ms: (step.end ?? now) - step.start,
    active: !step.end,
    source: 'live',
  })), [steps, now])
  const historicalRows = useMemo(() => telemetryRows(message), [message.telemetry])
  const rows = streaming
    ? liveRows
    : historicalRows.length ? historicalRows : liveRows
  const totalFromSteps = steps.length ? (steps[steps.length - 1].end ?? now) - steps[0].start : undefined
  const totalFromTelemetry = message.telemetry?.stage_ms?.total
  const total = totalFromSteps ?? (typeof totalFromTelemetry === 'number' ? totalFromTelemetry : undefined)

  if (!streaming && !rows.length && typeof total !== 'number') return null

  const summary = streaming
    ? `Working · ${formatDuration(now - born.current)}`
    : `Completed${typeof total === 'number' ? ` in ${formatDuration(total)}` : ''}`
  const sourcesCount = message.sources?.length ?? 0

  return (
    <details className={`trail exec-trail${streaming ? ' is-running' : ' is-complete'}`} open={streaming}>
      <summary className="exec-trail-summary">
        <span className={`exec-trail-indicator${streaming ? ' is-active' : ''}`} aria-hidden="true">
          {streaming ? <span className="exec-spinner" /> : <Icon name="check" size={12} />}
        </span>
        <span className="exec-trail-summary-text">{summary}</span>
        {sourcesCount > 0 && <span className="exec-trail-source-count">{sourcesCount} source{sourcesCount === 1 ? '' : 's'}</span>}
        <Icon name="chevron-down" size={13} className="exec-trail-chevron" />
      </summary>
      <div className="exec-trail-content">
        {rows.length > 0 ? (
          <ol className="exec-trail-steps">
            {rows.map((row, index) => (
              <li key={`${row.source}-${index}-${row.label}`} className={row.active ? 'is-active' : ''}>
                <span className="exec-trail-step-icon">
                  {row.active ? <span className="exec-spinner" /> : <Icon name="check" size={12} />}
                </span>
                <span className="exec-trail-step-label">{row.label}</span>
                {typeof row.ms === 'number' && <span className="exec-trail-step-duration">{formatDuration(row.ms)}</span>}
              </li>
            ))}
          </ol>
        ) : streaming ? (
          <div className="exec-trail-thinking"><span className="exec-spinner" /><span>Waiting for the next activity update…</span></div>
        ) : null}
        {message.telemetry?.model && <div className="exec-trail-footer"><span>Model</span><strong>{message.telemetry.model}</strong></div>}
        {typeof message.telemetry?.tok_s === 'number' && <div className="exec-trail-footer"><span>Generation speed</span><strong>{message.telemetry.tok_s.toFixed(1)} tokens/s</strong></div>}
        {typeof message.telemetry?.ttft_ms === 'number' && <div className="exec-trail-footer"><span>First token</span><strong>{Math.round(message.telemetry.ttft_ms)} ms</strong></div>}
        {message.telemetry?.stop_reason && <div className="exec-trail-footer"><span>Stop reason</span><strong>{message.telemetry.stop_reason}</strong></div>}
        {!streaming && <p className="exec-trail-note">Execution details reflect the activity and timing data reported by Rama.</p>}
      </div>
    </details>
  )
}
