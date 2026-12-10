import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChatMessage } from '../../types'
import { FeedbackPanel } from './FeedbackPanel'

const mocks = vi.hoisted(() => ({
  submit: vi.fn(),
  closeFeedback: vi.fn(),
  markFeedback: vi.fn(),
  showToast: vi.fn(),
  state: {
    messages: [
      { id: 'question', role: 'user', content: 'What is the answer?' },
      { id: 'answer', role: 'assistant', content: 'Original response.' },
    ],
    user: null,
  },
}))

vi.mock('../../lib/store/AppStore', () => ({
  useAppActions: () => ({
    closeFeedback: mocks.closeFeedback,
    markFeedback: mocks.markFeedback,
    showToast: mocks.showToast,
  }),
  useAppState: (selector: (state: typeof mocks.state) => unknown) => selector(mocks.state),
}))

vi.mock('../../lib/api/ramaAdapter', async importOriginal => ({
  ...await importOriginal<typeof import('../../lib/api/ramaAdapter')>(),
  feedbackApi: { submit: mocks.submit },
}))

vi.mock('../../lib/api/admin', () => ({ adminFetch: vi.fn() }))

const message = {
  id: 'answer',
  role: 'assistant',
  content: 'Original response.',
} as ChatMessage

describe('FeedbackPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.submit.mockResolvedValue({ saved: true, feedback_id: 'feedback-test' })
  })

  it('submits the original rating and all alternate answer ratings', async () => {
    render(<FeedbackPanel message={message} />)

    fireEvent.change(screen.getByRole('slider', { name: 'Rate the original answer' }),
      { target: { value: '65' } })
    fireEvent.change(screen.getByLabelText(/What should the answer say\?/),
      { target: { value: 'First correct answer.' } })
    fireEvent.change(screen.getByRole('slider', { name: 'Rate this correct answer' }),
      { target: { value: '80' } })
    fireEvent.click(screen.getByRole('button', { name: '+ Add another' }))
    fireEvent.change(screen.getByLabelText(/What should the answer say\? \(2\)/),
      { target: { value: 'Another valid answer.' } })
    fireEvent.change(screen.getByRole('slider', { name: 'Rate correct answer 2' }),
      { target: { value: '0' } })
    fireEvent.change(screen.getByLabelText('Reasoning (optional)'),
      { target: { value: 'The original is accurate, and both alternatives preserve the key fact.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Submit correction' }))

    await waitFor(() => expect(mocks.submit).toHaveBeenCalledWith(expect.objectContaining({
      feedback_type: 'correction',
      question: 'What is the answer?',
      original_answer: 'Original response.',
      correct_answer: 'First correct answer.',
      alternate_answers: [
        { answer: 'First correct answer.', rating: 80 },
        { answer: 'Another valid answer.', rating: 0 },
      ],
      reasoning: 'The original is accurate, and both alternatives preserve the key fact.',
      user_comment: undefined,
      review_type: 'accuracy',
      original_rating: 65,
      corrected_rating: 80,
      rating_scale: { min: 0, max: 100 },
      context_messages: expect.any(Array),
    })))
  })
})
