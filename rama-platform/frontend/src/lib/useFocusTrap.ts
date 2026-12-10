import { useEffect, useRef, type RefObject } from 'react'

/**
 * Shared dialog behaviour:
 *  - moves focus into the dialog when it opens
 *  - keeps Tab / Shift+Tab inside it
 *  - calls `onEscape` on Escape (and stops the event so global handlers
 *    such as the AppShell Escape handler don't double-fire)
 *  - restores focus to whatever was focused before it opened
 *
 * Traps are stacked: when a confirm dialog opens on top of the command
 * palette, only the top-most trap reacts to the keyboard.
 *
 * Usage:
 *   const ref = useFocusTrap<HTMLDivElement>({ onEscape: onClose })
 *   return <div ref={ref} role="dialog" aria-modal="true" ...>
 *
 * Mark the element that should receive initial focus with `data-autofocus`
 * (e.g. the Cancel button of a destructive confirm), or pass `initialFocus`
 * as a CSS selector. Otherwise the first focusable element is used.
 */

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

const stack: symbol[] = []

function focusables(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    el =>
      !el.closest('[inert]') &&
      el.getClientRects().length > 0 &&
      getComputedStyle(el).visibility !== 'hidden',
  )
}

export interface FocusTrapOptions {
  /** Set false to disable the trap without unmounting (default true). */
  active?: boolean
  /** Called when Escape is pressed while this trap is on top. */
  onEscape?: () => void
  /** Return focus to the previously focused element on close (default true). */
  restoreFocus?: boolean
  /** CSS selector inside the dialog to focus first. */
  initialFocus?: string
}

export function useFocusTrap<T extends HTMLElement = HTMLDivElement>(
  options: FocusTrapOptions = {},
): RefObject<T> {
  const { active = true, restoreFocus = true, initialFocus } = options
  const ref = useRef<T>(null)
  const escapeRef = useRef(options.onEscape)
  escapeRef.current = options.onEscape

  useEffect(() => {
    if (!active) return
    const root = ref.current
    if (!root) return

    const id = Symbol('focus-trap')
    stack.push(id)
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null

    // Initial focus — respect anything inside the dialog that already grabbed
    // focus itself (e.g. an <input autoFocus>).
    if (!root.contains(document.activeElement)) {
      const target =
        (initialFocus ? root.querySelector<HTMLElement>(initialFocus) : null) ??
        root.querySelector<HTMLElement>('[data-autofocus]') ??
        focusables(root)[0]
      if (target) target.focus({ preventScroll: true })
      else {
        root.tabIndex = -1
        root.focus({ preventScroll: true })
      }
    }

    const onKey = (event: KeyboardEvent) => {
      if (stack[stack.length - 1] !== id) return // a newer dialog is on top

      if (event.key === 'Escape') {
        if (event.defaultPrevented || !escapeRef.current) return
        event.preventDefault()
        event.stopPropagation()
        escapeRef.current()
        return
      }
      if (event.key !== 'Tab') return

      const items = focusables(root)
      if (!items.length) {
        event.preventDefault()
        root.focus()
        return
      }
      const first = items[0]
      const last = items[items.length - 1]
      const current = document.activeElement
      if (!root.contains(current)) {
        event.preventDefault()
        first.focus()
      } else if (event.shiftKey && current === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && current === last) {
        event.preventDefault()
        first.focus()
      }
    }

    // Capture phase so we run before page-level handlers.
    document.addEventListener('keydown', onKey, true)

    return () => {
      document.removeEventListener('keydown', onKey, true)
      const at = stack.indexOf(id)
      if (at >= 0) stack.splice(at, 1)
      if (restoreFocus && previous && document.contains(previous)) {
        previous.focus({ preventScroll: true })
      }
    }
  }, [active, restoreFocus, initialFocus])

  return ref
}
