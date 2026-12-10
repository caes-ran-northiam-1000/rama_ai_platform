import { useMemo, useState } from 'react'
import type { ChatMessage } from '../../types'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { copyText } from '../../lib/chat/clipboard'
import { announce } from '../../lib/chat/announcer'
import Icon from '../common/Icon'
import './execution.css'

type RiskTier = 'read' | 'write' | 'external' | 'unknown'

function classifyRisk(value?: string): RiskTier {
  const risk = (value ?? '').toLowerCase()
  if (risk === 'read' || risk.includes('read-only')) return 'read'
  if (risk.includes('external') || risk.includes('network')) return 'external'
  if (risk === 'write' || risk.includes('write') || risk.includes('mutation')) return 'write'
  return 'unknown'
}

function riskLabel(tier: RiskTier): string {
  switch (tier) {
    case 'read': return 'Read-only'
    case 'write': return 'Changes data'
    case 'external': return 'External action'
    default: return 'Risk not classified'
  }
}

function riskDescription(tier: RiskTier): string {
  switch (tier) {
    case 'read': return 'This operation reads information and should not change saved data.'
    case 'write': return 'This operation may create, update or delete saved information.'
    case 'external': return 'This operation may communicate with an external service or system.'
    default: return 'The operation risk is not clearly classified. Review the details carefully before approving.'
  }
}

function safeValue(value: unknown, depth = 0): unknown {
  if (depth > 5) return '[Nested value omitted]'
  if (Array.isArray(value)) return value.slice(0, 30).map(item => safeValue(item, depth + 1))
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value as Record<string, unknown>).slice(0, 50).map(([key, item]) => {
      const sensitive = /password|secret|token|api.?key|authorization|credential|cookie/i.test(key)
      return [key, sensitive ? '[Redacted]' : safeValue(item, depth + 1)]
    }))
  }
  if (typeof value === 'string') return value.slice(0, 1200)
  return value
}

function jsonPreview(value: unknown): string {
  try { return JSON.stringify(safeValue(value), null, 2) ?? '{}' } catch { return '[Preview unavailable]' }
}

function resultPreview(result: Record<string, unknown>): string {
  return JSON.stringify(safeValue(result), null, 2)
}

function ToolStatus({ status }: { status: NonNullable<ChatMessage['tool']>['status'] }) {
  const config = {
    running: { label: 'Running', icon: 'activity' as const, className: 'exec-status-running' },
    pending_approval: { label: 'Awaiting approval', icon: 'lock' as const, className: 'exec-status-pending' },
    completed: { label: 'Completed', icon: 'check' as const, className: 'exec-status-completed' },
    denied: { label: 'Rejected', icon: 'close' as const, className: 'exec-status-denied' },
    error: { label: 'Failed', icon: 'help' as const, className: 'exec-status-error' },
  }[status]
  return <span className={`exec-status ${config.className}`}><Icon name={config.icon} size={13} />{config.label}</span>
}

function ResultView({ result }: { result: Record<string, unknown> }) {
  const [expanded, setExpanded] = useState(false)
  const content = resultPreview(result)
  const short = content.length > 900
  return (
    <section className="exec-result">
      <div className="exec-section-heading">
        <strong>Execution result</strong>
        <button type="button" className="exec-text-action" onClick={() => void copyText(content)}><Icon name="copy" size={13} /> Copy</button>
      </div>
      <pre className={`exec-result-content${expanded ? ' is-expanded' : ''}`}>{short && !expanded ? `${content.slice(0, 900)}\n…` : content}</pre>
      {short && <button type="button" className="exec-text-action exec-expand" onClick={() => setExpanded(value => !value)}>{expanded ? 'Show less' : 'Show full result'}</button>}
    </section>
  )
}

