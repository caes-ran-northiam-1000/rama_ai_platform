import type { ChatActivityDiff, ChatActivityGroup, ChatActivityItem } from '../../types'

export type ActivityEvent =
  | { type: 'start' }
  | { type: 'planning' }
  | { type: 'sources'; count: number }
  | { type: 'final_text' }
  | { type: 'final' }
  | { type: 'error'; details?: string }
  | { type: 'tool'; id: string; label: string; status: ChatActivityItem['status']; details?: string; diff?: ChatActivityDiff }
  | { type: 'status'; id: string; label: string; status: ChatActivityItem['status']; details?: string; diff?: ChatActivityDiff }
  | { type: 'toggle' }

const MAX_DETAILS_LENGTH = 2_000

// Fixed phase labels are intentionally generic; they never expose hidden reasoning.
const PLANNING_ITEM = { id: 'planning', kind: 'thinking' as const,
  label: 'Identifying the key points', summary: 'Identify the main points needed to answer the question.' }
const SOURCES_ITEM = { id: 'sources', kind: 'status' as const,
  label: 'Checking relevant sources', summary: 'Check available sources for relevant supporting information.' }
const WRITING_ITEM = { id: 'writing', kind: 'thinking' as const,
  label: 'Composing the answer', summary: 'Assemble a clear response from the available context.' }

export function createActivityGroup(): ChatActivityGroup {
  return {
    order: [],
    itemsById: {},
    expanded: true,
    userToggled: false,
    finalSeen: false,
    status: 'running',
  }
}

function boundedDetails(value: unknown): string | undefined {
  if (typeof value !== 'string' || !value.trim()) return undefined
  return value.length > MAX_DETAILS_LENGTH
    ? `${value.slice(0, MAX_DETAILS_LENGTH)}…`
    : value
}

