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
    const sections = container.querySelectorAll('.fb-card-section')
    expect(sections).toHaveLength(2)
    expect(sections[0].textContent).toContain('Original answer')
    expect(sections[1].textContent).toContain('What should the answer say?')

    const originalRating = screen.getByRole('slider', { name: 'Rate the original answer' })
    fireEvent.change(originalRating, { target: { value: '75' } })
    expect(originalRating).toHaveValue('75')

    fireEvent.change(screen.getByLabelText(/What should the answer say/),
      { target: { value: 'A better answer' } })
    const answerRating = screen.getByRole('slider', { name: 'Rate this correct answer' })
    fireEvent.change(answerRating, { target: { value: '80' } })
    expect(answerRating).toHaveValue('80')
    expect(originalRating).toHaveValue('75')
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
