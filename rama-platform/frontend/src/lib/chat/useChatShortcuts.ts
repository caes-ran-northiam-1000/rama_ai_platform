import { useEffect, useRef } from 'react'

interface Options { streaming: boolean; onStop: () => void; onFind: () => void }

const OVERLAYS = '[role="dialog"], [aria-modal="true"], .menu-pop, [role="listbox"], .msg-edit, .find-bar'

/**
 * Conversation-level shortcuts (document scope; React handlers run first, so
 * anything that already handled the key via preventDefault wins):
 *   Esc               stop generating (only when nothing else is open)
 *   Ctrl/⌘+Shift+F    find in conversation
 *   Alt+↑ / Alt+↓     move between messages (focuses the message)
 */
export function useChatShortcuts({ streaming, onStop, onFind }: Options) {
  const live = useRef({ streaming, onStop, onFind })

  useEffect(() => { live.current = { streaming, onStop, onFind } })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing) return
      const { streaming: s, onStop: stop, onFind: find } = live.current

      if (e.key === 'Escape' && s && !document.querySelector(OVERLAYS)) {
        const target = e.target as HTMLElement | null
        const typing = !!target && (/^(input|textarea|select)$/i.test(target.tagName) || target.isContentEditable)
        if (typing && !(target instanceof HTMLTextAreaElement && target.closest('.composer'))) return
        e.preventDefault(); stop(); return
      }
      if ((e.metaKey || e.ctrlKey) && e.shiftKey && !e.altKey && e.key.toLowerCase() === 'f') {
        e.preventDefault(); find(); return
      }
      if (e.altKey && !e.shiftKey && !e.metaKey && !e.ctrlKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
        const list = Array.from(document.querySelectorAll<HTMLElement>('.chat-column article.message'))
        if (!list.length) return
        e.preventDefault()
        const current = (document.activeElement as HTMLElement | null)?.closest('article.message') as HTMLElement | null
        const at = current ? list.indexOf(current) : -1
        const next = e.key === 'ArrowUp' ? (at < 0 ? list.length - 1 : Math.max(0, at - 1)) : Math.min(list.length - 1, at + 1)
        list[next]?.focus()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])
}
