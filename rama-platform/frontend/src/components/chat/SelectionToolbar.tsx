import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import { announce } from '../../lib/chat/announcer'
import { dispatchDocumentInsert, quoteMarkdown } from '../../lib/export/fromSelection'
import Icon from '../common/Icon'
import './flow-branching.css'

interface SelectionAnchor {
  text: string
  messageId: string
  threadId: string
  rect: DOMRect
}

interface ToolbarPosition {
  left: number
  top: number
  placement: 'above' | 'below'
}

const MIN_SELECTION_LENGTH = 3
const TOOLBAR_WIDTH = 390
const TOOLBAR_HEIGHT = 46
const VIEWPORT_PADDING = 10

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

function getSelectionPosition(rect: DOMRect): ToolbarPosition {
  const left = clamp(
    rect.left + rect.width / 2 - TOOLBAR_WIDTH / 2,
    VIEWPORT_PADDING,
    Math.max(VIEWPORT_PADDING, window.innerWidth - TOOLBAR_WIDTH - VIEWPORT_PADDING),
  )
  const hasRoomAbove = rect.top >= TOOLBAR_HEIGHT + 18
  const placement = hasRoomAbove ? 'above' : 'below'
  return {
    left,
    top: placement === 'above' ? rect.top - TOOLBAR_HEIGHT - 9 : rect.bottom + 9,
    placement,
  }
}

function normalizeSelection(text: string): string {
  return text.replace(/\\u00a0/g, ' ').trim()
}

function quoteBlock(text: string): string {
  return text.split('\n').map(line => `> ${line}`).join('\n')
}

function shortTitle(text: string, limit = 80): string {
  const normalized = text.replace(/\s+/g, ' ').trim()
  return normalized.length > limit ? `${normalized.slice(0, limit - 1)}…` : normalized
}

