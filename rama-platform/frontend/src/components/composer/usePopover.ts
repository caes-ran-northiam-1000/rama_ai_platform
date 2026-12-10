/**
 * usePopover — manages open/close state for a popover with outside-click
 * dismissal, Escape-to-close, focus management, and optional arrow-key
 * navigation for menu items.
 */
import { useEffect, useRef, useState } from 'react'

interface UsePopoverOptions {
  /** Enable arrow-key navigation between [role="menuitem"] elements. */
  arrowNav?: boolean
}

interface UsePopoverReturn {
  open: boolean
  setOpen: (open: boolean | ((prev: boolean) => boolean)) => void
  wrapRef: React.RefObject<HTMLDivElement>
  btnRef: React.RefObject<HTMLButtonElement>
}

export function usePopover({ arrowNav = false }: UsePopoverOptions = {}): UsePopoverReturn {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  const btnRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return

    const onDown = (event: PointerEvent) => {
      if (!wrapRef.current?.contains(event.target as Node)) setOpen(false)
    }

    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation()
        setOpen(false)
        btnRef.current?.focus()
        return
      }
      if (!arrowNav || (event.key !== 'ArrowDown' && event.key !== 'ArrowUp')) return

      const items = Array.from(
        wrapRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? [],
      )
      if (!items.length) return

      event.preventDefault()
      const at = items.indexOf(document.activeElement as HTMLButtonElement)
      const next = event.key === 'ArrowDown'
        ? (at + 1) % items.length
        : (at - 1 + items.length) % items.length
      items[next].focus()
    }

    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)

    // Focus the first focusable element on open
    const focusSelector = arrowNav
      ? '[role="menuitem"]:not(:disabled)'
      : 'select, input, button'
    wrapRef.current?.querySelector<HTMLElement>(focusSelector)?.focus()

    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open, arrowNav])

  return { open, setOpen, wrapRef, btnRef }
}
