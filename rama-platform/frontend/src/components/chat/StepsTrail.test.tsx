import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ChatMessage } from '../../types'
import StepsTrail from './StepsTrail'

describe('StepsTrail', () => {
  it('shows measured backend stages after a response completes', () => {
    const message = {
      id: 'answer',
      role: 'assistant',
      threadId: 'thread',
      content: 'A grounded answer.',
      createdAt: new Date().toISOString(),
      status: 'complete',
      telemetry: {
        stage_ms: {
          planning: 0.2,
          retrieval: 5000,
          generation: 77000,
          total: 82000,
        },
        model: 'test-model',
      },
    } as ChatMessage

    render(<StepsTrail message={message} />)

    expect(screen.getByText('Planning')).toBeTruthy()
    expect(screen.getByText('Knowledge retrieval')).toBeTruthy()
    expect(screen.getByText('Answer generation')).toBeTruthy()
    expect(screen.getByText('5.0 s')).toBeTruthy()
    expect(screen.getByText('1 m 17 s')).toBeTruthy()
  })
})
