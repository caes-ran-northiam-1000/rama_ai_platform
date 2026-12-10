import { useState } from 'react'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import FeedbackAnswersEditor, { type AlternateAnswer } from './FeedbackAnswersEditor'

describe('FeedbackAnswersEditor', () => {
  it('shows the original answer and rating before independently rated alternatives', () => {
    function Harness() {
      const [originalRating, setOriginalRating] = useState<number | null>(null)
      const [alternatives, setAlternatives] = useState<AlternateAnswer[]>([
        { answer: '', rating: null },
      ])
      return <FeedbackAnswersEditor
        originalAnswer="Original response"
        originalRating={originalRating}
        alternatives={alternatives}
        onOriginalRatingChange={setOriginalRating}
        onAlternativesChange={setAlternatives}
      />
    }

    const { container } = render(<Harness />)
    const sections = container.querySelectorAll('.fb-answer-section')
    expect(sections).toHaveLength(2)
    expect(sections[0].textContent).toContain('Original answer')
    expect(sections[1].textContent).toContain('What should the answer say?')

    const originalRating = screen.getByRole('radiogroup', { name: 'Rate the original answer' })
    fireEvent.click(within(originalRating).getByRole('button', { name: '5' }))
    expect(originalRating
      .querySelector('[aria-pressed="true"]')?.textContent).toBe('5')

    fireEvent.change(screen.getByLabelText(/What should the answer say/),
      { target: { value: 'A better answer' } })
    const answerGroup = screen.getByRole('radiogroup', { name: 'Rate this correct answer' })
    fireEvent.click(within(answerGroup).getByRole('button', { name: '4' }))
    expect(answerGroup.querySelector('[aria-pressed="true"]')?.textContent).toBe('4')
    expect(originalRating
      .querySelector('[aria-pressed="true"]')?.textContent).toBe('5')
  })

  it('adds at most five alternate correct answers', () => {
    function Harness() {
      const [alternatives, setAlternatives] = useState<AlternateAnswer[]>([
        { answer: '', rating: null },
      ])
      return <FeedbackAnswersEditor
        originalAnswer="Original response"
        originalRating={null}
        alternatives={alternatives}
        onOriginalRatingChange={() => {}}
        onAlternativesChange={setAlternatives}
      />
    }

    render(<Harness />)
    for (let i = 1; i < 5; i++) {
      fireEvent.click(screen.getByRole('button', { name: '+ Add another' }))
    }
    expect(screen.getAllByLabelText(/What should the answer say/)).toHaveLength(5)
    expect(screen.queryByRole('button', { name: '+ Add another' })).toBeNull()
  })
})