function normalizeDiff(value: unknown): ChatActivityDiff | undefined {
  if (!value || typeof value !== 'object') return undefined
  const raw = value as Record<string, unknown>
  const count = (key: string) => typeof raw[key] === 'number' && Number.isFinite(raw[key])
    ? Math.max(0, Math.trunc(raw[key] as number))
    : undefined
  const diff = { added: count('added'), removed: count('removed'), changed: count('changed') }
  return Object.values(diff).some(item => item !== undefined) ? diff : undefined
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function eventText(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function itemEvent(
  type: 'tool' | 'status',
  id: string,
  label: string,
  status: ChatActivityItem['status'],
  details?: unknown,
  diff?: unknown,
): ActivityEvent {
  return {
    type, id, label: label.slice(0, 120), status,
    details: boundedDetails(details),
    diff: normalizeDiff(diff),
  }
}

/** Map the actual chat SSE envelope and agent-runtime event names to UI rows. */
export function activityEventFromStream(raw: unknown): ActivityEvent | null {
  const event = record(raw)
  const type = eventText(event.type)

  if (type === 'start' || type === 'agent.run.started') return { type: 'start' }
  if (type === 'model_progress') {
    const rawStatus = eventText(event.status)
    const status = rawStatus === 'running' || rawStatus === 'error' ? rawStatus : 'complete'
    return itemEvent('status', eventText(event.id) || 'model',
      eventText(event.label) || 'Preparing selected model', status, event.details)
  }
  // Deliberately discard event.plan; the UI only receives a safe summary.
  if (type === 'plan') return { type: 'planning' }
  if (type === 'sources') {
    const sources = Array.isArray(event.records) ? event.records.length : 0
    return { type: 'sources', count: sources }
  }
  if (type === 'token') return null
  const safeError = boundedDetails(event.error || event.message || event.reason || record(event.data).message || record(event.data).reason)
  if (type === 'done' && event.error) return { type: 'error', details: safeError }
  if (type === 'done' || type === 'agent.run.completed' || type === 'agent.run.finished') {
    return { type: 'final' }
  }
  if (type === 'error' || type === 'agent.run.failed' || type === 'agent.run.denied'
    || type === 'agent.run.budget_exceeded') return { type: 'error', details: safeError }
  if (type === 'agent.tool.called' || type === 'agent.tool.denied') {
    const data = record(event.data)
    const toolId = eventText(data.tool_id) || 'tool'
    const details = type === 'agent.tool.denied' ? data.summary || data.reason : data.summary
    return itemEvent(
      'tool',
      eventText(event.event_id) || eventText(event.id) || `tool:${toolId}`,
      toolId,
      type === 'agent.tool.called' ? 'complete' : 'error',
      details,
      data.diff,
    )
  }
  if (type === 'agent.tool.started' || type === 'agent.tool.completed' || type === 'agent.tool.failed') {
    const data = record(event.data)
    const toolId = eventText(data.tool_id) || eventText(data.tool) || 'tool'
    const status: ChatActivityItem['status'] = type === 'agent.tool.started'
      ? 'running' : type === 'agent.tool.failed' ? 'error' : 'complete'
    return itemEvent(
      'tool',
      eventText(event.event_id) || eventText(event.id) || `tool:${toolId}`,
      toolId,
      status,
      data.summary || data.result_summary || data.output_summary || data.safe_details,
      data.diff,
    )
  }
  if (type === 'agent.step.started' || type === 'agent.step.completed' || type === 'agent.step.failed') {
    const data = record(event.data)
    const stepId = eventText(data.step_id) || eventText(event.event_id) || 'step'
    const status: ChatActivityItem['status'] = type === 'agent.step.started'
      ? 'running' : type === 'agent.step.failed' ? 'error' : 'complete'
    return itemEvent(
      'status', stepId,
      eventText(data.label) || eventText(data.name) || 'Working step',
      status,
      data.summary || data.safe_details,
      data.diff,
    )
  }
  // Advisory checks without a verified result do not create a fabricated row.
  if (type === 'v5') {
    const inner = record(event.event)
    if (inner.type === 'stream.start') return { type: 'start' }
    if (inner.type === 'done') return { type: 'final' }
  }
  return null
}

function upsert(
  group: ChatActivityGroup,
  item: ChatActivityItem,
  now: number,
): ChatActivityGroup {
  const previous = group.itemsById[item.id]
  const exists = Object.prototype.hasOwnProperty.call(group.itemsById, item.id)
  const startedAt = item.status === 'running'
    ? previous?.startedAt ?? now
    : previous?.startedAt
  const completedAt = item.status === 'running'
    ? undefined
    : previous?.status === 'running' ? now : previous?.completedAt
  const durationMs = startedAt !== undefined && completedAt !== undefined
    ? Math.max(0, completedAt - startedAt)
    : previous?.durationMs
  return {
    ...group,
    order: exists ? group.order : [...group.order, item.id],
    itemsById: { ...group.itemsById, [item.id]: { ...item, startedAt, completedAt, durationMs } },
  }
}

function collapseIfReady(group: ChatActivityGroup): ChatActivityGroup {
  const toolsPending = group.order.some(id => {
    const item = group.itemsById[id]
    return item?.kind === 'tool' && item.status === 'running'
  })
  return group.finalSeen && !toolsPending && !group.userToggled && group.status !== 'error'
    ? { ...group, expanded: false }
    : group
}

export function reduceActivityGroup(
  current: ChatActivityGroup | undefined,
  event: ActivityEvent,
  now = Date.now(),
): ChatActivityGroup {
  const group = current ?? createActivityGroup()
  if (event.type === 'toggle') {
    return { ...group, expanded: !group.expanded, userToggled: true }
  }
  if (event.type === 'start') {
    return upsert(group, { ...PLANNING_ITEM, status: 'running' }, now)
  }
  if (event.type === 'planning') {
    const planning = group.itemsById.planning ?? { ...PLANNING_ITEM, status: 'running' as const }
    const ready = upsert(group, { ...planning, status: 'complete' }, now)
    return upsert(ready, { ...SOURCES_ITEM, status: 'running' }, now)
  }
  if (event.type === 'sources') {
    const previous = group.itemsById.sources ?? { ...SOURCES_ITEM, status: 'running' as const }
    return upsert(group, {
      ...previous,
      id: 'sources',
      label: event.count > 0
        ? `Retrieved ${event.count} source${event.count === 1 ? '' : 's'}`
        : 'No matching sources found',
      status: 'complete',
    }, now)
  }
  if (event.type === 'final_text') {
    const next = upsert(group, { ...WRITING_ITEM, status: 'running' }, now)
    return collapseIfReady({ ...next, finalSeen: true })
  }
  if (event.type === 'final') {
    let next: ChatActivityGroup = { ...group, finalSeen: true, status: 'complete' }
    for (const id of next.order) {
      const item = next.itemsById[id]
      if (item?.kind !== 'tool' && item?.status === 'running') {
        next = upsert(next, { ...item, status: 'complete' }, now)
      }
    }
    return collapseIfReady(next)
  }
  if (event.type === 'error') {
    let next: ChatActivityGroup = { ...group, expanded: true, status: 'error' }
    for (const id of next.order) {
      const item = next.itemsById[id]
      if (item?.status === 'running') next = upsert(next, { ...item, status: 'error' }, now)
    }
    if (!next.order.length) {
      next = upsert(next, {
        id: 'error', kind: 'status', label: 'The response stopped unexpectedly', status: 'error',
        details: event.details,
      }, now)
    } else if (event.details) {
      const errorId = next.order.find(id => next.itemsById[id]?.status === 'error')
      if (errorId) next = upsert(next, { ...next.itemsById[errorId], details: event.details }, now)
    }
    return next
  }
  const item: ChatActivityItem = {
    id: event.id,
    kind: event.type,
    label: event.label,
    status: event.status,
    details: boundedDetails(event.details),
    diff: normalizeDiff(event.diff),
  }
  return collapseIfReady(upsert(group, item, now))
}
