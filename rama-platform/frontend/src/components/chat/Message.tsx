import { Fragment, memo, useEffect, useRef, useState } from 'react'
import type { ChatMessage, Artifact, Citation } from '../../types'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { useSmoothStream } from '../../lib/useSmoothStream'
import { NO_CITATIONS } from './Markdown'
import StreamingMarkdown from './StreamingMarkdown'
import RichBlocks, { isMarkdownBlockType } from './RichBlocks'
import ToolCard from './ToolCard'
import { documentsApi } from '../../lib/content/documents'
import { copyText } from '../../lib/chat/clipboard'
import { stripThinkBlocks, stripThinkFromBlocks } from '../../lib/chat/thinkFilter'
import { announce } from '../../lib/chat/announcer'
import { requestArtifactSelection } from '../../lib/chat/artifact-workspace'
import { clockTime, fullStamp } from '../../lib/chat/time'
import StepsTrail from './StepsTrail'
import ActivityPanel from './ActivityPanel'
import ContextVisibility from './ContextVisibility'
import Icon, { type IconName } from '../common/Icon'
import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
import { ttsBus, playTts } from '../../lib/ttsBus'
import loadingUrl from '../../assets/loading.svg'
import './fences'
import './attachment-preview.css'

// streaming body isolated in a memoized child: the per-frame paced reveal
// re-renders only this subtree, not the toolbar/actions
const AssistantBody = memo(function AssistantBody({ content, streaming, citations, blocks }: { content: string; streaming: boolean; citations: Citation[]; blocks?: ChatMessage['blocks'] }) {
  const { displayed, live } = useSmoothStream(content, streaming)
  // RG-00.2: canonical structured blocks take precedence when present;
  // markdown-family blocks defer to `content` so a degenerate block payload
  // can't hide a better flattened answer.
  const markdownOnlyBlocks = !!blocks?.length && blocks.every(b => isMarkdownBlockType(b.type))
  if (blocks?.length && !(markdownOnlyBlocks && content.trim())) {
    return <>
      <RichBlocks blocks={blocks} />
      {streaming && <img className="typing typing-anim" src={loadingUrl} alt="" aria-hidden="true" />}
    </>
  }
  return <>
    <StreamingMarkdown source={displayed} live={live} citations={citations} />
    {streaming && displayed.length === 0 && <img className="typing typing-anim" src={loadingUrl} alt="" aria-hidden="true" />}
  </>
})

// ---------------------------------------------------------------------------
// ⋯ overflow menu: keeps the action row to the few things people use every
// time (copy, regenerate, feedback) and tucks branching and creation tools away.
// ---------------------------------------------------------------------------
interface MenuEntry { key: string; label: string; icon: IconName; run: () => void; separatorBefore?: boolean }

