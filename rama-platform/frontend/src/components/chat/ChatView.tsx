import { Fragment, useEffect, useMemo, useState } from 'react'
import { useVirtualizer } from '@tanstack/react-virtual'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import Message from './Message'
import Composer from '../composer/Composer'
import ObjectLibrary from './ObjectLibrary'
import SelectionToolbar from './SelectionToolbar'
import ChatFind from './ChatFind'
import Icon from '../common/Icon'
import { INLINE_BANK, SUBJECTS, loadWelcomeBank } from '../../lib/welcome'
import { dayKey, dayLabel } from '../../lib/chat/time'
import { useChatScroll } from '../../lib/chat/useChatScroll'
import { useChatShortcuts } from '../../lib/chat/useChatShortcuts'
import { useStopGeneration } from '../../lib/chat/useStopGeneration'
import { useSendQueueFlusher } from '../../lib/chat/useSendQueueFlusher'
import { useStreamAnnouncements } from '../../lib/chat/useStreamAnnouncements'

// Fisher–Yates shuffle; a fresh deal on every visit, chip click and 5-minute tick.
function shuffled<T>(items: T[]): T[] {
  const out = [...items]
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[out[i], out[j]] = [out[j], out[i]]
  }
  return out
}

const PER_TOPIC = 12
const ALL_COUNT = 24
const MAX_CHIPS = 45
const RESHUFFLE_MS = 5 * 60 * 1000

