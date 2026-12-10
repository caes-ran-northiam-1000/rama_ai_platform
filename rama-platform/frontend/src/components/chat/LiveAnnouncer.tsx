import { useEffect, useState } from 'react'
import { subscribeAnnouncer } from '../../lib/chat/announcer'

/** Mount once at the app root. Everything announced via announce() is spoken from here. */
export default function LiveAnnouncer() {
  const [polite, setPolite] = useState('')
  const [assertive, setAssertive] = useState('')

  useEffect(() => subscribeAnnouncer((message, priority) => {
    const set = priority === 'assertive' ? setAssertive : setPolite
    set('') // clear first so identical messages are re-announced
    window.setTimeout(() => set(message), 40)
  }), [])

  return (
    <>
      <div className="visually-hidden" role="status" aria-live="polite" aria-atomic="true">{polite}</div>
      <div className="visually-hidden" role="alert" aria-live="assertive" aria-atomic="true">{assertive}</div>
    </>
  )
}
