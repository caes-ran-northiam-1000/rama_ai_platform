import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import SourcePreview from '../sources/SourcePreview'
import { FeedbackPanel } from '../chat/FeedbackPanel'
import StreamingMarkdown from '../chat/StreamingMarkdown'
import '../chat/fences'
import Icon from '../common/Icon'
import { intakeSources, type IntakeSource } from '../../lib/intake/intake'
import type { Artifact } from '../../types'

const TABS = ['Sources', 'Evidence', 'Insights', 'Artifacts', 'Tasks'] as const
type Tab = typeof TABS[number]

// kinds produced by the chat block toolbar (createBlockArtifact)
const BLOCK_ARTIFACT_KINDS = new Set<Artifact['kind']>(['chart', 'diagram', 'image', 'dataset'])
// kinds whose fenced `content` re-renders as a live rich block
const RENDERABLE_KINDS = new Set<Artifact['kind']>(['chart', 'diagram'])

const SOURCE_STATUS_LABEL: Record<string, string> = {
  proposed: 'Registered', registered: 'Registered', captured: 'Captured',
  imported: 'Imported', indexed: 'Indexed', ready: 'Ready',
  failed: 'Failed', error: 'Error', archived: 'Archived',
  queued: 'Queued', running: 'Running', processing: 'Processing',
}

function ArtifactCard({ artifact }: { artifact: Artifact }) {
  const a = useAppActions()
  const st = useAppState(s => ({ activeSourceId: s.activeSourceId, activeThreadId: s.activeThreadId, artifacts: s.artifacts, feedbackFor: s.feedbackFor, messages: s.messages, projects: s.projects, rightOpen: s.rightOpen, rightWidth: s.rightWidth, savedInsights: s.savedInsights, sources: s.sources, tasks: s.tasks }))
  
  const isBlock = artifact.spec != null && BLOCK_ARTIFACT_KINDS.has(artifact.kind)
  const openInChat = artifact.threadId
    ? () => { void a.openThread(artifact.threadId!).then(() => a.setView('chat')).catch(() => a.showToast('That conversation could not be opened.')) }
    : null
  return <article className="source-card">
    <div className="source-card-title">{artifact.title}</div>
    <div className="source-card-meta">{artifact.kind} · {artifact.versions?.length ?? 1} version(s){isBlock ? ' · saved block' : ''}</div>
    {isBlock && RENDERABLE_KINDS.has(artifact.kind)
      ? <div className="artifact-preview"><StreamingMarkdown source={artifact.content} live={false} /></div>
      : <pre className="source-card-body">{artifact.content.slice(0, 900)}</pre>}
    {isBlock && !RENDERABLE_KINDS.has(artifact.kind) && artifact.spec &&
      <pre className="source-card-body artifact-spec">{JSON.stringify(artifact.spec, null, 2).slice(0, 600)}</pre>}
    {isBlock && openInChat && <button className="text-button" onClick={openInChat}>Open in chat <span aria-hidden>↗</span></button>}
  </article>
}

