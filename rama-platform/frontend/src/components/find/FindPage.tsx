import { useMemo, useState } from 'react'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import PromptDialog from '../common/PromptDialog'
import type { ChatThread } from '../../types'

type ItemKind = 'Chat' | 'Project' | 'Source' | 'Deliverable' | 'Task' | 'Decision' | 'Risk' | 'Message'
interface Row { key: string; kind: ItemKind; id: string; title: string; detail: string; thread?: ChatThread; run: () => void }

export default function FindPage() {
  const a = useAppActions()
  const st = useAppState(s => ({ artifacts: s.artifacts, decisions: s.decisions, messages: s.messages, projects: s.projects, risks: s.risks, sources: s.sources, tasks: s.tasks, threads: s.threads }))
  
  const [renameFor, setRenameFor] = useState<ChatThread | null>(null)
  const [q, setQ] = useState('')
  const [menuFor, setMenuFor] = useState<string | null>(null)
  const needle = q.trim().toLowerCase()

  const recents = useMemo<Row[]>(() => {
    const rows: Row[] = []
    for (const t of [...st.threads].filter(t => !t.archived).sort((x, y) => y.updatedAt.localeCompare(x.updatedAt)).slice(0, 8))
      rows.push({ key: `c-${t.id}`, kind: 'Chat', id: t.id, title: t.title, detail: t.preview || `${t.updatedAt ? new Date(t.updatedAt).toLocaleDateString() : ''}`, thread: t, run: () => void a.openThread(t.id) })
    for (const p of [...st.projects].sort((x, y) => y.updatedAt.localeCompare(x.updatedAt)).slice(0, 6))
      rows.push({ key: `p-${p.id}`, kind: 'Project', id: p.id, title: p.name, detail: p.description || 'Project workspace', run: () => a.setView('projects') })
    for (const s of st.sources.slice(0, 6))
      rows.push({ key: `s-${s.id}`, kind: 'Source', id: s.id, title: s.title, detail: s.excerpt?.slice(0, 90) ?? '', run: () => a.openSource(s.id) })
    for (const art of st.artifacts.slice(0, 4))
      rows.push({ key: `a-${art.id}`, kind: 'Deliverable', id: art.id, title: art.title, detail: art.kind, run: () => a.showToast('Open deliverables from the research panel.') })
    for (const t of st.tasks.slice(0, 4))
      rows.push({ key: `t-${t.id}`, kind: 'Task', id: t.id, title: t.title, detail: t.status, run: () => a.moveTask(t.id, t.status === 'done' ? 'todo' : 'done') })
    return rows
  }, [a])

  const results = useMemo<Row[]>(() => {
    if (!needle) return []
    const out: Row[] = []
    for (const t of st.threads) if (t.title.toLowerCase().includes(needle)) out.push({ key: `c-${t.id}`, kind: 'Chat', id: t.id, title: t.title, detail: t.preview, thread: t, run: () => void a.openThread(t.id) })
    for (const p of st.projects) if (`${p.name} ${p.description}`.toLowerCase().includes(needle)) out.push({ key: `p-${p.id}`, kind: 'Project', id: p.id, title: p.name, detail: p.description, run: () => a.setView('projects') })
    for (const s of st.sources) if (`${s.title} ${s.excerpt} ${s.content ?? ''}`.toLowerCase().includes(needle)) out.push({ key: `s-${s.id}`, kind: 'Source', id: s.id, title: s.title, detail: s.excerpt?.slice(0, 90) ?? '', run: () => a.openSource(s.id) })
    for (const art of st.artifacts) if (`${art.title} ${art.content}`.toLowerCase().includes(needle)) out.push({ key: `a-${art.id}`, kind: 'Deliverable', id: art.id, title: art.title, detail: art.kind, run: () => a.showToast('Open deliverables from the research panel.') })
    for (const t of st.tasks) if (t.title.toLowerCase().includes(needle)) out.push({ key: `t-${t.id}`, kind: 'Task', id: t.id, title: t.title, detail: t.status, run: () => a.moveTask(t.id, t.status === 'done' ? 'todo' : 'done') })
    for (const d of st.decisions) if (`${d.title} ${d.rationale}`.toLowerCase().includes(needle)) out.push({ key: `d-${d.id}`, kind: 'Decision', id: d.id, title: d.title, detail: d.rationale.slice(0, 80), run: () => a.setView('projects') })
    for (const r of st.risks) if (r.title.toLowerCase().includes(needle)) out.push({ key: `r-${r.id}`, kind: 'Risk', id: r.id, title: r.title, detail: r.severity, run: () => a.setView('projects') })
    for (const m of st.messages) if (m.content.toLowerCase().includes(needle)) out.push({ key: `m-${m.id}`, kind: 'Message', id: m.id, title: m.content.slice(0, 70), detail: `${m.role} · current conversation`, run: () => a.setView('chat') })
    return out.slice(0, 60)
  }, [needle, a])

  const rows = needle ? results : recents

  const menuItems = (row: Row): { label: string; danger?: boolean; run: () => void }[] => {
    if (row.kind === 'Chat' && row.thread) {
      const t = row.thread
      return [
        { label: 'Open', run: row.run },
        { label: 'Rename…', run: () => setRenameFor(t) },
        { label: t.pinned ? 'Unpin' : 'Pin', run: () => void a.updateThreadMeta(t.id, { pinned: !t.pinned }) },
        { label: t.archived ? 'Unarchive' : 'Archive', run: () => void a.updateThreadMeta(t.id, { archived: !t.archived }) },
        { label: 'Summarize', run: () => { void a.openThread(t.id).then(() => a.setDraft(t.id, 'Summarize this conversation into key findings, unresolved questions and next actions.')) } },
        { label: 'Delete chat', danger: true, run: () => a.requestConfirm({
          title: `Delete “${t.title}”?`,
          detail: 'This cannot be undone.',
          confirmLabel: 'Delete chat',
          destructive: true,
          run: () => void a.deleteThread(t.id),
        }) },
      ]
    }
    if (row.kind === 'Source') return [{ label: 'Open reader', run: row.run }]
    if (row.kind === 'Project') return [{ label: 'Open projects', run: row.run }]
    if (row.kind === 'Task') return [
      { label: 'Toggle done', run: row.run },
      { label: 'Mark in progress', run: () => a.moveTask(row.id, 'doing') },
    ]
    if (row.kind === 'Deliverable') return [{ label: 'Open workspace', run: row.run }]
    return []
  }

  const badgeClass = (kind: ItemKind) => kind === 'Risk' ? 'error' : kind === 'Decision' ? 'success' : 'info'

  const renderRow = (row: Row) => {
    const items = menuItems(row)
    const open = menuFor === row.key
    return <div key={row.key} className="find-row">
      <button className="find-row-main" onClick={row.run}>
        <span className={`badge ${badgeClass(row.kind)}`}>{row.kind}</span>
        <span className="find-row-text"><strong>{row.title}</strong><span className="find-row-detail">{row.detail}</span></span>
      </button>
      {items.length > 0 && <>
        <button className="icon-btn find-row-menu" aria-label={`Options for ${row.title}`} title="Options" onClick={() => setMenuFor(open ? null : row.key)}>⋯</button>
        {open && <>
          <div className="menu-scrim" onClick={() => setMenuFor(null)} />
          <div className="menu find-menu" role="menu">
            {items.map(item => <button key={item.label} className={`menu-item${item.danger ? ' danger' : ''}`} role="menuitem"
              onClick={() => { setMenuFor(null); item.run() }}>{item.label}</button>)}
          </div>
        </>}
      </>}
    </div>
  }

  const sections: { label: string; kinds: ItemKind[] }[] = [
    { label: 'Conversations', kinds: ['Chat'] },
    { label: 'Projects', kinds: ['Project'] },
    { label: 'Sources', kinds: ['Source'] },
    { label: 'Deliverables & tasks', kinds: ['Deliverable', 'Task'] },
  ]

  return (
    <div className="page">
      <h1 className="page-title">Search everything</h1>
      <p className="page-sub">One query across chats, projects, sources, deliverables, tasks, decisions and risks.</p>
      <input className="input search-hero" autoFocus value={q} placeholder="Search the whole workspace…" onChange={e => setQ(e.target.value)} aria-label="Global search" />
      {needle && <p className="panel-note">{results.length} result(s) for "{q.trim()}"</p>}
      {rows.length > 0 && (needle
        ? <div className="find-list edge-fade">{rows.map(renderRow)}</div>
        : sections.map(section => {
            const sectionRows = rows.filter(r => section.kinds.includes(r.kind))
            if (!sectionRows.length) return null
            return <section key={section.label} className="find-section">
              <div className="sidebar-label find-section-label">{section.label}</div>
              <div className="find-list edge-fade">{sectionRows.map(renderRow)}</div>
            </section>
          })
      )}
      {!rows.length && <p className="panel-note">{needle ? 'Nothing matches. Try a different query.' : 'Nothing here yet — chats, projects, sources and tasks will appear as you use Rama.'}</p>}
      {renameFor && (
        <PromptDialog
          title="Rename conversation"
          initialValue={renameFor.title}
          placeholder="Conversation name"
          submitLabel="Save name"
          onSubmit={title => void a.updateThreadMeta(renameFor.id, { title })}
          onClose={() => setRenameFor(null)}
        />
      )}
    </div>
  )
}
