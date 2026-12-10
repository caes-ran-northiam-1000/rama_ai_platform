import { useEffect, useId, useState } from 'react'
import type { ChatActivityItem, ChatMessage } from '../../types'
import { formatDuration } from '../../lib/chat/time'
import Icon from '../common/Icon'
import './execution.css'

function stateLabel(status: ChatActivityItem['status']): string {
  if (status === 'running') return 'In progress'
  if (status === 'error') return 'Failed'
  return 'Complete'
}

function diffLabel(item: ChatActivityItem): string | null {
  if (!item.diff) return null
  const parts: string[] = []
  if (item.diff.added) parts.push(`+${item.diff.added}`)
  if (item.diff.removed) parts.push(`−${item.diff.removed}`)
  if (item.diff.changed) parts.push(`~${item.diff.changed}`)
  return parts.length ? parts.join(' ') : null
}

function ActivityIcon({ item }: { item: ChatActivityItem }) {
  if (item.status === 'running') return <span className="exec-spinner" aria-hidden="true" />
  if (item.status === 'error') return <Icon name="close" size={13} aria-hidden="true" />
  if (item.kind === 'tool') return <Icon name="terminal" size={13} aria-hidden="true" />
  if (item.kind === 'thinking') return <Icon name="studio" size={13} aria-hidden="true" />
  return <Icon name="check" size={13} aria-hidden="true" />
}

export default function ActivityPanel({
  message,
  onToggle,
}: {
  message: ChatMessage
  onToggle: () => void
}) {
  const panelId = useId()
  const activity = message.activity
  const items = activity
    ? activity.order.map(id => activity.itemsById[id]).filter((item): item is ChatActivityItem => !!item)
    : []
  const hasRunningItems = items.some(item => item.status === 'running')
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!hasRunningItems) return
    const timer = window.setInterval(() => setNow(Date.now()), 1_000)
    return () => window.clearInterval(timer)
  }, [hasRunningItems])
  if (!activity) return null

  const doneCount = items.filter(item => item.status !== 'running').length
  const isRunning = activity.status === 'running'
  const liveText = isRunning && items.length ? `${doneCount} of ${items.length} steps complete` : ''

  const title = activity.status === 'error'
    ? 'Activity · Stopped with an error'
    : activity.status === 'complete'
      ? 'Activity · Complete'
      : 'Activity · In progress'

  return (
    <section className={`activity-panel is-${activity.status}`} aria-label="Agent activity">
      <span className="activity-sr-only" role="status" aria-live="polite">{liveText}</span>
      <button
        type="button"
        className="activity-panel-header"
        aria-expanded={activity.expanded}
        aria-controls={panelId}
        onClick={onToggle}
      >
        <span className="activity-panel-indicator" aria-hidden="true">
          {activity.status === 'running'
            ? <span className="exec-spinner" />
            : <Icon name={activity.status === 'error' ? 'close' : 'check'} size={13} />}
        </span>
        <span className="activity-panel-title">{title}</span>
        {items.length > 0 && <span className="activity-panel-count">{isRunning ? `${doneCount} of ${items.length} done` : `${items.length} steps`}</span>}
        <Icon name={activity.expanded ? 'chevron-down' : 'chevron-right'} size={14} aria-hidden="true" />
      </button>
      <div
        id={panelId}
        className="activity-panel-content"
        aria-hidden={!activity.expanded}
      >
        <div className="activity-panel-inner">
          {items.length ? (
            <ol className="activity-panel-items">
              {items.map(item => (
                <li className={`activity-panel-item is-${item.status}`} key={item.id}>
                  <span className="activity-panel-item-icon"><ActivityIcon item={item} /></span>
                  <span className="activity-panel-item-label" title={item.label}>{item.label}</span>
                  {diffLabel(item) && <span className="activity-diff-badge" aria-label={`Changes ${diffLabel(item)}`}>{diffLabel(item)}</span>}
                  <span className={`activity-state is-${item.status}`}>{stateLabel(item.status)}</span>
                  {item.status === 'running' && item.startedAt !== undefined && (
                    <span className="activity-duration" aria-label={`Elapsed ${formatDuration(Math.max(0, now - item.startedAt))}`}>
                      {formatDuration(Math.max(0, now - item.startedAt))}
                    </span>
                  )}
                  {item.status !== 'running' && item.durationMs !== undefined && (
                    <span className="activity-duration" aria-label={`Took ${formatDuration(item.durationMs)}`}>
                      {formatDuration(item.durationMs)}
                    </span>
                  )}
                  {item.summary && (
                    <details className="activity-item-details">
                      <summary>About this step</summary>
                      <p className="activity-thought-summary">{item.summary}</p>
                    </details>
                  )}
                  {item.details && (
                    <details className="activity-item-details">
                      <summary>Details</summary>
                      <pre>{item.details}</pre>
                    </details>
                  )}
                </li>
              ))}
            </ol>
          ) : (
            <div className="activity-panel-empty">
              {activity.status === 'error' ? 'The response stopped unexpectedly.' : 'Waiting for activity updates…'}
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
