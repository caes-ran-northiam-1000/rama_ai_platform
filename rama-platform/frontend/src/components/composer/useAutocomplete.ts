/**
 * useAutocomplete — manages slash command and @mention autocomplete for the
 * composer textarea. Handles option computation, keyboard navigation, and
 * lazy-loading of chat tools.
 */
import { useState, useMemo, useCallback, useEffect, useRef } from 'react'
import { api } from '../../lib/api/client'
import { SLASH_COMMANDS, MAX_MENU_OPTIONS, MAX_MENTION_OPTIONS, AUTOCOMPLETE_DEBOUNCE_MS } from './constants'
import type { MenuOption, ChatTool } from './types'

interface UseAutocompleteOptions {
  value: string
  onApply: (newValue: string) => void
  mentionPool: string[]
  templates: { id: string; label: string; body: string }[]
  textareaRef: React.RefObject<HTMLTextAreaElement | null>
}

interface UseAutocompleteReturn {
  options: MenuOption[]
  menuOpen: boolean
  activeIndex: number
  setActiveIndex: (index: number) => void
  choose: (index: number) => void
  handleKeyDown: (event: React.KeyboardEvent<HTMLTextAreaElement>) => boolean
  dismiss: () => void
  resetIndex: () => void
}

export function useAutocomplete({
  value,
  onApply,
  mentionPool,
  templates,
  textareaRef,
}: UseAutocompleteOptions): UseAutocompleteReturn {
  const [chatTools, setChatTools] = useState<ChatTool[]>([])
  const [toolsLoaded, setToolsLoaded] = useState(false)
  const [menuIndex, setMenuIndex] = useState(0)
  const [menuDismissed, setMenuDismissed] = useState(false)
  const [debouncedValue, setDebouncedValue] = useState(value)

  // Debounce the value used for autocomplete filtering
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedValue(value), AUTOCOMPLETE_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [value])

  // Reset menu state when value changes
  useEffect(() => {
    setMenuIndex(0)
    setMenuDismissed(false)
  }, [debouncedValue])

  // Lazy-load chat tools only when user types /tool or /
  useEffect(() => {
    if (!toolsLoaded && (debouncedValue.startsWith('/tool') || debouncedValue === '/')) {
      setToolsLoaded(true)
      void api.chat.listTools()
        .then((r: { tools?: ChatTool[] }) => setChatTools(r.tools ?? []))
        .catch(() => setChatTools([]))
    }
  }, [debouncedValue, toolsLoaded])

  // Compute autocomplete options
  const options = useMemo<MenuOption[]>(() => {
    const v = debouncedValue

    // Slash menu only while typing the command word itself (or a tool name),
    // so Enter sends normally once the command has a space after it.
    const toolMatch = v.match(/^\/tool\s+(\S*)$/)
    if (toolMatch) {
      const q = toolMatch[1].toLowerCase()
      return chatTools
        .filter(t => t.name.toLowerCase().includes(q))
        .slice(0, MAX_MENU_OPTIONS)
        .map(t => ({
          id: `tool-${t.name}`,
          label: `/tool ${t.name}`,
          hint: t.description,
          apply: () => `/tool ${t.name} `,
        }))
    }

    const slash = v.match(/^\/(\S*)$/)
    if (slash) {
      const q = slash[1].toLowerCase()
      const out: MenuOption[] = SLASH_COMMANDS
        .filter(c => c.includes(q))
        .map(c => ({ id: `cmd-${c}`, label: `/${c}`, apply: () => `/${c} ` }))
      if ('tool'.includes(q)) {
        out.push({ id: 'cmd-tool', label: '/tool', hint: 'Run a capability', apply: () => '/tool ' })
      }
      templates
        .filter(t => t.label.toLowerCase().includes(q))
        .forEach(t => out.push({ id: `tpl-${t.id}`, label: t.label, hint: 'template', apply: () => t.body }))
      return out
    }

    // @mention — not inside e-mail addresses
    const mention = v.match(/(?:^|\s)@([^@\n]*)$/)
    if (mention) {
      const q = mention[1].toLowerCase()
      return mentionPool
        .filter(item => item.toLowerCase().includes(q))
        .slice(0, MAX_MENTION_OPTIONS)
        .map((item, i) => ({
          id: `mention-${i}`,
          label: `@${item}`,
          apply: (val: string) => val.replace(/(^|\s)@([^@\n]*)$/, (_m, pre: string) => `${pre}@${item} `),
        }))
    }

    return []
  }, [debouncedValue, chatTools, templates, mentionPool])

  const menuOpen = !menuDismissed && options.length > 0
  const activeIndex = Math.min(menuIndex, Math.max(options.length - 1, 0))

  const choose = useCallback((index: number) => {
    const option = options[index]
    if (!option) return
    onApply(option.apply(value))
    textareaRef.current?.focus()
  }, [options, value, onApply])

  /**
   * Handle keyboard navigation for the autocomplete menu.
   * Returns true if the event was consumed (preventing default behavior).
   */
  const handleKeyDown = useCallback((event: React.KeyboardEvent<HTMLTextAreaElement>): boolean => {
    if (event.nativeEvent.isComposing) return false

    if (menuOpen) {
      if (event.key === 'ArrowDown') {
        event.preventDefault()
        setMenuIndex((activeIndex + 1) % options.length)
        return true
      }
      if (event.key === 'ArrowUp') {
        event.preventDefault()
        setMenuIndex((activeIndex - 1 + options.length) % options.length)
        return true
      }
      if (event.key === 'Enter' || event.key === 'Tab') {
        event.preventDefault()
        choose(activeIndex)
        return true
      }
      if (event.key === 'Escape') {
        event.preventDefault()
        setMenuDismissed(true)
        return true
      }
    }

    return false
  }, [menuOpen, activeIndex, options.length, choose])

  const dismiss = useCallback(() => setMenuDismissed(true), [])
  const resetIndex = useCallback(() => { setMenuIndex(0); setMenuDismissed(false) }, [])

  return {
    options,
    menuOpen,
    activeIndex,
    setActiveIndex: setMenuIndex,
    choose,
    handleKeyDown,
    dismiss,
    resetIndex,
  }
}