function Welcome({ onPick }: { onPick: (q: string) => void }) {
  const [topic, setTopic] = useState('All')
  const [tick, setTick] = useState(0)
  const [questionBank, setQuestionBank] = useState<Record<string, string[]>>(INLINE_BANK)
  const [topics, setTopics] = useState<string[]>([
    ...SUBJECTS, ...Object.keys(INLINE_BANK).filter(name => !SUBJECTS.includes(name)),
  ])

  useEffect(() => {
    let active = true
    void loadWelcomeBank().then(bank => {
      if (!active) return
      setQuestionBank(bank.questionBank)
      setTopics(bank.topics)
    }).catch(() => undefined)
    return () => { active = false }
  }, [])

  // Re-deal the visible questions every 5 minutes while the welcome screen is up.
  useEffect(() => {
    const id = setInterval(() => setTick(n => n + 1), RESHUFFLE_MS)
    return () => clearInterval(id)
  }, [])

  const { pool, empty } = useMemo(() => {
    void tick // re-deal on interval
    if (topic === 'All') {
      const all: [string, string][] = []
      for (const [t, qs] of Object.entries(questionBank))
        for (const q of qs) all.push([t, q])
      return { pool: shuffled(all).slice(0, ALL_COUNT), empty: all.length === 0 }
    }
    const qs = questionBank[topic] ?? []
    return {
      pool: shuffled(qs.map(q => [topic, q] as [string, string])).slice(0, PER_TOPIC),
      empty: qs.length === 0,
    }
  }, [topic, tick, questionBank])

  const pick = (t: string) => setTopic(t)

  // Chips rotate only on the 5-minute re-deal (or refresh) — picking a topic
  // must not reshuffle the row. The active chip is pinned into view.
  const chips = useMemo(() => {
    void tick
    return shuffled(topics).slice(0, MAX_CHIPS - 1)
  }, [tick, topics])
  const visibleChips = topic !== 'All' && !chips.includes(topic) ? [topic, ...chips] : chips

  return (
    <div className="welcome">
      <h1 className="welcome-h">How can I help you today?</h1>
      <p className="welcome-sub">Chat with your knowledge base — or ask anything below.</p>
      <div className="welcome-chips" role="group" aria-label="Topics">
        {['All', ...visibleChips].map(t => (
          <button key={t} type="button" className={`chip${topic === t ? ' active' : ''}`}
            aria-pressed={topic === t}
            onClick={() => pick(t)}>{t}</button>
        ))}
      </div>
      {empty ? (
        <p className="welcome-sub" style={{ marginTop: 18 }}>Questions for {topic} are coming soon.</p>
      ) : (
        <div className="welcome-grid">
          {pool.map(([t, q]) => (
            <button key={q} type="button" className="qcard" onClick={() => onPick(q)}>
              <span className="qcard-topic">{t}</span>
              <span className="qcard-q">{q}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

const fmt = (iso?: string) =>
  iso ? new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : null

export default function ChatView() {
  const a = useAppActions()
  const st = useAppState(s => ({ activeBranch: s.activeBranch, activeThreadId: s.activeThreadId, branches: s.branches, failedSends: s.failedSends, messages: s.messages, offline: s.offline, prefs: s.prefs, projects: s.projects, retryingFailed: s.retryingFailed, streaming: s.streaming, threads: s.threads }))
  
  const [findOpen, setFindOpen] = useState(false)
  const [drag, setDrag] = useState(false)
  const thread = st.threads.find(item => item.id === st.activeThreadId)
  const isEmpty = st.messages.length === 0 && !st.streaming
  const lastRole = st.messages[st.messages.length - 1]?.role
  const stop = useStopGeneration()

  const scroll = useChatScroll({
    threadId: st.activeThreadId,
    ready: st.messages.length > 0,
    count: st.messages.length,
    lastRole,
    streaming: st.streaming,
    reducedMotion: st.prefs.reducedMotion,
  })

  // Virtualized message log: only viewport rows mount, so long threads and
  // per-token stream patches don't reconcile hundreds of messages.
  const virtualizer = useVirtualizer({
    count: st.messages.length,
    getScrollElement: () => scroll.ref.current,
    estimateSize: () => 140,
    overscan: 10,
    getItemKey: index => {
      const m = st.messages[index]
      return m ? (m.clientKey ?? m.id) : index
    },
  })
  useChatShortcuts({ streaming: st.streaming, onStop: stop, onFind: () => setFindOpen(true) })
  useSendQueueFlusher()
  useStreamAnnouncements(st.streaming, st.messages)

  // Failed sends surface as subtle queued rows inside the conversation and
  // auto-send once the connection returns — no banners.
  const pendingSends = st.failedSends.filter(f => f.threadId === st.activeThreadId || f.threadId === null)
  useEffect(() => {
    if (!st.offline) void a.retryFailed()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [st.offline])

  // Re-pin the scroll when the composer grows (wrapping, chips, menus)
  useEffect(() => {
    const chat = scroll.ref.current?.closest('.chat') as HTMLElement | null
    const dock = chat?.querySelector<HTMLElement>('.composer-wrap')
    if (!chat || !dock) return
    const ro = new ResizeObserver(() => {
      chat.style.setProperty('--composer-h', `${Math.round(dock.getBoundingClientRect().height)}px`)
      scroll.stickIfPinned()
    })
    ro.observe(dock)
    return () => ro.disconnect()
  }, [scroll.ref, scroll.stickIfPinned])

  const projectName = thread?.projectId ? st.projects.find(project => project.id === thread.projectId)?.name ?? 'a project' : null
  const started = st.messages[0]?.createdAt ?? thread?.updatedAt
  const last = st.messages[st.messages.length - 1]?.createdAt ?? thread?.updatedAt

  return (
    <div
      className="chat"
      onDragOver={event => { event.preventDefault(); setDrag(true) }}
      onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setDrag(false) }}
      onDrop={event => {
        event.preventDefault(); setDrag(false)
        if (event.dataTransfer.files.length) window.dispatchEvent(new CustomEvent('atlas-files', { detail: Array.from(event.dataTransfer.files) }))
      }}
    >
      {drag && (
        <div className="drop-overlay">
          <span className="drop-icon" aria-hidden><Icon name="upload" size={28} /></span>
          <strong>Drop files to add context</strong>
          <span>Files stay attached to this conversation until you send.</span>
        </div>
      )}

      <SelectionToolbar />

      {!isEmpty && (
        <header className="chat-head">
          <div>
            <span className="chat-meta">
              {st.messages.length} messages <i /> {projectName ? `In ${projectName}` : 'Private to this workspace'}
            </span>
            {(started || last) && (
              <span className="chat-meta chat-times">
                <i />Started {fmt(started) ?? '—'}{last && last !== started ? ` · Active ${fmt(last)}` : ''}
              </span>
            )}
          </div>
          <div className="chat-head-actions chat-head-actions-col">
            <button type="button" className="btn ghost icon-btn" aria-label="Toggle Canvas"
              aria-pressed={st.prefs.canvasOpen} onClick={() => a.setPref('canvasOpen', !st.prefs.canvasOpen)}>
              <Icon name="canvas" size={15} /> Canvas
            </button>
            <button type="button" className="btn ghost icon-btn chat-find-btn" aria-label="Find in conversation"
              aria-pressed={findOpen} aria-keyshortcuts="Control+Shift+F Meta+Shift+F" onClick={() => setFindOpen(o => !o)}>
              <Icon name="search" size={15} /> Find
            </button>
          </div>
        </header>
      )}

      <div
        className="chat-scroll edge-fade"
        ref={scroll.ref}
        onScroll={scroll.onScroll}
      >
        <div className="chat-column">
          {!!st.branches.length && (
            <div className="branch-tabs" role="tablist" aria-label="Conversation branches">
              <button className={!st.activeBranch ? 'on' : ''} role="tab" aria-selected={!st.activeBranch} onClick={() => a.setActiveBranch(null)}>Main</button>
              {st.branches.map(branch => (
                <button
                  role="tab"
                  aria-selected={st.activeBranch === branch.id}
                  className={st.activeBranch === branch.id ? 'on' : ''}
                  key={branch.id}
                  onClick={() => a.setActiveBranch(branch.id)}
                >
                  {branch.label}
                </button>
              ))}
            </div>
          )}

          {isEmpty && (
            <Welcome onPick={q => {
              const projectId = st.threads.find(t => t.id === st.activeThreadId)?.projectId ?? ''
              void a.send(q, projectId)
            }} />
          )}

          <div className="chat-log" role="log" aria-label="Conversation messages" aria-live="off">
            <div style={{ height: virtualizer.getTotalSize(), position: 'relative' }}>
              {virtualizer.getVirtualItems().map(vRow => {
                const message = st.messages[vRow.index]
                if (!message) return null
                const index = vRow.index
                const day = dayKey(message.createdAt)
                const prevDay = index > 0 ? dayKey(st.messages[index - 1].createdAt) : null
                const newDay = day != null && day !== prevDay
                return (
                  <div
                    key={message.clientKey ?? message.id}
                    data-index={index}
                    ref={virtualizer.measureElement}
                    style={{ position: 'absolute', top: 0, left: 0, width: '100%', transform: `translateY(${vRow.start}px)` }}
                  >
                    {newDay && <div className="date-sep" role="separator" aria-label={dayLabel(message.createdAt)}><span>{dayLabel(message.createdAt)}</span></div>}
                    <Message message={message} index={index} />
                  </div>
                )
              })}
            </div>
            {pendingSends.map((f, i) => (
              <div className="queued-send" role="status" key={`${f.threadId ?? 'new'}-${i}`}>
                <div className="queued-send-q">{f.body}</div>
                <div className="queued-send-meta">
                  {st.retryingFailed && !st.offline
                    ? 'Connecting…'
                    : st.offline
                      ? 'Queued — will send when you’re back online'
                      : 'Not sent — tap to retry'}
                  {!st.retryingFailed && (
                    <button type="button" className="text-button" onClick={() => void a.retryFailed()}>Retry</button>
                  )}
                </div>
              </div>
            ))}
          </div>
          <ObjectLibrary />
        </div>
      </div>

      {scroll.unseen && !isEmpty && (
        <button type="button" className="scroll-btn" onClick={scroll.scrollToBottom}>
          <Icon name="arrow-down" size={13} /> {st.streaming ? 'New response below' : 'New messages'}
        </button>
      )}
      {!scroll.unseen && !scroll.atBottom && !isEmpty && (
        <button type="button" className="scroll-btn" onClick={scroll.scrollToBottom} aria-label="Scroll to latest">
          <Icon name="arrow-down" size={13} /> Latest
        </button>
      )}

      <ChatFind open={findOpen} onClose={() => setFindOpen(false)} scopeRef={scroll.ref} reducedMotion={st.prefs.reducedMotion} />
      <Composer />
    </div>
  )
}