export default function ToolCard({ message }: { message: ChatMessage }) {
  const app = useAppActions()
  const st = useAppState(s => ({ toolSpecs: s.toolSpecs }))
  
  const tool = message.tool!
  const [previewOpen, setPreviewOpen] = useState(tool.status === 'pending_approval')
  const [detailsOpen, setDetailsOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const spec = st.toolSpecs.find(item => item.name === tool.name)
  const tier = classifyRisk(tool.risk ?? spec?.risk)
  const approvalRequired = spec?.approval ?? tool.status === 'pending_approval'
  const args = tool.args ?? {}
  const preview = useMemo(() => jsonPreview(args), [args])
  const canRetry = tool.status === 'error' && tier === 'read'
  const errorText = message.content.trim()

  const approve = async () => {
    if (busy || tool.status !== 'pending_approval') return
    setBusy(true)
    try { await app.decideTool(message.id, 'approve'); announce(`Approved ${tool.name}.`) } finally { setBusy(false) }
  }
  const deny = async () => {
    if (busy || tool.status !== 'pending_approval') return
    setBusy(true)
    try { await app.decideTool(message.id, 'deny'); announce(`Rejected ${tool.name}.`) } finally { setBusy(false) }
  }
  const retryRead = async () => {
    if (!canRetry || busy) return
    setBusy(true)
    try { await app.runTool(tool.name, args); announce(`Retried read-only operation ${tool.name}.`) } finally { setBusy(false) }
  }
  const copyDiagnostics = async () => {
    const diagnostics = [`Tool: ${tool.name}`, `Status: ${tool.status}`, `Risk: ${tier}`, `Arguments:\n${preview}`, errorText ? `Error:\n${errorText}` : ''].filter(Boolean).join('\n\n')
    await copyText(diagnostics)
    announce('Execution diagnostics copied.')
  }

  return (
    <article className={`exec-card exec-card-${tool.status}`} aria-label={`Tool ${tool.name}`}>
      <header className="exec-card-header">
        <span className="exec-tool-icon"><Icon name="terminal" size={16} /></span>
        <div className="exec-tool-heading">
          <strong>{tool.name}</strong>
          <span>{spec?.description ?? tool.description ?? 'Rama tool execution'}</span>
        </div>
        <ToolStatus status={tool.status} />
      </header>
      <div className="exec-card-meta">
        <span className={`exec-risk exec-risk-${tier}`}>
          <Icon name={tier === 'read' ? 'search' : tier === 'external' ? 'arrow-right' : tier === 'write' ? 'edit' : 'help'} size={12} />
          {riskLabel(tier)}
        </span>
        {approvalRequired && <span className="exec-approval-label"><Icon name="admin" size={12} /> Approval-gated</span>}
      </div>
      {(tool.status === 'pending_approval' || detailsOpen) && (
        <section className="exec-operation">
          <div className="exec-section-heading">
            <strong>Operation preview</strong>
            <button type="button" className="exec-text-action" onClick={() => setPreviewOpen(value => !value)} aria-expanded={previewOpen}>
              {previewOpen ? 'Hide details' : 'Show details'}<Icon name="chevron-down" size={13} />
            </button>
          </div>
          <p className="exec-risk-description">{riskDescription(tier)}</p>
          {previewOpen && (
            <>
              <div className="exec-preview-label">Proposed arguments</div>
              <pre className="exec-args">{preview}</pre>
              {spec?.params && <details className="exec-schema"><summary>Parameter schema</summary><pre>{jsonPreview(spec.params)}</pre></details>}
            </>
          )}
          <p className="exec-preview-caveat">This is a preview of the supplied arguments, not a before-and-after data diff. The backend does not currently provide a mutation diff contract for this operation.</p>
        </section>
      )}
      {tool.status === 'pending_approval' && (
        <section className="exec-approval">
          <div className="exec-approval-message">
            <Icon name="admin" size={16} />
            <div><strong>Approval required</strong><p>{tool.description || spec?.description || 'Review the operation preview before deciding whether it should run.'}</p></div>
          </div>
          <div className="exec-actions">
            <button type="button" className="exec-button exec-button-primary" disabled={busy} onClick={() => void approve()}><Icon name="check" size={14} />{busy ? 'Submitting…' : 'Approve operation'}</button>
            <button type="button" className="exec-button" disabled={busy} onClick={() => void deny()}><Icon name="close" size={14} /> Reject</button>
          </div>
        </section>
      )}
      {tool.status === 'running' && <div className="exec-running"><span className="exec-spinner" /><span>Rama is executing this operation…</span></div>}
      {tool.status === 'completed' && tool.result && <ResultView result={tool.result} />}
      {tool.status === 'denied' && <div className="exec-outcome exec-outcome-denied"><Icon name="admin" size={15} /><span>Operation rejected. The approval endpoint reported that it was denied.</span></div>}
      {tool.status === 'error' && (
        <section className="exec-recovery">
          <div className="exec-outcome exec-outcome-error">
            <Icon name="help" size={15} />
            <div><strong>Execution did not complete successfully</strong><p>{errorText || 'The tool request failed. The available error detail is limited.'}</p></div>
          </div>
          {canRetry ? (
            <div className="exec-recovery-actions"><button type="button" className="exec-button" disabled={busy} onClick={() => void retryRead()}><Icon name="refresh" size={14} />{busy ? 'Retrying…' : 'Retry read operation'}</button></div>
          ) : (
            <p className="exec-recovery-guidance">Automatic retry is disabled for this operation because it may change saved data or interact with an external system. Check the target state before initiating another attempt.</p>
          )}
        </section>
      )}
      <footer className="exec-card-footer">
        <button type="button" className="exec-text-action" aria-expanded={detailsOpen} onClick={() => setDetailsOpen(value => !value)}><Icon name="terminal" size={13} />{detailsOpen ? 'Hide operation details' : 'Operation details'}</button>
        <button type="button" className="exec-text-action" onClick={() => void copyDiagnostics()}><Icon name="copy" size={13} /> Copy diagnostics</button>
      </footer>
    </article>
  )
}
