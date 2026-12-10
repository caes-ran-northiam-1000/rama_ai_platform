import type { ChangeEvent } from 'react'

export interface AlternateAnswer {
  answer: string
  rating: number | null
}

interface FeedbackAnswersEditorProps {
  originalAnswer: string
  originalRating: number | null
  alternatives: AlternateAnswer[]
  onOriginalRatingChange: (rating: number | null) => void
  onAlternativesChange: (alternatives: AlternateAnswer[]) => void
}

function RatingButtons({ value, onChange, label }: {
  value: number | null
  onChange: (rating: number | null) => void
  label: string
}) {
  return <div className="fb-score">
    <label htmlFor={`rating-${label.replace(/[^a-z0-9]+/gi, '-')}`}>{label}
      <strong>{value == null ? 'Not rated' : `${value}/100`}</strong>
    </label>
    <input id={`rating-${label.replace(/[^a-z0-9]+/gi, '-')}`} type="range" min="0" max="100" step="5"
      value={value ?? 50} aria-label={label} onChange={event => onChange(Number(event.target.value))} />
    <div className="fb-score-scale"><span>0 · weak</span><span>50 · mixed</span><span>100 · excellent</span></div>
    {value != null && <button type="button" className="fb-clear-score" onClick={() => onChange(null)}>Clear score</button>}
  </div>
}

export default function FeedbackAnswersEditor({
  originalAnswer,
  originalRating,
  alternatives,
  onOriginalRatingChange,
  onAlternativesChange,
}: FeedbackAnswersEditorProps) {
  const updateAlternative = (index: number, patch: Partial<AlternateAnswer>) => {
    onAlternativesChange(alternatives.map((alternative, i) =>
      i === index ? { ...alternative, ...patch } : alternative))
  }

  const updateAnswer = (index: number) => (event: ChangeEvent<HTMLTextAreaElement>) => {
    updateAlternative(index, { answer: event.target.value })
  }

  return <>
    <section className="fb-card-section fb-original-section" aria-label="Original answer">
      <div className="fb-section-heading"><span className="fb-step">02</span><div><h3>Compare answers</h3><p>Rate the original and provide the answer you want the system to learn.</p></div></div>
      <label className="fb-field">
        <span>Original answer <em className="fb-opt">· from assistant</em></span>
        <textarea className="input" rows={6} value={originalAnswer} readOnly />
      </label>
      <RatingButtons
        label="Rate the original answer"
        value={originalRating}
        onChange={onOriginalRatingChange}
      />
    </section>

    <section className="fb-card-section fb-correct-section" aria-label="Alternate correct answers">
      <div className="fb-subheading"><h4>Correction candidates</h4><span className="fb-opt">First answer is marked user_chosen</span></div>
      {alternatives.map((alternative, index) => {
        const label = index === 0
          ? 'What should the answer say?'
          : `What should the answer say? (${index + 1})`
        const ratingLabel = index === 0
          ? 'Rate this correct answer'
          : `Rate correct answer ${index + 1}`
        const id = `fb-correct-${index}`
        return <div className="fb-alternate-answer" key={index}>
          <label className="fb-field" htmlFor={id}>
            <span>{label} <em className="fb-opt">{index === 0 ? '· user chosen' : '· alternate'}</em></span>
            <textarea
              id={id}
              className="input"
              rows={5}
              value={alternative.answer}
              onChange={updateAnswer(index)}
            />
          </label>
          <RatingButtons
            label={ratingLabel}
            value={alternative.rating}
            onChange={rating => updateAlternative(index, { rating })}
          />
          {alternatives.length > 1 && <button type="button" className="fb-remove-answer" onClick={() => onAlternativesChange(alternatives.filter((_, i) => i !== index))}>Remove answer</button>}
        </div>
      })}
      {alternatives.length < 5 && (
        <button
          type="button"
          className="btn fb-add-answer"
          onClick={() => onAlternativesChange([
            ...alternatives,
            { answer: '', rating: null },
          ])}
        >+ Add another</button>
      )}
    </section>
  </>
}
