import { useState } from 'react'
import type { ChatMessage } from '../../types'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import { announce } from '../../lib/chat/announcer'
import Icon from '../common/Icon'
import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
import './flow-branching.css'

interface BranchForkControlsProps {
  message: ChatMessage
  index: number
}

export default function BranchForkControls({ message, index }: BranchForkControlsProps) {
  const app = useAppActions()
  const [menuOpen, setMenuOpen] = useState(false)

  const isUser = message.role === 'user'
  const isComplete = message.status === 'complete'
  const messageId = message.serverId ?? message.id
  const options = message.branchOptions ?? []
  const currentOptionIndex = options.findIndex(option => option.messageId === messageId)
  const hasPager = options.length > 1 && currentOptionIndex >= 0
  const canBranch = isComplete && !!message.serverId && !!message.threadId

  const continueFromHere = async () => {
    if (!canBranch) {
      app.showToast('This message is not synced yet, so it cannot be branched.')
      return
    }
    await app.branchFrom(message.serverId!)
    announce('Conversation continuation point changed. Earlier branches remain available.')
  }

  const branchIntoNewChat = async () => {
    if (!canBranch) {
      app.showToast('This message is not synced yet, so it cannot be branched.')
      return
    }
    setMenuOpen(false)
    await app.branchIntoNewChat(message.serverId!)
  }

  const editPrompt = () => {
    if (!isUser) return
    app.startEdit(message)
    setMenuOpen(false)
    announce('Prompt copied into the composer for editing.')
  }

  const switchTo = async (direction: -1 | 1) => {
    const nextIndex = currentOptionIndex + direction
    const next = options[nextIndex]
    if (!next) return
    await app.switchBranch(next.tipId)
    announce(`Switched to alternative ${nextIndex + 1} of ${options.length}.`)
  }

  return (
    <div className="branch-controls" role="group" aria-label="Conversation branching">
      {hasPager && (
        <div className="branch-pager" aria-label="Alternative responses">
          <button type="button" aria-label="Previous alternative" title="Previous alternative" disabled={currentOptionIndex <= 0} onClick={() => void switchTo(-1)}>
            <Icon name="chevron-left" size={14} />
          </button>
          <span aria-live="polite">{currentOptionIndex + 1} / {options.length}</span>
          <button type="button" aria-label="Next alternative" title="Next alternative" disabled={currentOptionIndex >= options.length - 1} onClick={() => void switchTo(1)}>
            <Icon name="chevron-right" size={14} />
          </button>
        </div>
      )}

      <DropdownMenu.Root open={menuOpen} onOpenChange={setMenuOpen}>
        <DropdownMenu.Trigger asChild>
          <button type="button" className="branch-menu-trigger" aria-label="Branch options" title="Branch options">
            <Icon name="branch" size={14} />
            <span>Branch</span>
            <Icon name="chevron-down" size={12} />
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="branch-menu" align="end" sideOffset={6} aria-label="Branch options">
            {isUser && (
              <DropdownMenu.Item onSelect={editPrompt}>
                <Icon name="edit" size={15} />
                <span><strong>Edit prompt</strong><small>Prefill the composer with this message</small></span>
              </DropdownMenu.Item>
            )}
            <DropdownMenu.Item disabled={!canBranch} onSelect={() => void continueFromHere()}>
              <Icon name="arrow-right" size={15} />
              <span><strong>Continue from here</strong><small>Preserve later turns on their existing branch</small></span>
            </DropdownMenu.Item>
            <DropdownMenu.Item disabled={!canBranch} onSelect={() => void branchIntoNewChat()}>
              <Icon name="copy" size={15} />
              <span><strong>Branch into new chat</strong><small>Create a separate conversation from this point</small></span>
            </DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
    </div>
  )
}
