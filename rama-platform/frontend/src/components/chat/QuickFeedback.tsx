import { useMemo, useState } from 'react'
import type { ChatMessage } from '../../types'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import { feedbackApi } from '../../lib/api/ramaAdapter'
import { announce } from '../../lib/chat/announcer'
import Icon from '../common/Icon'

const UP = 5     // ❤️ maps to 5/5 on the existing 0–5 feedback scale

/**
 * One-tap ❤️ in the message action row. Posts to the same /api/feedback
 * endpoint as before; the full correction form stays available from the
 * ⋯ menu ("Detailed feedback…").
 */
export default function QuickFeedback({ message }: { message: ChatMessage }) {
  const app = useAppActions()
  const st = useAppState(s => ({ feedbackRatings: s.feedbackRatings, messages: s.messages }))
  
  const rating = st.feedbackRatings[message.id] ?? null
  const [busy, setBusy] = useState(false)

  const question = useMemo(() => {
    const at = st.messages.findIndex(m => m.id === message.id)
    for (let i = (at < 0 ? st.messages.length : at) - 1; i >= 0; i--) {
      if (st.messages[i].role === 'user') return st.messages[i].content
    }
    return ''
  }, [st.messages, message.id])

  const send = async () => {
    if (busy) return
    setBusy(true)
    try {
      await feedbackApi.submit({
        feedback_type: 'rating', question, original_answer: message.content,
        original_rating: UP,
      })
      app.markFeedback(message.id, UP)
      announce('Thanks. Marked as helpful.')
      app.showToast('Thanks — marked as helpful.')
    } catch (e) {
      app.showToast(e instanceof Error ? `Feedback could not be sent: ${e.message}` : 'Feedback could not be sent.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <button type="button" className="qf-btn" aria-pressed={rating != null && rating >= 4} disabled={busy}
      aria-label="Good answer" title="Good answer" onClick={() => void send()}>
      <Icon name="heart" size={15} />
    </button>
  )
}
