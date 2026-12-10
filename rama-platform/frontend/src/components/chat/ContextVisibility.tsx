import { useState } from 'react'
import type { ChatMessage } from '../../types'
import Icon from '../common/Icon'
import './flow-branching.css'

interface ContextVisibilityProps {
  message: ChatMessage
  hideTelemetry?: boolean
}

function readable(value: unknown): string | null {
  if (typeof value === 'string' && value.trim()) return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return null
}

function ScopeLabel({ message }: { message: ChatMessage }) {
  const scope = message.context?.scope
  if (!scope?.mode) return null
  const labels: Record<string, string> = {
    all: 'All authorized collections',
    selected: 'Selected collections',
    project: 'Project collections',
    none: 'No Library context',
  }
  return (
    <div className="ctx-row">
      <span className="ctx-key">Knowledge scope</span>
      <span className="ctx-value">
        {labels[scope.mode] ?? scope.mode}
        {scope.mode === 'selected' && typeof scope.collection_count === 'number' ? ` · ${scope.collection_count} selected` : ''}
      </span>
    </div>
  )
}

function RequestDetails({ message }: { message: ChatMessage }) {
  const request = message.context?.request
  if (!request) return null
  const values = [
    typeof request.use_knowledge === 'boolean' ? `Knowledge ${request.use_knowledge ? 'on' : 'off'}` : null,
    readable(request.depth) ? `Depth: ${request.depth}` : null,
    readable(request.response_format) ? `Format: ${request.response_format}` : null,
    request.comprehensive === true ? 'Comprehensive response' : null,
  ].filter(Boolean)
  if (!values.length) return null
  return (
    <div className="ctx-row">
      <span className="ctx-key">Request settings</span>
      <span className="ctx-value">{values.join(' · ')}</span>
    </div>
  )
}

function AttachmentDetails({ message }: { message: ChatMessage }) {
  const attachments = message.context?.attachments
  if (!attachments || !attachments.count) return null
  return (
    <div className="ctx-row">
      <span className="ctx-key">Attachments</span>
      <span className="ctx-value">
        {attachments.count}
        {attachments.names?.length ? ` · ${attachments.names.join(', ')}` : ''}
        {typeof attachments.chars === 'number' ? ` · ${attachments.chars.toLocaleString()} characters` : ''}
      </span>
    </div>
  )
}

function RetrievalDetails({ message }: { message: ChatMessage }) {
  const retrieval = message.context?.retrieval
  if (!retrieval) return null
  const fields: [string, unknown][] = [
    ['Backend', retrieval.backend],
    ['Selected records', retrieval.selected],
    ['Candidates', retrieval.candidates],
    ['Query', retrieval.query],
    ['Strategy', retrieval.strategy],
  ]
  const visible = fields
    .map(([label, value]) => [label, readable(value)] as const)
    .filter((entry): entry is readonly [string, string] => entry[1] !== null)
  const uncovered = Array.isArray(retrieval.uncovered_dimensions)
    ? retrieval.uncovered_dimensions.filter((value): value is string => typeof value === 'string')
    : []
  if (!visible.length && !uncovered.length) return null
  return (
    <div className="ctx-section">
      <div className="ctx-section-title">Retrieval</div>
      {visible.map(([label, value]) => (
        <div className="ctx-row" key={label}>
          <span className="ctx-key">{label}</span>
          <span className="ctx-value">{value}</span>
        </div>
      ))}
      {!!uncovered.length && (
        <div className="ctx-row">
          <span className="ctx-key">Uncovered dimensions</span>
          <span className="ctx-value">{uncovered.join(', ')}</span>
        </div>
      )}
    </div>
  )
}

