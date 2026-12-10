import { describe, expect, it } from 'vitest'
import {
  activityEventFromStream,
  createActivityGroup,
  reduceActivityGroup,
} from './activity'

describe('chat activity events', () => {
  it('maps chat SSE events without exposing plan payloads or answer tokens', () => {
    expect(activityEventFromStream({ type: 'start' })).toEqual({ type: 'start' })
    expect(activityEventFromStream({ type: 'plan', plan: { private: 'do not render' } }))
      .toEqual({ type: 'planning' })
    expect(activityEventFromStream({ type: 'sources', records: [{}, {}] }))
      .toEqual({ type: 'sources', count: 2 })
    expect(activityEventFromStream({ type: 'token', text: 'answer text' })).toBeNull()
    expect(activityEventFromStream({ type: 'v5', event: { type: 'done' } }))
      .toEqual({ type: 'final' })
    // Shadow evaluation is advisory metadata with no verified result; it must
    // not fabricate a completed activity item.
    expect(activityEventFromStream({ type: 'sydney_shadow' })).toBeNull()
  })

  it('creates safe high-level summaries and records elapsed time without plan text', () => {
    let group = reduceActivityGroup(createActivityGroup(), { type: 'start' }, 1_000)
    const planning = activityEventFromStream({
      type: 'plan',
      plan: { reasoning: 'PRIVATE chain of thought must never be shown' },
    })
    expect(planning).toEqual({ type: 'planning' })
    if (!planning) throw new Error('Expected plan event to map to a safe activity summary')
    group = reduceActivityGroup(group, planning, 1_250)

    const sources = activityEventFromStream({ type: 'sources', records: [{}, {}] })
    if (!sources) throw new Error('Expected source event to map to an activity row')
    group = reduceActivityGroup(group, sources, 2_250)
    group = reduceActivityGroup(group, { type: 'final_text' }, 3_000)
    group = reduceActivityGroup(group, { type: 'final' }, 4_500)

    expect(group.itemsById.planning).toMatchObject({
      label: 'Identifying the key points',
      summary: 'Identify the main points needed to answer the question.',
      durationMs: 250,
    })
    expect(group.itemsById.sources).toMatchObject({
      summary: 'Check available sources for relevant supporting information.',
      durationMs: 1_000,
    })
    expect(group.itemsById.writing).toMatchObject({
      summary: 'Assemble a clear response from the available context.',
      durationMs: 1_500,
    })
    expect(JSON.stringify(group)).not.toContain('PRIVATE chain of thought')
  })

  it('normalizes agent tool events and updates an item in place by id', () => {
    const mapped = activityEventFromStream({
      type: 'agent.tool.called',
      event_id: 'event-1',
      data: { tool_id: 'search' },
    })
    expect(mapped).toMatchObject({
      type: 'tool', id: 'event-1', label: 'search', status: 'complete',
    })

    let group = reduceActivityGroup(createActivityGroup(), {
      type: 'tool', id: 'call-1', label: 'Search', status: 'running',
    })
    group = reduceActivityGroup(group, {
      type: 'tool', id: 'call-1', label: 'Search records', status: 'complete',
    })

    expect(group.order).toEqual(['call-1'])
    expect(group.itemsById['call-1']).toMatchObject({
      label: 'Search records', status: 'complete',
    })
  })

  it('collapses after final text only when tools are settled and the user has not toggled', () => {
    let group = reduceActivityGroup(createActivityGroup(), { type: 'start' })
    group = reduceActivityGroup(group, {
      type: 'tool', id: 'tool-1', label: 'Search', status: 'running',
    })
    group = reduceActivityGroup(group, { type: 'final_text' })
    expect(group.expanded).toBe(true)

    group = reduceActivityGroup(group, {
      type: 'tool', id: 'tool-1', label: 'Search', status: 'complete',
    })
    expect(group.expanded).toBe(false)

    let userExpanded = reduceActivityGroup(createActivityGroup(), { type: 'toggle' })
    userExpanded = reduceActivityGroup(userExpanded, { type: 'toggle' })
    userExpanded = reduceActivityGroup(userExpanded, { type: 'final' })
    expect(userExpanded.expanded).toBe(true)
    expect(userExpanded.userToggled).toBe(true)
  })

  it('marks running tools as failed and leaves the activity group open on errors', () => {
    let group = reduceActivityGroup(createActivityGroup(), {
      type: 'tool', id: 'tool-1', label: 'Search', status: 'running',
    })
    group = reduceActivityGroup(group, { type: 'error' })

    expect(group.status).toBe('error')
    expect(group.expanded).toBe(true)
    expect(group.itemsById['tool-1'].status).toBe('error')
  })

  it('bounds optional details and normalizes diff counts', () => {
    const group = reduceActivityGroup(createActivityGroup(), {
      type: 'status',
      id: 'patch',
      label: 'Updated file',
      status: 'complete',
      details: 'x'.repeat(2_100),
      diff: { added: 2.8, removed: -1, changed: 3 },
    })
    const item = group.itemsById.patch

    expect(item.details).toHaveLength(2_001)
    expect(item.details?.endsWith('…')).toBe(true)
    expect(item.diff).toEqual({ added: 2, removed: 0, changed: 3 })
  })
})
