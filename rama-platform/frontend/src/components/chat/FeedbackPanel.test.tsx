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

    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Rate the original answer' }))
      .getByRole('button', { name: '3' }))
    fireEvent.change(screen.getByLabelText(/What should the answer say\?/),
      { target: { value: 'First correct answer.' } })
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Rate this correct answer' }))
      .getByRole('button', { name: '5' }))
    fireEvent.click(screen.getByRole('button', { name: '+ Add another' }))
    fireEvent.change(screen.getByLabelText(/What should the answer say\? \(2\)/),
      { target: { value: 'Another valid answer.' } })
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Rate correct answer 2' }))
      .getByRole('button', { name: '0' }))
    fireEvent.change(screen.getByLabelText('Reasoning (optional)'),
      { target: { value: 'The original is accurate, and both alternatives preserve the key fact.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send feedback' }))

    await waitFor(() => expect(mocks.submit).toHaveBeenCalledWith({
      feedback_type: 'correction',
      question: 'What is the answer?',
      original_answer: 'Original response.',
      correct_answer: 'First correct answer.',
      alternate_answers: [
        { answer: 'First correct answer.', rating: 5 },
        { answer: 'Another valid answer.', rating: 0 },
      ],
      reasoning: 'The original is accurate, and both alternatives preserve the key fact.',
      user_comment: undefined,
      review_type: 'accuracy',
      original_rating: 3,
      corrected_rating: 5,
    }))
  })
})
