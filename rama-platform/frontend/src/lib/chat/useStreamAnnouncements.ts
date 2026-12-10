import { useEffect, useRef } from 'react'
import type { ChatMessage } from '../../types'
import { announce } from './announcer'

/** Screen-reader status for streaming: started, finished (with size), stopped or failed. */
export function useStreamAnnouncements(streaming: boolean, messages: ChatMessage[]) {
  const prev = useRef(streaming)

  useEffect(() => {
    if (streaming === prev.current) return
    prev.current = streaming
    if (streaming) {
      announce('Rama is responding.')
      return
    }
    const last = [...messages].reverse().find(m => m.role === 'assistant' && !m.tool)
    if (!last) return
    if (last.status === 'error') announce('The response failed.', 'assertive')
    else if (last.incomplete) announce('Response stopped. The text so far is kept.')
    else {
      const words = (last.content.match(/\S+/g) ?? []).length
      const src = last.sources?.length ? `, ${last.sources.length} sources` : ''
      announce(`Response complete. ${words} words${src}. Press Alt plus Up Arrow to read it.`)
    }
  }, [streaming, messages])
}
