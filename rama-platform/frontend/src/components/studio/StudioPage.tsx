import { useEffect, useMemo, useState } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import StudioDocuments from './StudioDocuments'
import StudioImageGeneration from './StudioImageGeneration'
import { resourcesApi, type StudioResource, type ResourceType } from '../../lib/studio/resources'

// Studio IA (MA report 01): Overview | Create | Explore | Resources | Execute | Review
// Canonical owners stay canonical — Studio links/embeds, never duplicates stores.
const sections = ['Overview', 'Create', 'Explore', 'Resources', 'Execute', 'Review'] as const
type Section = (typeof sections)[number]

// Resource types per MA spec — local drafts clearly labeled until a
// backend resource contract exists.
const RESOURCE_TYPES = [
  'directions', 'suggestions', 'code blocks', 'code templates', 'recipes',
  'prompts', 'templates', 'guides', 'examples', 'checklists', 'workflows',
  'reports', 'research notes', 'knowledge resources', 'documents',
] as const

function HonestNote({ children }: { children: React.ReactNode }) {
  return <p className="panel-note">{children}</p>
}

export default function StudioPage() {
  const { sources, artifacts, projects, messages, threads, memories, reports, missions } = useAppState(s => ({
    sources: s.sources, artifacts: s.artifacts, projects: s.projects, messages: s.messages,
    threads: s.threads, memories: s.memories, reports: s.reports, missions: s.missions,
  }))
  const { setView } = useAppActions()
  const [section, setSection] = useState<Section>('Overview')
  useEffect(() => { void resourcesApi.list().then(setResources) }, [])
  const [query, setQuery] = useState('')
  const [typeFilter, setTypeFilter] = useState<string>('all')
  const [resources, setResources] = useState<StudioResource[]>([])
  const [openRes, setOpenRes] = useState<StudioResource | null>(null)
  const [newType, setNewType] = useState<ResourceType>('directions')
  const [newTitle, setNewTitle] = useState('')
  const [newBody, setNewBody] = useState('')
  const refreshRes = () => { void resourcesApi.list().then(setResources) }

  const coverage = useMemo(() => {
    const total = sources.length
    const cited = new Set(messages.flatMap(m => m.citations ?? []).map(c => c.sourceId)).size
    return { total, cited, pct: total ? Math.round(cited / total * 100) : 0 }
  }, [sources, messages])

  // Deterministic, explainable suggestions — derived only from real state.
  const suggestions = useMemo(() => {
    const out: { text: string; why: string }[] = []
    if (coverage.total > coverage.cited)
      out.push({ text: 'Review uncited sources', why: `${coverage.total - coverage.cited} of ${coverage.total} sources have never been cited in chat` })
    if (memories.length === 0)
      out.push({ text: 'Add a memory', why: 'No saved memories — the assistant has no persistent context yet' })
    if (missions.length === 0)
      out.push({ text: 'Start a mission', why: 'No active missions — durable multi-step work lives in Missions' })
    if (reports.length === 0)
      out.push({ text: 'Generate a report', why: 'No saved reports — reports summarize real workspace state' })
    if (artifacts.length > 0)
      out.push({ text: 'Open recent artifacts', why: `${artifacts.length} artifact(s) already produced in chat` })
    return out
  }, [coverage, memories, missions, reports, artifacts])

  const q = query.trim().toLowerCase()
  const resourceMatches = (label: string) => !q || label.toLowerCase().includes(q)

  return (
    <div className="page">
      <h1 className="page-title">Studio</h1>
      <p className="page-sub">Create, explore, organize, execute and review reusable resources — built on Rama's canonical workspaces.</p>

      <div className="panel-tabs" role="tablist" aria-label="Studio sections">
        {sections.map(s => (
          <button key={s} role="tab" aria-selected={section === s}
            className={`panel-tab ${section === s ? 'active' : ''}`}
            onClick={() => setSection(s)}>{s}</button>
        ))}
      </div>

      {section === 'Overview' && (
        <>
          <div className="stat-row">
            <div className="stat-card"><strong>{coverage.cited}/{coverage.total}</strong><span>sources cited</span><div className="health-meter"><i style={{ width: `${coverage.pct}%` }} /></div></div>
            <div className="stat-card"><strong>{sources.length}</strong><span>sources</span></div>
            <div className="stat-card"><strong>{projects.length}</strong><span>projects</span></div>
            <div className="stat-card"><strong>{artifacts.length}</strong><span>artifacts</span></div>
            <div className="stat-card"><strong>{threads.length}</strong><span>conversations</span></div>
          </div>

          <h2 className="section-title">Suggested next steps</h2>
          {suggestions.length === 0
            ? <HonestNote>Nothing to suggest — your workspace is fully caught up.</HonestNote>
            : suggestions.map((s, i) => (
              <div key={i} className="workspace-row">
                <span>{s.text}</span>
                <span className="workspace-owner muted xs">{s.why}</span>
              </div>
            ))}
          <HonestNote>Suggestions are deterministic, derived from real workspace state — not AI-generated.</HonestNote>

          <h2 className="section-title">Recent</h2>
          {artifacts.slice(0, 5).map(a => (
            <div key={a.id} className="workspace-row"><span>{a.title}</span><span className="workspace-owner muted xs">artifact</span></div>
          ))}
          {artifacts.length === 0 && <HonestNote>No artifacts yet — they appear here after chat produces them.</HonestNote>}
        </>
      )}

      {section === 'Create' && (
        <>
          <HonestNote>
            Documents are canonical and backend-persisted via <code>/api/v5/documents</code>.
            Code blocks, prompts, templates and recipes are local drafts until a backend
            resource contract exists — they are labeled as such and never presented as durable.
          </HonestNote>
          <StudioDocuments />
          <StudioImageGeneration />
          <h2 className="section-title">Local drafts (browser-only)</h2>
          <HonestNote>
            Code templates, prompts, recipes and directions you sketch here stay in this
            browser session. Promote-to-durable requires a backend resource type — not yet available.
          </HonestNote>
          <div className="card-grid">
            {(['code template', 'prompt', 'recipe', 'direction'] as const).map(k => (
              <div key={k} className="card">
                <h3 style={{ textTransform: 'capitalize' }}>{k}</h3>
                <p className="panel-note">Local draft — not persisted server-side.</p>
                <div className="source-actions"><button className="btn" disabled>New {k} (draft)</button></div>
              </div>
            ))}
          </div>
        </>
      )}

      {section === 'Explore' && (
        <>
          <HonestNote>
            Research runs in the canonical Research workspace with durable missions,
            scoped retrieval and claim-level evidence. Studio surfaces entry points only.
          </HonestNote>
          <div className="card-grid">
            <div className="card"><h3>Research missions</h3><p className="panel-note">Scoped investigations with citations and reports — owned by Research.</p><div className="source-actions"><button className="btn" onClick={() => setView('research')}>Open Research</button></div></div>
            <div className="card"><h3>Knowledge graph</h3><p className="panel-note">Real relationship graph requires a backend graph service — not yet available. The previous illustrative graph was removed rather than faked.</p></div>
            <div className="card"><h3>Sources &amp; Library</h3><p className="panel-note">{sources.length} sources indexed — browse, capture and search in Rama library.</p><div className="source-actions"><button className="btn" onClick={() => setView('sources')}>Open Rama library</button></div></div>
            <div className="card"><h3>Shelf</h3><p className="panel-note">Provisional knowledge items with review/promotion — canonical store, not duplicated here.</p><div className="source-actions"><button className="btn" onClick={() => setView('shelf')}>Open Shelf</button></div></div>
            <div className="card"><h3>Memory &amp; Personal Context</h3><p className="panel-note">{memories.length} saved item(s) — inspect, correct, export and delete in Shelf's context panel.</p><div className="source-actions"><button className="btn" onClick={() => setView('shelf')}>Open Context</button></div></div>
          </div>
        </>
      )}

      {section === 'Resources' && (
        <>
          <div className="inline-form" style={{ maxWidth: 480 }}>
            <input className="input" value={query} placeholder="Search resources…"
              onChange={e => setQuery(e.target.value)} aria-label="Search resources" />
          </div>
          <div className="tag-cloud" role="group" aria-label="Resource type filter">
            <button className={`tag-chip ${typeFilter === 'all' ? 'active' : ''}`} onClick={() => setTypeFilter('all')}>all</button>
            {RESOURCE_TYPES.filter(t => resourceMatches(t)).map(t => (
              <button key={t} className={`tag-chip ${typeFilter === t ? 'active' : ''}`}
                onClick={() => setTypeFilter(typeFilter === t ? 'all' : t)}>{t}</button>
            ))}
          </div>
          <HonestNote>
            Resources marked <strong>durable</strong> are server-persisted and owner-scoped
            (requires <code>v5.studio_resources</code>); <strong>local draft</strong> items
            live only in this browser.
          </HonestNote>

          {openRes ? (
            <div className="card" style={{ maxWidth: 720 }}>
              <div className="inline-form">
                <input className="input" value={openRes.title}
                  onChange={e => void resourcesApi.update(openRes.id, { title: e.target.value }).then(u => { if (u) setOpenRes(u); refreshRes() })}
                  aria-label="Resource title" />
                <button className="btn" onClick={() => setOpenRes(null)}>Back</button>
                <button className="btn" onClick={() => void resourcesApi.togglePin(openRes.id).then(() => resourcesApi.get(openRes.id)).then(u => { if (u) setOpenRes(u); refreshRes() })}>{openRes.pinned ? 'Unpin' : 'Pin'}</button>
                <button className="btn" onClick={() => { void navigator.clipboard?.writeText(openRes.content).catch(() => {}); }}>Copy content</button>
                <button className="btn" onClick={() => void resourcesApi.duplicate(openRes.id).then(d => { if (d) { setOpenRes(d); refreshRes() } })}>Duplicate</button>
                <button className="btn" onClick={() => void resourcesApi.remove(openRes.id).then(() => { setOpenRes(null); refreshRes() })}>Delete</button>
              </div>
              <p className="panel-note">{openRes.type} · {openRes.durable ? 'durable' : 'local draft'} · updated {new Date(openRes.updatedAt).toLocaleString()}</p>
              {(openRes.type === 'code blocks' || openRes.type === 'code templates') && (
                <select value={openRes.language ?? 'text'} aria-label="Language"
                  onChange={e => void resourcesApi.update(openRes.id, { language: e.target.value }).then(u => { if (u) setOpenRes(u); refreshRes() })}>
                  {['text','python','typescript','javascript','react','sql','shell','swift','json','markdown'].map(l => <option key={l}>{l}</option>)}
                </select>
              )}
              <textarea className="input" style={{ width: '100%', minHeight: 220,
                fontFamily: (openRes.type === 'code blocks' || openRes.type === 'code templates') ? 'monospace' : 'inherit' }}
                value={openRes.content}
                onChange={e => void resourcesApi.update(openRes.id, { content: e.target.value }).then(u => { if (u) setOpenRes(u) })}
                aria-label="Resource content" />
              {['directions','recipes','guides','checklists','workflows'].includes(openRes.type) && openRes.content.trim() && (
                <div className="card" style={{ marginTop: 8 }}>
                  <h3 className="card-title">Steps preview</h3>
                  <ol>{openRes.content.split('\n').filter(l => l.trim()).map((l, i) => <li key={i}>{l.replace(/^\d+[.)]\s*/, '')}</li>)}</ol>
                </div>
              )}
            </div>
          ) : (
            <>
              <div className="inline-form" style={{ maxWidth: 640 }}>
                <select value={newType} onChange={e => setNewType(e.target.value as ResourceType)} aria-label="New resource type">
                  {RESOURCE_TYPES.map(t => <option key={t} value={t}>{t}</option>)}
                </select>
                <input className="input" value={newTitle} placeholder="Title"
                  onChange={e => setNewTitle(e.target.value)} aria-label="New resource title" />
                <button className="btn primary" disabled={!newTitle.trim()}
                  onClick={() => {
                    void resourcesApi.create({ type: newType, title: newTitle.trim(), description: '', content: newBody, tags: [], pinned: false })
                      .then(r => { setNewTitle(''); setNewBody(''); setOpenRes(r); refreshRes() })
                  }}>Create</button>
              </div>
              <textarea className="input" style={{ width: '100%', minHeight: 60, marginTop: 8 }}
                value={newBody} placeholder="Initial content (markdown / code / steps) — optional"
                onChange={e => setNewBody(e.target.value)} aria-label="Initial content" />

              {resources.length === 0 && <HonestNote>No resources yet — create one above.</HonestNote>}
              <div className="card-grid">
                {resources
                  .filter(r => typeFilter === 'all' || r.type === typeFilter)
                  .filter(r => !q || r.title.toLowerCase().includes(q) || r.content.toLowerCase().includes(q))
                  .map(r => (
                    <div key={r.id} className="card">
                      <h3>{r.pinned ? '📌 ' : ''}{r.title}</h3>
                      <p className="panel-note" style={{ textTransform: 'capitalize' }}>{r.type} · {r.durable ? 'durable' : 'local draft'}</p>
                      <div className="source-actions">
                        <button className="btn" onClick={() => setOpenRes(r)}>Open</button>
                        <button className="btn" onClick={() => void resourcesApi.remove(r.id).then(refreshRes)}>Delete</button>
                      </div>
                    </div>
                  ))}
              </div>
            </>
          )}
        </>
      )}

      {section === 'Execute' && (
        <>
          <HonestNote>
            Missions are canonical and durable — managed in the Missions workspace with
            real lifecycle (queue/run/block/approve/complete). Studio links, never duplicates.
          </HonestNote>
          <div className="card-grid">
            <div className="card"><h3>Active missions</h3><p className="panel-note">{missions.filter(m => m.status === 'active').length} running</p><div className="source-actions"><button className="btn" onClick={() => setView('missions')}>Open Missions</button></div></div>
            <div className="card"><h3>Workflows &amp; procedures</h3><p className="panel-note">Step-by-step directions become executable when a mission contract exists — currently planned local drafts.</p></div>
          </div>
        </>
      )}

      {section === 'Review' && (
        <>
          <HonestNote>
            Reports and artifacts carry real provenance. Revision history exists for
            Documents (backend revisions); generated previews are labeled as such.
          </HonestNote>
          <h2 className="section-title">Reports</h2>
          {reports.length === 0 && <HonestNote>No saved reports yet.</HonestNote>}
          <div className="card-grid">
            {reports.map(r => (
              <div key={r.id} className="card"><h3>{r.title}</h3><p>{r.kind} · {r.schedule}</p><small>{r.lastGenerated ? `Last generated ${new Date(r.lastGenerated).toLocaleString()}` : 'Never generated'}</small></div>
            ))}
          </div>
          <h2 className="section-title">Artifacts</h2>
          {artifacts.length === 0 && <HonestNote>No artifacts yet.</HonestNote>}
          {artifacts.slice(0, 10).map(a => (
            <div key={a.id} className="workspace-row"><span>{a.title}</span><span className="workspace-owner muted xs">{a.kind ?? 'artifact'}</span></div>
          ))}
        </>
      )}
    </div>
  )
}
