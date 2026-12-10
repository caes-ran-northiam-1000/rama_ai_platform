import { useState } from 'react'
import { useFocusTrap } from '../../lib/useFocusTrap'
import Icon from './Icon'

/**
 * Styled replacement for window.prompt: a small dialog with one text field.
 * Escape / backdrop cancel; Enter submits; focus is trapped and restored.
 */
export default function PromptDialog({
  title,
  initialValue = '',
  placeholder,
  submitLabel = 'Save',
  allowEmpty = false,
  onSubmit,
  onClose,
}: {
  title: string
  initialValue?: string
  placeholder?: string
  submitLabel?: string
  /** When true, submitting an empty value is allowed (e.g. "clear"). */
  allowEmpty?: boolean
  onSubmit: (value: string) => void
  onClose: () => void
}) {
  const [value, setValue] = useState(initialValue)
  const ref = useFocusTrap<HTMLDivElement>({ onEscape: onClose })
  const trimmed = value.trim()

  const submit = () => {
    if (!allowEmpty && !trimmed) return
    onSubmit(trimmed)
    onClose()
  }

  return (
    <div
      className="dialog-overlay"
      role="presentation"
      onMouseDown={event => { if (event.target === event.currentTarget) onClose() }}
    >
      <div
        ref={ref}
        className="dialog-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="prompt-title"
      >
        <header className="dialog-head">
          <h2 id="prompt-title">{title}</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close" data-autofocus>
            <Icon name="close" />
          </button>
        </header>
        <form
          style={{ display: 'grid', gap: 12, padding: '0 22px 20px' }}
          onSubmit={event => { event.preventDefault(); submit() }}
        >
          <label className="visually-hidden" htmlFor="prompt-input">{title}</label>
          <input
            id="prompt-input"
            className="rename-input"
            style={{ fontSize: 14 }}
            value={value}
            placeholder={placeholder}
            autoFocus
            onFocus={event => event.currentTarget.select()}
            onChange={event => setValue(event.target.value)}
          />
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            <button type="button" className="btn" onClick={onClose}>Cancel</button>
            <button type="submit" className="btn primary"
              disabled={!allowEmpty && !trimmed}>{submitLabel}</button>
          </div>
        </form>
      </div>
    </div>
  )
}
