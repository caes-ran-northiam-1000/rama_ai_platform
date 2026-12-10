import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ChatMessage } from '../../types'
import { activityEventFromStream, createActivityGroup, reduceActivityGroup } from '../../lib/chat/activity'
import ActivityPanel from './ActivityPanel'

describe('ActivityPanel', () => {
  it('starts expanded and keeps its accessible header visible when collapsed', () => {
    const activity = reduceActivityGroup(
      reduceActivityGroup(createActivityGroup(), { type: 'start' }),
      { type: 'planning' },
    )
    const message = {
      id: 'assistant-1',
      role: 'assistant',
      status: 'streaming',
      content: '',
      threadId: 'thread-1',
      createdAt: new Date().toISOString(),
      activity,
    } as ChatMessage
    const onToggle = vi.fn()
    const { rerender } = render(<ActivityPanel message={message} onToggle={onToggle} />)

    const header = screen.getByRole('button', { name: /activity.*in progress/i })
    expect(header).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('Identifying the key points')).toBeVisible()

    fireEvent.click(header)
    expect(onToggle).toHaveBeenCalledOnce()

    rerender(
      <ActivityPanel
        message={{ ...message, activity: reduceActivityGroup(activity, { type: 'toggle' }) }}
        onToggle={onToggle}
      />,
    )
    expect(screen.getByRole('button', { name: /activity.*in progress/i }))
      .toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByRole('button', { name: /activity.*in progress/i })).toBeVisible()
    expect(screen.getByRole('button', { name: /activity.*in progress/i }))
      .toHaveAttribute('aria-controls')
  })

  it('reveals only the concise summary on click, never raw plan or reasoning text', () => {
    let activity = reduceActivityGroup(createActivityGroup(), { type: 'start' }, 1_000)
    const mapped = activityEventFromStream({
      type: 'plan',
      plan: { reasoning: 'PRIVATE reasoning details' },
    })
    if (!mapped) throw new Error('Expected plan event to map to activity')
    activity = reduceActivityGroup(activity, mapped, 1_500)
    const sourceEvent = activityEventFromStream({ type: 'sources', records: [] })
    if (!sourceEvent) throw new Error('Expected source event to map to activity')
    activity = reduceActivityGroup(activity, sourceEvent, 2_000)
    const message = {
      id: 'assistant-thought',
      role: 'assistant',
      status: 'streaming',
      content: '',
      threadId: 'thread-1',
      createdAt: new Date().toISOString(),
      activity,
    } as ChatMessage

    render(<ActivityPanel message={message} onToggle={() => undefined} />)

    expect(screen.queryByText('PRIVATE reasoning details')).not.toBeInTheDocument()
    const planningRow = screen.getByText('Identifying the key points').closest('li')
    if (!planningRow) throw new Error('Expected the activity summary row')
    expect(within(planningRow).getByLabelText('Elapsed 500 ms')).toBeVisible()
    const summaryToggle = screen.getByLabelText('View summary for Identifying the key points')
    const safeSummary = screen.getByText('Identify the main points needed to answer the question.')
    expect(safeSummary).not.toBeVisible()
    fireEvent.click(summaryToggle)
    expect(safeSummary).toBeVisible()
    expect(screen.queryByText('PRIVATE reasoning details')).not.toBeInTheDocument()
  })

  it('shows truncated tool details and diff badges on demand', () => {
    const activity = reduceActivityGroup(createActivityGroup(), {
      type: 'tool',
      id: 'tool-1',
      label: 'Edit file',
      status: 'complete',
      details: 'Changed one line.',
      diff: { added: 2, removed: 1 },
    })
    const message = {
      id: 'assistant-2',
      role: 'assistant',
      status: 'complete',
      content: 'Done.',
      threadId: 'thread-1',
      createdAt: new Date().toISOString(),
      activity,
    } as ChatMessage

    render(<ActivityPanel message={message} onToggle={() => undefined} />)

    expect(screen.getByLabelText('Changes +2 −1')).toBeVisible()
    fireEvent.click(screen.getByText('Details'))
    expect(screen.getByText('Changed one line.')).toBeVisible()
  })
})