export default function SelectionToolbar() {
  const app = useAppActions()
  const st = useAppState(s => ({ messages: s.messages, threads: s.threads }))
  
  const [anchor, setAnchor] = useState<SelectionAnchor | null>(null)
  const [position, setPosition] = useState<ToolbarPosition | null>(null)
  const selectionFrame = useRef<number | null>(null)

  const hide = () => {
    setAnchor(null)
    setPosition(null)
  }

  const readSelection = () => {
    const selection = window.getSelection()
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
      hide()
      return
    }
    const text = normalizeSelection(selection.toString())
    if (text.length < MIN_SELECTION_LENGTH) {
      hide()
      return
    }
    const range = selection.getRangeAt(0)
    const commonNode = range.commonAncestorContainer
    const element = commonNode instanceof Element ? commonNode : commonNode.parentElement
    const article = element?.closest<HTMLElement>('article.message[data-msg-id][data-role="assistant"]')
    if (!article) {
      hide()
      return
    }
    const messageId = article.dataset.msgId
    const threadId = article.dataset.threadId
    if (!messageId || !threadId) {
      hide()
      return
    }
    const rect = range.getBoundingClientRect()
    if (!rect.width && !rect.height) {
      hide()
      return
    }
    setAnchor({ text, messageId, threadId, rect })
    setPosition(getSelectionPosition(rect))
  }

  useEffect(() => {
    const onSelectionChange = () => {
      if (selectionFrame.current !== null) cancelAnimationFrame(selectionFrame.current)
      selectionFrame.current = requestAnimationFrame(readSelection)
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      hide()
      window.getSelection()?.removeAllRanges()
    }
    document.addEventListener('selectionchange', onSelectionChange)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('selectionchange', onSelectionChange)
      document.removeEventListener('keydown', onKeyDown)
      if (selectionFrame.current !== null) cancelAnimationFrame(selectionFrame.current)
    }
  }, [])

  useLayoutEffect(() => {
    if (!anchor) return
    const updatePosition = () => {
      const selection = window.getSelection()
      if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
        hide()
        return
      }
      const rect = selection.getRangeAt(0).getBoundingClientRect()
      if (!rect.width && !rect.height) {
        hide()
        return
      }
      setAnchor(current => current ? { ...current, rect } : current)
      setPosition(getSelectionPosition(rect))
    }
    window.addEventListener('scroll', updatePosition, true)
    window.addEventListener('resize', updatePosition)
    return () => {
      window.removeEventListener('scroll', updatePosition, true)
      window.removeEventListener('resize', updatePosition)
    }
  }, [anchor])

  const preparePrompt = (instruction: string, includeQuote = true) => {
    if (!anchor) return
    const quoted = includeQuote ? `\n\nSelected passage:\n${quoteBlock(anchor.text)}` : ''
    app.setDraft(anchor.threadId, `${instruction}${quoted}`)
    hide()
    window.getSelection()?.removeAllRanges()
    requestAnimationFrame(() => {
      document.querySelector<HTMLTextAreaElement>('.composer textarea')?.focus()
    })
    announce('Prepared a prompt from the selected passage.')
  }

  const createTask = () => {
    if (!anchor) return
    const title = shortTitle(anchor.text, 120)
    const projectId = st.threads.find(thread => thread.id === anchor.threadId)?.projectId
    app.requestConfirm({
      title: 'Create a task from this passage?',
      detail: `The selected passage will become a task: “${title}”`,
      confirmLabel: 'Create task',
      run: async () => {
        const created = await app.createTask(title, projectId)
        if (created) announce('Task created from the selected passage.')
      },
    })
    hide()
    window.getSelection()?.removeAllRanges()
  }

  const createArtifact = async () => {
    if (!anchor) return
    const sourceMessage = st.messages.find(message =>
      message.id === anchor.messageId || message.serverId === anchor.messageId,
    )
    if (!sourceMessage) {
      app.showToast('The source message is no longer available.')
      hide()
      return
    }
    const selectedArtifactMessage = {
      ...sourceMessage,
      content: `# Selected passage\n\n${anchor.text}`,
    }
    await app.createArtifactFromMessage(selectedArtifactMessage, 'document')
    announce('Created a document from the selected passage.')
    hide()
    window.getSelection()?.removeAllRanges()
  }

  if (!anchor || !position) return null

  const addToDocument = () => {
    if (!anchor) return
    const source = st.threads.find(thread => thread.id === anchor.threadId)?.title ?? 'Conversation'
    dispatchDocumentInsert(quoteMarkdown(anchor.text, source))
    announce('Added the selected passage to the open document.')
    hide()
    window.getSelection()?.removeAllRanges()
  }

  const actions = [
    { id: 'rewrite', label: 'Rewrite', icon: 'edit' as const, onClick: () => preparePrompt('Rewrite the selected passage. Preserve its meaning and factual claims, but improve its expression.') },
    { id: 'tighten', label: 'Tighten', icon: 'refresh' as const, onClick: () => preparePrompt('Tighten the selected passage. Remove repetition and unnecessary words without losing important meaning.') },
    { id: 'challenge', label: 'Challenge', icon: 'branch' as const, onClick: () => preparePrompt('Critically examine the selected passage. Identify hidden assumptions, weak reasoning, counterarguments and evidence that could disprove it.') },
    { id: 'task', label: 'Task', icon: 'check' as const, onClick: createTask },
    { id: 'artifact', label: 'Artifact', icon: 'shelf' as const, onClick: () => void createArtifact() },
    { id: 'to-document', label: 'To document', icon: 'edit' as const, onClick: addToDocument },
  ]

  return (
    <div
      className={`sel-toolbar sel-toolbar-${position.placement}`}
      role="toolbar"
      aria-label="Actions for selected passage"
      style={{ position: 'fixed', left: position.left, top: position.top }}
      onMouseDown={event => event.preventDefault()}
      onPointerDown={event => event.stopPropagation()}
    >
      {actions.map(action => (
        <button key={action.id} type="button" title={action.label} aria-label={action.label} onClick={action.onClick}>
          <Icon name={action.icon} size={14} />
          <span>{action.label}</span>
        </button>
      ))}
      <button
        type="button"
        className="sel-toolbar-close"
        aria-label="Dismiss selection actions"
        title="Dismiss"
        onClick={() => {
          hide()
          window.getSelection()?.removeAllRanges()
        }}
      >
        <Icon name="close" size={14} />
      </button>
    </div>
  )
}
