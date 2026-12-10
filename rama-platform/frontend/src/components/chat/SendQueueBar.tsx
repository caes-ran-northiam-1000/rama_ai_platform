import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { sendQueue, useSendQueue } from '../../lib/chat/sendQueue'
import { announce } from '../../lib/chat/announcer'
import Icon from '../common/Icon'

/** Messages typed while Rama is still answering. Rendered inside the composer shell. */
export default function SendQueueBar() {
  const a = useAppActions()
  const st = useAppState(s => ({ activeThreadId: s.activeThreadId, drafts: s.drafts, streaming: s.streaming }))
  
  const key = st.activeThreadId ?? 'new'
  const { items, paused } = useSendQueue(key)
  if (!items.length) return null

  const edit = (id: string) => {
    const item = sendQueue.take(id)
    if (!item) return
    const current = st.drafts[key] ?? ''
    a.setDraft(key, current ? `${current}\n\n${item.text}` : item.text)
    announce('Queued message moved back to the composer.')
  }
  const sendNow = (id: string) => {
    sendQueue.promote(id)
    sendQueue.resume()
    if (st.streaming) a.stop() // the flusher sends it as soon as the stream has ended
  }

  return (
    <section className={`queue-bar${paused ? ' paused' : ''}`} aria-label="Queued messages">
      <header>
        <strong>{paused ? 'Queue paused' : `${items.length} queued`}</strong>
        <span className="queue-hint">{paused ? 'Generation was stopped.' : 'Sends automatically when the response finishes.'}</span>
        <span className="queue-spacer" />
        {paused && <button type="button" className="text-button" onClick={sendQueue.resume}>Resume</button>}
        <button type="button" className="text-button" onClick={() => { sendQueue.clear(key); announce('Queue cleared.') }}>Clear</button>
      </header>
      <ol>
        {items.map((m, i) => (
          <li key={m.id}>
            <span className="queue-n" aria-hidden>{i + 1}</span>
            <span className="queue-text" title={m.text}>{m.text}</span>
            <button type="button" aria-label={`Send queued message ${i + 1} now`} title="Send now (stops the current response)" onClick={() => sendNow(m.id)}><Icon name="send" size={14} /></button>
            <button type="button" aria-label={`Edit queued message ${i + 1}`} title="Edit" onClick={() => edit(m.id)}><Icon name="edit" size={14} /></button>
            <button type="button" aria-label={`Remove queued message ${i + 1}`} title="Remove" onClick={() => sendQueue.remove(m.id)}><Icon name="close" size={14} /></button>
          </li>
        ))}
      </ol>
    </section>
  )
}