function TelemetryDetails({ message }: { message: ChatMessage }) {
  const telemetry = message.telemetry
  if (!telemetry) return null
  const values: ([string, string] | null)[] = [
    telemetry.model ? ['Model', telemetry.model] : null,
    telemetry.engine ? ['Engine', telemetry.engine] : null,
    telemetry.retrieval ? ['Knowledge', telemetry.retrieval] : null,
    typeof telemetry.records === 'number' ? ['Source records', String(telemetry.records)] : null,
    typeof telemetry.ttft_ms === 'number' ? ['First token', `${Math.round(telemetry.ttft_ms)} ms`] : null,
    typeof telemetry.tok_s === 'number' ? ['Generation speed', `${telemetry.tok_s.toFixed(1)} tokens/s`] : null,
    typeof telemetry.est_prompt_tokens === 'number' ? ['Estimated input', `${telemetry.est_prompt_tokens} tokens`] : null,
    typeof telemetry.est_output_tokens === 'number' ? ['Estimated output', `${telemetry.est_output_tokens} tokens`] : null,
    telemetry.stop_reason ? ['Stop reason', telemetry.stop_reason] : null,
  ]
  const visible = values.filter((value): value is [string, string] => value !== null)
  const stages = Object.entries(telemetry.stage_ms ?? {})
    .filter((entry): entry is [string, number] => typeof entry[1] === 'number' && Number.isFinite(entry[1]))
  if (!visible.length && !stages.length) return null
  return (
    <div className="ctx-section">
      <div className="ctx-section-title">Generation details</div>
      {visible.map(([label, value]) => (
        <div className="ctx-row" key={label}>
          <span className="ctx-key">{label}</span>
          <span className="ctx-value">{value}</span>
        </div>
      ))}
      {!!stages.length && (
        <div className="ctx-stage-list">
          {stages.map(([name, duration]) => (
            <div className="ctx-stage" key={name}>
              <span>{name.replace(/_/g, ' ')}</span>
              <span>{Math.round(duration)} ms</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export default function ContextVisibility({ message, hideTelemetry = false }: ContextVisibilityProps) {
  const [open, setOpen] = useState(false)
  if (message.role !== 'assistant') return null
  const context = message.context
  const telemetry = message.telemetry
  if (!context && !telemetry && !message.lineage?.regenerated_from) return null

  const attachmentCount = context?.attachments?.count ?? 0
  const historyCount = context?.history_turns
  const memoryCount = context?.memory_items
  const summary = [
    context?.scope?.mode ? `Scope: ${context.scope.mode}` : null,
    typeof historyCount === 'number' ? `${historyCount} history turns` : null,
    attachmentCount ? `${attachmentCount} attachment${attachmentCount === 1 ? '' : 's'}` : null,
    typeof memoryCount === 'number' && memoryCount > 0 ? `${memoryCount} memory items` : null,
  ].filter(Boolean)

  return (
    <section className={`context-visibility${open ? ' is-open' : ''}`}>
      <button type="button" className="ctx-trigger" aria-expanded={open} aria-controls={`ctx-panel-${message.id}`} onClick={() => setOpen(value => !value)}>
        <Icon name="settings" size={14} />
        <span>Context &amp; process</span>
        {summary.length > 0 && <span className="ctx-summary">{summary.join(' · ')}</span>}
        <Icon name="chevron-down" size={14} className="ctx-chevron" />
      </button>
      {open && (
        <div id={`ctx-panel-${message.id}`} className="ctx-panel">
          <div className="ctx-section">
            <div className="ctx-section-title">Context used</div>
            <ScopeLabel message={message} />
            <RequestDetails message={message} />
            <AttachmentDetails message={message} />
            {typeof historyCount === 'number' && (
              <div className="ctx-row">
                <span className="ctx-key">Conversation history</span>
                <span className="ctx-value">{historyCount} earlier turn{historyCount === 1 ? '' : 's'}</span>
              </div>
            )}
            {typeof memoryCount === 'number' && memoryCount > 0 && (
              <div className="ctx-row">
                <span className="ctx-key">Personal context</span>
                <span className="ctx-value">{memoryCount} item{memoryCount === 1 ? '' : 's'}</span>
              </div>
            )}
            {context?.scope?.project_id && (
              <div className="ctx-row">
                <span className="ctx-key">Project ID</span>
                <span className="ctx-value">{context.scope.project_id}</span>
              </div>
            )}
          </div>
          <RetrievalDetails message={message} />
          {!hideTelemetry && <TelemetryDetails message={message} />}
          {message.lineage?.regenerated_from && (
            <div className="ctx-lineage">
              <Icon name="branch" size={14} />
              <span>This response is a regenerated variant. The earlier response remains in its original branch.</span>
            </div>
          )}
          {message.guard?.flagged ? (
            <div className="ctx-guard">
              <Icon name="admin" size={14} />
              <span>{message.guard.flagged} instruction-like input{message.guard.flagged === 1 ? '' : 's'} were flagged and treated as data rather than instructions.</span>
            </div>
          ) : null}
        </div>
      )}
    </section>
  )
}