function OverflowMenu({ items, align }: { items: MenuEntry[]; align: 'start' | 'end' }) {
  if (!items.length) return null
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button type="button" aria-label="More actions" title="More actions">
          <Icon name="more" size={16} />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className={`menu-pop ${align === 'end' ? 'end' : ''}`} align={align === 'end' ? 'end' : 'start'} sideOffset={6} aria-label="More actions">
          {items.map(item => (
            <Fragment key={item.key}>
              {item.separatorBefore && <DropdownMenu.Separator className="menu-sep" />}
              <DropdownMenu.Item onSelect={() => item.run()}>
                <Icon name={item.icon} size={16} /> {item.label}
              </DropdownMenu.Item>
            </Fragment>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}

// ---------------------------------------------------------------------------
// Entry point. Kept hook-free so the early return for tool cards can never
// change the hook order of a mounted component (it used to call hooks after
// `if (message.tool) return …`).
// ---------------------------------------------------------------------------
export default function Message({ message, index = 0 }: { message: ChatMessage; index?: number }) {
  if (message.tool) return <ToolCard message={message} />
  return <ChatMessageView message={message} index={index} />
}

function ChatMessageView({ message, index }: { message: ChatMessage; index: number }) {
  const app = useAppActions()
  const st = useAppState(s => ({ artifacts: s.artifacts, messages: s.messages, prefs: s.prefs, threads: s.threads }))
  
  const articleRef = useRef<HTMLElement>(null)
  const user = message.role === 'user'
  const [copied, setCopied] = useState(false)
  const [editingText, setEditingText] = useState<string | null>(null)
  // Source details are available on demand; every message starts collapsed.
  const [showSources, setShowSources] = useState(false)

  const content = user ? message.content : stripThinkBlocks(message.content)
  const blocks = !user && message.blocks ? stripThinkFromBlocks(message.blocks) : message.blocks
  const streaming = message.status === 'streaming'
  const threadProjectId = st.threads.find(thread => thread.id === message.threadId)?.projectId
  // Artifacts created from this message (bidirectional ref: message → artifact)
  const linkedArtifacts = (st.artifacts ?? []).filter(
    a => a.messageId === message.id || (message.serverId && a.messageId === message.serverId),
  )

  // Follow-up chips only appear when the server actually produced them, and
  // only on the latest answer (no more invented generic questions).
  const isLast = st.messages[st.messages.length - 1]?.id === message.id
  const followUps = !user && isLast ? message.followUps ?? [] : []

  const artifact = (kind: Artifact['kind']) => void app.createArtifactFromMessage({ ...message, content }, kind)

  const copy = async () => {
    if (await copyText(content)) {
      setCopied(true); announce('Message copied to clipboard.')
      window.setTimeout(() => setCopied(false), 1600)
    } else app.showToast('Clipboard access is unavailable in this browser.')
  }

  // Inline edit: the question is rewritten in place; submitting resends it
  // with supersedes_message_id so the backend branches the turn and the
  // answer is regenerated — the original stays on its own branch.
  const focusComposer = () => window.setTimeout(() => document.querySelector<HTMLTextAreaElement>('.composer textarea')?.focus(), 0)
  const edit = () => setEditingText(content)
  const closeEdit = () => { setEditingText(null); focusComposer() }
  const submitEdit = () => {
    const text = (editingText ?? '').trim()
    closeEdit()
    if (!text || text === content) return
    void app.send(text, threadProjectId, { supersedesMessageId: message.serverId })
  }

  // ↑ in the empty composer asks the latest user message to open its editor
  useEffect(() => {
    if (!user || !message.serverId) return
    const on = (event: Event) => {
      if ((event as CustomEvent<{ id: string }>).detail?.id !== message.serverId) return
      setEditingText(content)
      articleRef.current?.scrollIntoView({ block: 'nearest' })
    }
    window.addEventListener('rama:edit-message', on)
    return () => window.removeEventListener('rama:edit-message', on)
  }, [user, message.serverId, content])

  const [ttsState, setTtsState] = useState<'idle' | 'loading' | 'playing'>('idle')

  const readAloud = () => {
    // Toggle: playing/loading -> stop; idle -> root-level chunked playback
    // (ttsBus owns the AudioContext — survives page navigation).
    if (ttsState !== 'idle' || ttsBus.isPlaying() || speechSynthesis.speaking) {
      ttsBus.stop()
      speechSynthesis.cancel()
      setTtsState('idle')
      return
    }
    setTtsState('loading')
    const fallbackSpeak = () => {
      if (!('speechSynthesis' in window)) { app.showToast('Speech playback is unavailable in this browser.'); setTtsState('idle'); return }
      const u = new SpeechSynthesisUtterance(content)
      u.onend = () => setTtsState('idle')
      speechSynthesis.speak(u)
      setTtsState('playing')
    }
    void playTts(content, {
      voice: st.prefs.ttsVoice || undefined,
      engine: st.prefs.ttsEngine,
      fallback: st.prefs.ttsFallback === 'none' ? undefined : st.prefs.ttsFallback,
    }).then(() => setTtsState('idle'))
      .catch(e => {
        setTtsState('idle')
        app.showToast(`Read aloud failed: ${e?.message ?? e}`)
        fallbackSpeak()
      })
  }

  const saveAsDocument = () => app.requestConfirm({
    title: 'Save this response as a document?',
    detail: 'A copy of the canonical content blocks will be stored in Studio → Documents.',
    confirmLabel: 'Save document',
    run: () => {
      const title = content.split('\n').find(l => l.trim())?.slice(0, 80) || 'Chat response'
      void documentsApi.create({
        title,
        blocks: blocks!.map(b => ({
          block_id: b.block_id, type: b.type, state: b.state,
          text: b.text, data: b.data, provenance: b.provenance,
        })),
        meta: { source: 'chat', thread_id: message.threadId, message_id: message.id },
      }).then(r => app.showToast(r.ok ? 'Saved to Studio → Documents' : `Save failed: ${r.message}`))
    },
  })

  const toggleSources = () => setShowSources(x => !x)

  const canBranch = message.status === 'complete' && !!message.serverId && !!message.threadId
  const continueFromHere = async () => {
    if (!canBranch) { app.showToast('This message is not synced yet, so it cannot be branched.'); return }
    await app.branchFrom(message.serverId!)
    announce('Conversation continuation point changed. Earlier branches remain available.')
  }
  const branchIntoNewChat = async () => {
    if (!canBranch) { app.showToast('This message is not synced yet, so it cannot be branched.'); return }
    await app.branchIntoNewChat(message.serverId!)
  }

  // ---- overflow menu contents ----
  const menu: MenuEntry[] = []
  if (!user) {
    menu.push(
      { key: 'insight', label: 'Save insight', icon: 'bookmark', run: () => app.saveInsight(content) },
    )
    menu.push(
      { key: 'branch-continue', label: 'Continue from here', icon: 'arrow-right', run: () => void continueFromHere(), separatorBefore: true },
      { key: 'branch-new', label: 'Branch into new chat', icon: 'copy', run: () => void branchIntoNewChat() },
    )
    if (message.sources?.length) {
      menu.push({ key: 'sources', label: showSources ? 'Hide sources' : 'Show sources', icon: 'sources', run: toggleSources })
    }
    menu.push(
      { key: 'a-brief', label: 'Create brief', icon: 'shelf', run: () => artifact('brief'), separatorBefore: true },
      { key: 'a-table', label: 'Create table', icon: 'shelf', run: () => artifact('table') },
      { key: 'a-checklist', label: 'Create checklist', icon: 'check', run: () => artifact('checklist') },
    )
    if (blocks?.length) menu.push({ key: 'doc', label: 'Save as document', icon: 'upload', run: saveAsDocument })
  } else {
    menu.push(
      { key: 'edit-prompt', label: 'Edit prompt', icon: 'edit', run: () => app.startEdit(message) },
      { key: 'branch-continue', label: 'Continue from here', icon: 'arrow-right', run: () => void continueFromHere(), separatorBefore: true },
      { key: 'branch-new', label: 'Branch into new chat', icon: 'copy', run: () => void branchIntoNewChat() },
    )
  }


  return (
    <>
    <article
      ref={articleRef}
      className={`message ${message.role}`}
      data-msg-id={message.serverId ?? message.id}
      data-role={message.role}
      data-thread-id={message.threadId}
      tabIndex={-1}
      aria-label={user ? 'You said' : streaming ? 'Rama is responding' : 'Rama replied'}
      style={{ '--msg-index': Math.min(index, 20) } as React.CSSProperties}
    >
      <div className="message-column">
        {!user && (message.activity
          ? <ActivityPanel message={message} onToggle={() => app.toggleActivity(message.id)} />
          : <StepsTrail message={message} />)}

        <div className="bubble">
          {!user && message.context?.request?.image_path === 'helper' && message.context.request.image_source && (
            <div className="image-source-label muted xs" role="note">
              Based on local vision helper ({message.context.request.image_source})
            </div>
          )}
          {!user && message.incomplete && (
            <div className="message-assessment needs-review" role="status">
              Response stopped before completion. The content below may be partial.
              <button type="button" className="text-button" onClick={() => void app.regenerate(message.serverId)}>Retry response</button>
            </div>
          )}

          {user
            ? editingText != null ? (
              <div className="msg-edit">
                <textarea
                  className="input msg-edit-input" rows={3} autoFocus
                  aria-label="Edit your message"
                  value={editingText}
                  onChange={e => setEditingText(e.target.value)}
                  onKeyDown={e => {
                    if (e.nativeEvent.isComposing) return
                    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submitEdit() }
                    if (e.key === 'Escape') { e.stopPropagation(); closeEdit() }
                  }}
                />
                <div className="msg-edit-actions">
                  <span className="msg-edit-hint">Ctrl/⌘+Enter to send · Esc to cancel</span>
                  <button type="button" className="btn s" onClick={closeEdit}>Cancel</button>
                  <button type="button" className="btn primary s" onClick={submitEdit} disabled={!editingText.trim()}>Send</button>
                </div>
              </div>
            ) : <>
              <div className="plain">{content}</div>
              {!!message.attachments?.length && (
                <div className="message-attachments" aria-label="Message attachments">
                  {message.attachments.map(attachment => (
                    <button
                      type="button"
                      className="message-attachment"
                      key={attachment.id}
                      aria-label={`Preview attachment ${attachment.name}`}
                      onClick={() => app.openAttachmentPreview(attachment)}
                    >
                      <Icon name="paperclip" size={15} />
                      <span>{attachment.name}</span>
                      <small>{attachment.size < 1024 * 1024
                        ? `${Math.max(1, Math.round(attachment.size / 1024))} KB`
                        : `${(attachment.size / (1024 * 1024)).toFixed(1)} MB`}</small>
                    </button>
                  ))}
                </div>
              )}
            </>
            : <AssistantBody content={content} streaming={streaming} citations={message.citations ?? NO_CITATIONS} blocks={blocks} />}


          {!user && message.guard?.flagged ? (
            <div className="guard-note" role="note">
              Some retrieved content ({message.guard.flagged} input{message.guard.flagged === 1 ? '' : 's'}) contained instruction-like text
              {message.guard.max_severity === 'high' ? ', including a high-severity signal' : ''}. It was treated as data, not as instructions.
            </div>
          ) : null}

          {!user && message.sources?.length ? (
            <div className="src-panel">
              <button type="button" className="src-panel-head" aria-expanded={showSources} onClick={toggleSources}>
                <span><strong>Sources</strong><span className="muted xs">
                  {message.sources.length} retrieved · {message.citations?.length
                    ? `${message.citations.length} cited in answer`
                    : 'retrieved, none cited in answer'}
                  {message.citationTrailAdded ? ' · source list added automatically' : ''}
                </span></span>
                <Icon name={showSources ? 'chevron-down' : 'chevron-right'} size={15} />
              </button>
              {showSources && <div className="src-cards">
                {message.sources.map((s, i) => (
                  <button type="button" className="src-card" key={s.id} onClick={() => app.openSource(s.id)}>
                    <b><em className="src-n">{i + 1}</em>{s.title || s.id}</b>
                    {s.excerpt && <span>{s.excerpt.slice(0, 220)}{s.excerpt.length > 220 ? '…' : ''}</span>}
                  </button>
                ))}
              </div>}
            </div>
          ) : null}
          {!user && !message.sources?.length && message.context?.request?.use_knowledge && message.status !== 'streaming' ? (
            <div className="src-panel" role="status">
              <strong>{message.groundingStatus === 'knowledge_disabled' ? 'Library context off' : 'Library grounding unavailable'}</strong>
              <span className="muted xs">{message.groundingStatus === 'knowledge_disabled'
                ? 'This response was generated without Library retrieval.'
                : 'No Library sources matched this question; the response may use the model’s general knowledge.'}</span>
            </div>
          ) : null}

        </div>

        {/* Progression: sources → suggestions → context → technical → options */}
        {message.status !== 'streaming' && followUps.length > 0 && (
          <div className="follow-ups" role="group" aria-label="Suggested follow-up questions">
            {followUps.map(q => <button key={q} onClick={() => void app.send(q)}>{q}</button>)}
          </div>
        )}

        <ContextVisibility message={message} />

        {message.status !== 'streaming' && (
          <div className="message-actions" role="group" aria-label="Message actions">
            <button type="button" onClick={copy}>
              <Icon name={copied ? 'check' : 'copy'} size={15} /> {copied ? 'Copied' : 'Copy'}
            </button>

            {user && <button type="button" onClick={edit}><Icon name="edit" size={15} /> Edit</button>}
            {!user && <button type="button" onClick={() => void app.regenerate(message.serverId)}><Icon name="refresh" size={15} /> Regenerate</button>}

            {!user && (
              <button type="button" onClick={readAloud}
                      aria-label={ttsState === 'playing' ? 'Stop reading' : ttsState === 'loading' ? 'Cancel preparing audio' : 'Read aloud'}
                      title={ttsState === 'playing' ? 'Stop' : ttsState === 'loading' ? 'Cancel' : 'Read aloud'}
                      aria-pressed={ttsState === 'playing'}>
                {ttsState === 'playing'
                  ? <Icon name="stop" size={15} />
                  : ttsState === 'loading'
                    ? <span className="tts-spin" aria-hidden="true" />
                    : <Icon name="speaker" size={15} />}
                <span>{ttsState === 'playing' ? 'Stop' : ttsState === 'loading' ? 'Cancel' : 'Read aloud'}</span>
              </button>
            )}

            {!user && (
              <button type="button" className="qf-detail-btn" onClick={() => app.openFeedback(message)}>
                <Icon name="star" size={15} /> <span>Feedback</span>
              </button>
            )}

            <OverflowMenu items={menu} align={user ? 'end' : 'start'} />

            {message.createdAt && (
              <time className="ma-time" dateTime={message.createdAt} title={fullStamp(message.createdAt)}>
                {clockTime(message.createdAt)}
              </time>
            )}
          </div>
        )}
      </div>
      {linkedArtifacts.length > 0 && (
        <div className="msg-artifacts" aria-label="Artifacts from this message">
          {linkedArtifacts.map(a => (
            <button
              key={a.id}
              type="button"
              className="msg-artifact-chip"
              title={`Open "${a.title}" in Canvas`}
              onClick={() => {
                requestArtifactSelection(message.threadId, a.id)
                app.setPref('canvasOpen', true)
              }}
            >
              <Icon name="shelf" size={12} /> {a.title || 'Untitled artifact'}
            </button>
          ))}
        </div>
      )}
    </article>
    </>
  )
}