export default function RightPanel() {
  const a = useAppActions()
  const st = useAppState(s => ({ activeSourceId: s.activeSourceId, activeThreadId: s.activeThreadId, artifacts: s.artifacts, feedbackFor: s.feedbackFor, messages: s.messages, projects: s.projects, rightOpen: s.rightOpen, rightWidth: s.rightWidth, savedInsights: s.savedInsights, sources: s.sources, tasks: s.tasks }))
  
  const [tab, setTab] = useState<Tab>('Sources')
  const [sources, setSources] = useState<IntakeSource[] | null>(null)
  const [sourcesErr, setSourcesErr] = useState(false)
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')

  useEffect(() => {
    const handler = () => { setTab('Evidence'); a.setRight(true) }
    window.addEventListener('atlas-research', handler)
    return () => window.removeEventListener('atlas-research', handler)
  }, [a.setRight])

  const loadSources = useCallback(async () => {
    setSourcesErr(false)
    const res = await intakeSources.list()
    if (res.ok) setSources(res.value)
    else { setSources([]); setSourcesErr(true) }
  }, [])

  useEffect(() => { void loadSources() }, [loadSources])
  // refresh when the panel is opened or the sources surface changes underneath
  useEffect(() => { if (st.rightOpen) void loadSources() }, [st.rightOpen, loadSources])

  const statuses = useMemo(
    () => Array.from(new Set((sources ?? []).map(s => s.status).filter(Boolean))).sort(),
    [sources])

  const filtered = useMemo(() => {
    const needle = search.trim().toLowerCase()
    return (sources ?? []).filter(s =>
      (!needle || `${s.name} ${s.uri} ${s.kind}`.toLowerCase().includes(needle))
      && (statusFilter === 'all' || s.status === statusFilter))
  }, [sources, search, statusFilter])

  const panelRef = useRef<HTMLElement>(null)

  // Close on outside click — the panel is a transient inspector, not a modal.
  useEffect(() => {
    if (!st.rightOpen) return
    const onPointerDown = (event: PointerEvent) => {
      const el = event.target as HTMLElement | null
      if (!el) return
      if (panelRef.current?.contains(el)) return
      if (el.closest('.resize-handle')) return
      a.setRight(false)
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [st.rightOpen, a.setRight])

  const assistantMessages = st.messages.filter(message => message.role === 'assistant')
  const last = assistantMessages[assistantMessages.length - 1]

  if (!st.rightOpen) return null

  const openSources = () => { a.setView('sources'); if (window.innerWidth <= 900) a.setRight(false) }

  return <aside ref={panelRef} className="right-panel" style={{ '--panel-width': `${st.rightWidth}px` } as React.CSSProperties} aria-label="Research panel">
    {(st.feedbackFor || st.activeSourceId) && (
      <div className="rp-head">
        <span className="rp-head-title">{st.feedbackFor ? 'Send feedback' : 'Source reader'}</span>
        <button
          className="icon-btn"
          onClick={() => { a.closeSource(); a.closeFeedback(); a.setRight(false) }}
          aria-label="Close panel"
          title="Close panel"
        >
          <Icon name="close" size={15} />
        </button>
      </div>
    )}
    {st.feedbackFor ? <FeedbackPanel key={st.feedbackFor.id} message={st.feedbackFor} />
    : st.activeSourceId ? (st.sources.some(source => source.id === st.activeSourceId)
      ? <SourcePreview key={st.activeSourceId} />
      : <div className="source-reader"><button className="btn" onClick={a.closeSource}>← All sources</button><p className="muted">Loading source…</p></div>
    ) : <>
      <div className="panel-tabs rp-tabs" role="tablist" aria-label="Research tools">
        {TABS.map(item => <button key={item} role="tab" aria-selected={tab === item} className={`panel-tab ${tab === item ? 'active' : ''}`} onClick={() => setTab(item)}>{item}</button>)}
        <button
          className="panel-tab rp-tab-close"
          onClick={() => { a.closeSource(); a.closeFeedback(); a.setRight(false) }}
          aria-label="Close panel"
          title="Close panel"
        >
          <Icon name="close" size={13} />
        </button>
      </div>
      <div className="panel-body rp-body edge-fade">
        {tab === 'Sources' && <>
          <label className="search source-search"><span className="search-icon" aria-hidden><Icon name="search" size={14} /></span><input className="search-input" type="search" placeholder="Search sources" value={search} onChange={event => setSearch(event.target.value)} aria-label="Search sources" /></label>
          <div className="rp-toolbar">
            <span className="rp-count">{sources === null ? 'Loading…' : `${sources.length} source${sources.length === 1 ? '' : 's'}`}</span>
            <button className="icon-btn" onClick={() => void loadSources()} aria-label="Refresh sources" title="Refresh"><Icon name="refresh" size={14} /></button>
          </div>
          {statuses.length > 1 && (
            <label className="rp-filter-inline"><span>Status</span>
              <select value={statusFilter} onChange={event => setStatusFilter(event.target.value)} aria-label="Filter by status">
                <option value="all">Any status</option>
                {statuses.map(status => <option key={status} value={status}>{SOURCE_STATUS_LABEL[status] ?? status}</option>)}
              </select>
            </label>
          )}
          {sourcesErr && <div className="warn-banner">Could not load sources — the Intake service did not respond.</div>}
          {filtered.length ? filtered.map(source => <article key={source.source_id} className="source-card rp-src">
            <div className="rp-src-top"><strong>{source.name || source.uri}</strong><span className={`status-pill ${source.status === 'error' ? 'low' : 'medium'}`}>{SOURCE_STATUS_LABEL[source.status] ?? source.status}</span></div>
            <div className="source-domain">{source.kind}{source.uri !== source.name ? ` · ${source.uri}` : ''}</div>
            {source.last_error && <p className="muted" style={{ fontSize: 12 }}>{source.last_error}</p>}
            <div className="source-actions"><button className="btn" onClick={openSources}>Open in Rama library</button></div>
          </article>) : <div className="empty-inline">
            <strong>{sources === null ? 'Loading sources…' : 'No sources found.'}</strong>
            <span>{sources === null ? 'Fetching your registered documents.' : 'Change the search or filters, or add sources in the Sources workspace.'}</span>
            {sources !== null && <button className="btn" onClick={openSources}>Open Rama library</button>}
          </div>}
        </>}

        {tab === 'Evidence' && <>
          {last?.citations?.length ? last.citations.map((citation, index) => <div className="evidence-row" key={citation.id}><div><strong>Reference {index + 1}</strong><p>{citation.quote ?? citation.title}</p><span className="source-domain">{citation.publisher ?? 'Unknown publisher'} · {citation.confidence}</span></div><button className="btn" onClick={() => a.openSource(citation.sourceId, citation.quote)}>Open source</button></div>) : <div className="empty-inline"><strong>No citations in the latest reply.</strong><span>Ask a source-grounded question or choose a citation from a previous response.</span></div>}
          <p className="panel-footnote">Citation presence is not the same as independent verification.</p>
        </>}

        {tab === 'Insights' && <>
          {st.savedInsights.length ? st.savedInsights.map((insight, index) => <article className="insight-card" key={`${index}-${insight.slice(0, 24)}`}><p>{insight}</p><button className="text-button" onClick={() => { a.setDraft(st.activeThreadId ?? 'new', `Continue working from this saved insight:\n\n${insight}`); a.setView('chat') }}>Continue from insight <span aria-hidden>↗</span></button></article>) : <div className="empty-inline"><strong>Your insight library is empty.</strong><span>Select a passage in a response and choose “Save insight”.</span></div>}
        </>}

        {tab === 'Artifacts' && <>{st.artifacts.length ? st.artifacts.map(artifact => <ArtifactCard key={artifact.id} artifact={artifact} />) : <div className="empty-inline"><strong>No artifacts saved yet.</strong><span>Create a brief, table or checklist from an assistant response, or pin a chart/diagram block in chat.</span></div>}</>}

        {tab === 'Tasks' && <>{st.tasks.length ? st.tasks.map(task => <article key={task.id} className="source-card task-panel-card"><div className="source-card-title">{task.title}</div><div className="source-card-meta">{task.status} · {st.projects.find(project => project.id === task.projectId)?.name ?? 'Workspace'} · {task.owner ?? 'Unassigned'}</div><select className="input" value={task.status} onChange={event => a.moveTask(task.id, event.target.value as typeof task.status)} aria-label={`Task status for ${task.title}`}><option value="todo">To do</option><option value="doing">In progress</option><option value="done">Done</option></select></article>) : <div className="empty-inline"><strong>No tasks in your workspace.</strong><span>Create tasks from selected text or a project board.</span></div>}</>}
      </div>
    </>}
  </aside>
}
