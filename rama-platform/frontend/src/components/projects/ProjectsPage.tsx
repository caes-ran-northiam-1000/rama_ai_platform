import { useEffect, useMemo, useRef, useState } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { exportArtifact } from '../../lib/export'
import { missions as execMissions, missionTitle,
  type MissionSummary } from '../../lib/missions/missions'
import type { Task } from '../../types'

const templates = [
  { name: 'Research brief', description: 'Structure evidence into a decision-ready brief.', objective: 'Synthesize the available evidence into a concise, decision-ready brief.' },
  { name: 'Competitor scan', description: 'Compare players across pricing, positioning and strengths.', objective: 'Understand the competitive landscape and identify meaningful differentiation.' },
  { name: 'Decision memo', description: 'Frame options, tradeoffs and a recommendation.', objective: 'Make the decision, alternatives, tradeoffs and rationale explicit.' },
  { name: 'Due diligence', description: 'Track risks, obligations and open questions.', objective: 'Surface material risks, assumptions, dependencies and unanswered questions.' },
]
const columns: { id: Task['status']; label: string; helper: string }[] = [
  { id: 'todo', label: 'To do', helper: 'Queued up' },
  { id: 'doing', label: 'In progress', helper: 'Underway' },
  { id: 'done', label: 'Done', helper: 'Completed' },
]

type ProjectTab = 'Overview' | 'Conversations' | 'Resources' | 'Board' | 'Decisions' | 'Risks' | 'Timeline' | 'Deliverables' | 'Missions'
type ProjectDraft = { objective: string; status: string; nextMilestone: string; keyQuestions: string }
type ProjectSaveState = 'saved' | 'dirty' | 'saving' | 'failed'

function projectDraft(project: { objective?: string; status?: string; nextMilestone?: string; keyQuestions?: string[] }): ProjectDraft {
  return {
    objective: project.objective ?? '',
    status: project.status ?? 'planning',
    nextMilestone: project.nextMilestone ?? '',
    keyQuestions: (project.keyQuestions ?? []).join('\n'),
  }
}

export default function ProjectsPage() {
  const a = useAppActions()
  const st = useAppState(s => ({ artifacts: s.artifacts, decisions: s.decisions, milestones: s.milestones, projectLoadState: s.projectLoadState, projects: s.projects, risks: s.risks, sources: s.sources, tasks: s.tasks, threads: s.threads }))
  
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [openId, setOpenId] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get('project'),
  )
  const [tab, setTab] = useState<ProjectTab>('Overview')
  const [taskTitle, setTaskTitle] = useState('')
  const [decisionTitle, setDecisionTitle] = useState('')
  const [decisionRationale, setDecisionRationale] = useState('')
  const [riskTitle, setRiskTitle] = useState('')
  const [riskMitigation, setRiskMitigation] = useState('')
  const [riskSeverity, setRiskSeverity] = useState<'low' | 'medium' | 'high'>('medium')
  const [riskLikelihood, setRiskLikelihood] = useState<'low' | 'medium' | 'high'>('medium')
  const [milestoneTitle, setMilestoneTitle] = useState('')
  const [milestoneDate, setMilestoneDate] = useState('')
  const [chatToLink, setChatToLink] = useState('')
  const [diff, setDiff] = useState<{ a: string; b: string } | null>(null)
  const [execMissionResult, setExecMissionResult] = useState<{
    projectId: string; items: MissionSummary[] | null; error: string
  } | null>(null)
  const [projectDrafts, setProjectDrafts] = useState<Record<string, ProjectDraft>>({})
  const [projectSaveStates, setProjectSaveStates] = useState<Record<string, ProjectSaveState>>({})
  const projectDraftsRef = useRef(projectDrafts)
  const projectSaveEpochRef = useRef<Record<string, number>>({})

  const visibleProjects = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return st.projects.filter(project => (statusFilter === 'all' || (project.status ?? 'planning') === statusFilter)
      && (!needle || `${project.name} ${project.description} ${project.objective ?? ''}`.toLowerCase().includes(needle)))
  }, [st.projects, query, statusFilter])

  const activeProject = st.projects.find(project => project.id === openId)
  const projectTasks = st.tasks.filter(task => task.projectId === openId)
  const projectDecisions = st.decisions.filter(decision => decision.projectId === openId)
  const projectRisks = st.risks.filter(risk => risk.projectId === openId)
  const projectMilestones = st.milestones.filter(milestone => milestone.projectId === openId)
  const projectArtifacts = st.artifacts.filter(artifact => artifact.projectId === openId)
  const projectThreads = st.threads.filter(thread => thread.projectId === openId && !thread.archived)
  const projectSources = st.sources.filter(source => source.projectId === openId)
  const unlinkedThreads = st.threads.filter(thread => !thread.projectId && !thread.archived)
  const execMissionList = execMissionResult?.projectId === openId ? execMissionResult.items : null
  const execMissionError = execMissionResult?.projectId === openId ? execMissionResult.error : ''

  // Prompt 10 — execution missions linked to this project (real API).
  useEffect(() => {
    if (!openId || tab !== 'Missions') return
    let live = true
    void execMissions.list({ project_id: openId, limit: 100 }).then(r => {
      if (!live) return
      if (r.ok) setExecMissionResult({ projectId: openId, items: r.value.items, error: '' })
      else setExecMissionResult({
        projectId: openId,
        items: null,
        error: r.kind === 'not_found'
          ? 'Missions are unavailable in this environment.' : 'Could not load missions.',
      })
    })
    return () => { live = false }
  }, [openId, tab])
  const activeProjectDraft = activeProject
    ? projectDrafts[activeProject.id] ?? projectDraft(activeProject)
    : null

  const updateProjectDraft = (projectId: string, patch: Partial<ProjectDraft>) => {
    const project = st.projects.find(item => item.id === projectId)
    if (!project) return
    const next = { ...(projectDraftsRef.current[projectId] ?? projectDraft(project)), ...patch }
    projectDraftsRef.current = { ...projectDraftsRef.current, [projectId]: next }
    setProjectDrafts(projectDraftsRef.current)
    setProjectSaveStates(previous => ({ ...previous, [projectId]: 'dirty' }))
  }

  const saveProjectDraft = async (projectId: string) => {
    const project = st.projects.find(item => item.id === projectId)
    if (!project) return
    const snapshot = projectDraftsRef.current[projectId] ?? projectDraft(project)
    const requestId = (projectSaveEpochRef.current[projectId] ?? 0) + 1
    projectSaveEpochRef.current[projectId] = requestId
    setProjectSaveStates(previous => ({ ...previous, [projectId]: 'saving' }))
    const saved = await a.updateProject(projectId, {
      objective: snapshot.objective,
      status: snapshot.status as typeof project.status,
      nextMilestone: snapshot.nextMilestone,
      keyQuestions: snapshot.keyQuestions.split('\n').map(value => value.trim()).filter(Boolean),
    })
    if (projectSaveEpochRef.current[projectId] !== requestId) return
    const unchanged = JSON.stringify(projectDraftsRef.current[projectId] ?? projectDraft(project)) === JSON.stringify(snapshot)
    setProjectSaveStates(previous => ({
      ...previous,
      [projectId]: saved ? (unchanged ? 'saved' : 'dirty') : (unchanged ? 'failed' : 'dirty'),
    }))
  }

  const create = async (projectName: string, projectDescription = '', objective = '') => {
    const cleanName = projectName.trim()
    if (!cleanName) return
    const project = await a.createProject(cleanName, projectDescription)
    if (objective) await a.updateProject(project.id, { objective, status: 'planning' })
    setOpenId(project.id)
    setTab('Overview')
  }

  const addTask = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!openId || !taskTitle.trim()) return
    if (await a.createTask(taskTitle.trim(), openId)) setTaskTitle('')
  }

  const addDecision = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!activeProject || !decisionTitle.trim()) return
    if (await a.addDecision(activeProject.id, { title: decisionTitle.trim(), rationale: decisionRationale.trim(), status: 'open' })) {
      setDecisionTitle('')
      setDecisionRationale('')
    }
  }

  const addRisk = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!activeProject || !riskTitle.trim()) return
    if (await a.addRisk(activeProject.id, { title: riskTitle.trim(), severity: riskSeverity, likelihood: riskLikelihood, mitigation: riskMitigation.trim() })) {
      setRiskTitle('')
      setRiskMitigation('')
      setRiskSeverity('medium')
      setRiskLikelihood('medium')
    }
  }

  const addMilestone = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!activeProject || !milestoneTitle.trim()) return
    if (await a.addMilestone(activeProject.id, { title: milestoneTitle.trim(), date: milestoneDate || undefined, done: false })) {
      setMilestoneTitle('')
      setMilestoneDate('')
    }
  }

  const createProjectChat = async () => {
    if (!activeProject) return
    const thread = await a.newThread()
    await a.setThreadProject(thread.id, activeProject.id)
  }

  const linkProjectChat = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!activeProject || !chatToLink) return
    await a.setThreadProject(chatToLink, activeProject.id)
    setChatToLink('')
  }

  return <div className="page projects-page">
    <header className="page-header-row">
      <div><span className="eyebrow">Plan · decide · deliver</span><h1 className="page-title">Projects</h1><p className="page-sub">A focused home for the work behind your conversations.</p></div>
      <div className="project-header-stat"><strong>{st.projects.length}</strong><span>projects</span></div>
    </header>

    <section className="project-create-panel">
      <div className="create-panel-copy"><span className="create-icon">＋</span><div><strong>Start a new project</strong><p>Bring conversations, tasks and decisions together around one outcome.</p></div></div>
      <form className="project-create-form" onSubmit={event => { event.preventDefault(); void create(name, description); setName(''); setDescription('') }}>
        <input className="input" value={name} onChange={event => setName(event.target.value)} placeholder="Project name" aria-label="Project name" required />
        <input className="input" value={description} onChange={event => setDescription(event.target.value)} placeholder="Short description (optional)" aria-label="Project description" />
        <button className="btn primary" type="submit" disabled={!name.trim()}>Create project</button>
      </form>
    </section>

    <section className="template-section">
      <div className="section-heading"><div><span className="eyebrow">A useful starting point</span><h2>Project templates</h2></div></div>
      <div className="template-grid">{templates.map((template, index) => <button className="template-card" key={template.name} onClick={() => void create(template.name, template.description, template.objective)}>
        <span className="template-number">0{index + 1}</span><span className="template-arrow" aria-hidden>↗</span><strong>{template.name}</strong><p>{template.description}</p>
      </button>)}</div>
    </section>

    <section className="project-list-section">
      <div className="section-heading project-list-heading"><div><span className="eyebrow">Your workspaces</span><h2>All projects <span className="count-pill">{visibleProjects.length}</span></h2></div>
        <div className="project-filters"><input className="input" value={query} onChange={event => setQuery(event.target.value)} placeholder="Search projects" aria-label="Search projects" /><select className="input" value={statusFilter} onChange={event => setStatusFilter(event.target.value)} aria-label="Filter project status"><option value="all">All statuses</option><option value="planning">Planning</option><option value="active">Active</option><option value="review">In review</option><option value="done">Completed</option></select></div>
      </div>
      {st.projectLoadState === 'loading' && <p role="status">Loading projects…</p>}
      {(st.projectLoadState === 'unavailable' || st.projectLoadState === 'error') && <div role="alert" className="empty-inline">
        <strong>{st.projectLoadState === 'unavailable' ? 'Projects are unavailable in this environment.' : 'Could not load projects.'}</strong>
        <span>{st.projects.length ? 'Showing your last-known projects; they have not been replaced by an empty list.' : 'This is a loading failure, not an empty project list.'}</span>
        <button className="btn" type="button" onClick={() => void a.refreshProjects()}>Try again</button>
      </div>}

      {visibleProjects.length ? <div className="project-grid">{visibleProjects.map(project => {
        const countTasks = st.tasks.filter(task => task.projectId === project.id)
        const countSources = st.sources.filter(source => source.projectId === project.id).length
        const countArtifacts = st.artifacts.filter(artifact => artifact.projectId === project.id)
        const isOpen = openId === project.id
        return <article key={project.id} className={`project-card ${isOpen ? 'open' : ''}`}>
          <div className="project-card-top"><span className="project-symbol">▦</span><span className={`status-pill ${(project.status ?? 'planning')}`}>{(project.status ?? 'planning').replace('-', ' ')}</span></div>
          <h3>{project.name}</h3><p>{project.description || 'Add a short description to clarify what this project is working toward.'}</p>
          <div className="project-stats"><span>{project.threadCount} chats</span><span>{countSources} sources</span><span>{countTasks.length} tasks</span><span>{countArtifacts.length} deliverables</span></div>
          <div className="project-card-actions"><button className="btn primary" onClick={() => { setOpenId(isOpen ? null : project.id); setTab('Overview'); setDiff(null) }}>{isOpen ? 'Close workspace' : 'Open workspace'} <span aria-hidden>{isOpen ? '↑' : '→'}</span></button></div>
        </article>
      })}</div> : (st.projectLoadState === 'ready' || st.projects.length > 0) ? <div className="empty-panel project-empty"><span className="empty-icon">▦</span><strong>{query || statusFilter !== 'all' ? 'No projects match these filters.' : 'Nothing on the board yet.'}</strong><p>{query || statusFilter !== 'all' ? 'Try another search or status.' : 'Create a project above, or start with one of the templates.'}</p><button className="btn" onClick={() => { setQuery(''); setStatusFilter('all') }}>Clear filters</button></div> : null}
    </section>

    {activeProject && <section className="project-workspace" aria-label={`${activeProject.name} workspace`}>
      <div className="workspace-heading"><div><span className="eyebrow">Project workspace</span><h2>{activeProject.name}</h2><p>{activeProject.objective || activeProject.description || 'Define an objective to keep the work aligned.'}</p></div><button className="icon-btn" onClick={() => setOpenId(null)} aria-label="Close project workspace">×</button></div>
      <div className="workspace-tabs" role="tablist" aria-label="Project sections">{(['Overview', 'Conversations', 'Resources', 'Board', 'Decisions', 'Risks', 'Timeline', 'Deliverables', 'Missions'] as const).map(section => <button key={section} role="tab" aria-selected={tab === section} className={tab === section ? 'active' : ''} onClick={() => setTab(section)}>{section}{section === 'Conversations' && <small>{projectThreads.length}</small>}{section === 'Resources' && <small>{projectSources.length + projectArtifacts.length}</small>}{section === 'Board' && <small>{projectTasks.length}</small>}{section === 'Decisions' && <small>{projectDecisions.length}</small>}{section === 'Risks' && <small>{projectRisks.length}</small>}{section === 'Missions' && execMissionList ? <small>{execMissionList.length}</small> : null}</button>)}</div>

      {tab === 'Overview' && <div className="workspace-overview-grid">
        <div className="workspace-form-card"><span className="eyebrow">Project brief</span><label>Objective<textarea className="input" rows={3} value={activeProjectDraft?.objective ?? ''} onChange={event => updateProjectDraft(activeProject.id, { objective: event.target.value })} placeholder="What outcome should this project achieve?" /></label><label>Project status<select className="input" value={activeProjectDraft?.status ?? 'planning'} onChange={event => updateProjectDraft(activeProject.id, { status: event.target.value })}>{['planning', 'active', 'review', 'done'].map(status => <option key={status} value={status}>{status === 'review' ? 'In review' : status[0].toUpperCase() + status.slice(1)}</option>)}</select></label><label>Next milestone<input className="input" value={activeProjectDraft?.nextMilestone ?? ''} onChange={event => updateProjectDraft(activeProject.id, { nextMilestone: event.target.value })} placeholder="The next meaningful checkpoint" /></label></div>
        <div className="workspace-form-card"><span className="eyebrow">Questions to resolve</span><label>One question per line<textarea className="input questions-input" rows={6} value={activeProjectDraft?.keyQuestions ?? ''} onChange={event => updateProjectDraft(activeProject.id, { keyQuestions: event.target.value })} placeholder={'What do we know?\nWhat remains uncertain?\nWhat decision is required?'} /></label><div className="workspace-summary"><div><strong>{projectTasks.length}</strong><span>Tasks</span></div><div><strong>{projectDecisions.length}</strong><span>Decisions</span></div><div><strong>{projectRisks.length}</strong><span>Risks</span></div><div><strong>{projectMilestones.length}</strong><span>Milestones</span></div></div></div>
      </div>}
      {tab === 'Overview' && <div className="project-draft-actions">
        <button className="btn primary" type="button" disabled={!activeProject || projectSaveStates[activeProject.id] === 'saving' || (projectSaveStates[activeProject.id] !== 'dirty' && projectSaveStates[activeProject.id] !== 'failed')} onClick={() => activeProject && void saveProjectDraft(activeProject.id)}>Save project overview</button>
        <span aria-live="polite">{activeProject && projectSaveStates[activeProject.id] === 'saving' ? 'Saving…' : activeProject && projectSaveStates[activeProject.id] === 'failed' ? 'Save failed. Your changes are still here.' : activeProject && projectSaveStates[activeProject.id] === 'dirty' ? 'Unsaved changes' : 'Saved'}</span>
      </div>}

      {tab === 'Conversations' && <div className="project-content-stack">
        <div className="workspace-form-card compact-form">
          <span className="eyebrow">Project conversations</span>
          <p>Chats linked here inherit this project’s context and stay accessible from both the project and chat history.</p>
          <button className="btn primary" type="button" onClick={() => void createProjectChat()}>Start project chat</button>
        </div>
        {unlinkedThreads.length > 0 && <form className="workspace-form-card compact-form" onSubmit={linkProjectChat}>
          <label>Link an existing conversation<select className="input" value={chatToLink} onChange={event => setChatToLink(event.target.value)}>
            <option value="">Choose a conversation…</option>
            {unlinkedThreads.map(thread => <option key={thread.id} value={thread.id}>{thread.title}</option>)}
          </select></label>
          <button className="btn" type="submit" disabled={!chatToLink}>Link conversation</button>
        </form>}
        <div className="workspace-record-list">
          {projectThreads.length ? projectThreads.map(thread => <article className="record-card" key={thread.id}>
            <div><strong>{thread.title}</strong><p>{thread.preview || 'No messages yet.'}</p></div>
            <div className="record-actions">
              <button className="btn" type="button" onClick={() => void a.openThread(thread.id)}>Open chat</button>
              <button className="text-button" type="button" onClick={() => void a.setThreadProject(thread.id, undefined)}>Unlink</button>
            </div>
          </article>) : <div className="empty-inline"><strong>No conversations linked yet.</strong><span>Start a project chat or link an existing conversation to keep its context with this work.</span></div>}
        </div>
      </div>}

      {tab === 'Resources' && <div className="workspace-content-grid">
        <div className="workspace-form-card compact-form">
          <span className="eyebrow">Project sources</span>
          {projectSources.length ? projectSources.map(source => <button className="workspace-resource-row" type="button" key={source.id} onClick={() => a.openSource(source.id)}>
            <span><strong>{source.title}</strong><small>{source.type} · {source.publisher || source.url || 'Library source'}</small></span><span aria-hidden>→</span>
          </button>) : <p className="muted">No library sources are linked to this project yet.</p>}
          <button className="btn" type="button" onClick={() => a.setView('sources')}>Open Rama Library</button>
        </div>
        <div className="workspace-form-card compact-form">
          <span className="eyebrow">Project deliverables</span>
          {projectArtifacts.length ? projectArtifacts.map(artifact => <div className="workspace-resource-row" key={artifact.id}>
            <span><strong>{artifact.title}</strong><small>{artifact.kind} · updated {new Date(artifact.updatedAt).toLocaleDateString()}</small></span>
          </div>) : <p className="muted">Saved project deliverables will appear here.</p>}
          <button className="btn" type="button" onClick={() => a.setView('artifacts')}>Open Artifact Library</button>
        </div>
      </div>}

      {tab === 'Board' && <div className="board-wrap">
        <form className="task-create-form" onSubmit={addTask}><input className="input" value={taskTitle} onChange={event => setTaskTitle(event.target.value)} placeholder="Add a task to this project…" aria-label="New task title" /><button className="btn primary" type="submit" disabled={!taskTitle.trim()}>Add task</button></form>
        <div className="board">{columns.map(column => <div key={column.id} className="board-col" onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); const id = event.dataTransfer.getData('text/plain'); if (id) a.moveTask(id, column.id) }}>
          <div className="board-col-head"><div><h4>{column.label}</h4><small>{column.helper}</small></div><span>{projectTasks.filter(task => task.status === column.id).length}</span></div>
          {projectTasks.filter(task => task.status === column.id).map(task => <div key={task.id} className="board-card" draggable onDragStart={event => event.dataTransfer.setData('text/plain', task.id)}>
            <div className="board-card-title">{task.title}</div><small>{task.owner ?? 'Unassigned'}</small><label className="task-move-label">Move to<select className="input task-status-select" value={task.status} onChange={event => a.moveTask(task.id, event.target.value as Task['status'])} aria-label={`Move ${task.title}`}><option value="todo">To do</option><option value="doing">In progress</option><option value="done">Done</option></select></label>
          </div>)}
          {!projectTasks.some(task => task.status === column.id) && <div className="board-empty">No tasks in this column.</div>}
        </div>)}</div>
      </div>}

      {tab === 'Decisions' && <div className="workspace-content-grid">
        <form className="workspace-form-card compact-form" onSubmit={addDecision}><span className="eyebrow">Decision log</span><label>Decision or question<input className="input" value={decisionTitle} onChange={event => setDecisionTitle(event.target.value)} placeholder="What needs to be decided?" required /></label><label>Rationale / context<textarea className="input" rows={3} value={decisionRationale} onChange={event => setDecisionRationale(event.target.value)} placeholder="Why does this matter? What evidence informs it?" /></label><button className="btn primary" type="submit">Log decision</button></form>
        <div className="workspace-record-list">{projectDecisions.length ? projectDecisions.map(decision => <article className="record-card" key={decision.id}><div><span className={`status-pill ${decision.status}`}>{decision.status}</span><strong>{decision.title}</strong><p>{decision.rationale || 'No rationale recorded yet.'}</p></div><button className="btn" onClick={() => a.setDecisionStatus(decision.id, decision.status === 'open' ? 'decided' : 'open')}>{decision.status === 'open' ? 'Mark decided' : 'Reopen'}</button></article>) : <div className="empty-inline"><strong>No decisions recorded.</strong><span>Capture important choices and the reasoning behind them.</span></div>}</div>
      </div>}

      {tab === 'Risks' && <div className="workspace-content-grid">
        <form className="workspace-form-card compact-form" onSubmit={addRisk}><span className="eyebrow">Risk register</span><label>Risk<input className="input" value={riskTitle} onChange={event => setRiskTitle(event.target.value)} placeholder="Describe a potential blocker" required /></label><label>Severity<select className="input" value={riskSeverity} onChange={event => setRiskSeverity(event.target.value as typeof riskSeverity)}><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label><label>Likelihood<select className="input" value={riskLikelihood} onChange={event => setRiskLikelihood(event.target.value as typeof riskLikelihood)}><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label><label>Mitigation<textarea className="input" rows={3} value={riskMitigation} onChange={event => setRiskMitigation(event.target.value)} placeholder="What can reduce its impact or likelihood?" /></label><button className="btn primary" type="submit">Add risk</button></form>
        <div className="workspace-record-list">{projectRisks.length ? projectRisks.map(risk => <article className="record-card" key={risk.id}><div><span className={`status-pill ${risk.severity}`}>{risk.severity} severity</span><strong>{risk.title}</strong><p>Likelihood: {risk.likelihood}. {risk.mitigation || 'Mitigation not defined.'}</p></div></article>) : <div className="empty-inline"><strong>No risks identified.</strong><span>Capture risks early so they can be monitored and mitigated.</span></div>}</div>
      </div>}

      {tab === 'Timeline' && <div className="workspace-content-grid">
        <form className="workspace-form-card compact-form" onSubmit={addMilestone}><span className="eyebrow">Milestones</span><label>Checkpoint<input className="input" value={milestoneTitle} onChange={event => setMilestoneTitle(event.target.value)} placeholder="What should be completed?" required /></label><label>Target date<input className="input" type="date" value={milestoneDate} onChange={event => setMilestoneDate(event.target.value)} /></label><button className="btn primary" type="submit">Add milestone</button></form>
        <div className="milestone-list">{projectMilestones.length ? [...projectMilestones].sort((x, y) => (x.date ?? '9999').localeCompare(y.date ?? '9999')).map(milestone => <label className={`milestone-row ${milestone.done ? 'done' : ''}`} key={milestone.id}><input type="checkbox" checked={milestone.done} onChange={() => a.toggleMilestone(milestone.id)} /><span><strong>{milestone.title}</strong><small>{milestone.date ? new Date(`${milestone.date}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }) : 'Date not set'}</small></span><span className="milestone-state">{milestone.done ? 'Complete' : 'Upcoming'}</span></label>) : <div className="empty-inline"><strong>No milestones planned.</strong><span>Break the project into meaningful checkpoints.</span></div>}</div>
      </div>}

      {tab === 'Missions' && <div className="workspace-content-grid">
        <div className="workspace-form-card compact-form"><span className="eyebrow">Execution missions</span><p className="muted">Missions launched against this project. Open one in the Missions workspace to follow its task graph.</p><button className="btn primary" onClick={() => { window.location.href = '/missions' }}>Open Missions</button></div>
        <div className="workspace-record-list">{execMissionError && <div className="notice error">{execMissionError}</div>}{execMissionList === null && !execMissionError && <div className="empty-inline">Loading missions…</div>}{execMissionList && execMissionList.length === 0 && <div className="empty-inline"><strong>No execution missions for this project.</strong><span>Create one from the Missions workspace with this project selected.</span></div>}{execMissionList?.map(m => <article className="record-card" key={m.mission_id}><div><span className={`status-pill ${m.state === 'succeeded' ? 'done' : m.state === 'failed' || m.state === 'blocked' ? 'high' : 'active'}`}>{m.state}</span><strong>{missionTitle(m)}</strong><p className="muted">{m.objective ?? ''} · updated {m.updated_at ? new Date(m.updated_at).toLocaleString() : '—'}</p></div><button className="btn" onClick={() => { window.location.href = `/missions/${encodeURIComponent(m.mission_id)}` }}>Open</button></article>)}</div>
      </div>}

      {tab === 'Deliverables' && <div className="deliverables-list">{projectArtifacts.length ? projectArtifacts.map(artifact => <article className="deliverable-card" key={artifact.id}><div className="deliverable-heading"><span className="deliverable-type">{artifact.kind}</span><div><strong>{artifact.title}</strong><small>{artifact.versions?.length ?? 1} saved version(s) · Updated {new Date(artifact.updatedAt).toLocaleDateString()}</small></div></div><div className="deliverable-actions"><button className="btn" onClick={() => exportArtifact(artifact, 'md')}>Markdown</button><button className="btn" onClick={() => exportArtifact(artifact, 'doc')}>Word</button><button className="btn" onClick={() => exportArtifact(artifact, 'json')}>JSON</button><button className="btn" onClick={() => { const versions = artifact.versions ?? []; if (versions.length > 1) setDiff({ a: versions[versions.length - 2].content, b: versions[versions.length - 1].content }); else a.showToast('Save another version before comparing changes.') }}>Compare versions</button><button className="btn" onClick={() => a.saveArtifactVersion(artifact.id, artifact.content + `\n\n— revised ${new Date().toLocaleString()}`)}>Save version</button></div></article>) : <div className="empty-panel"><span className="empty-icon">▤</span><strong>No project deliverables yet.</strong><p>Save an assistant response as an artifact, then associate it with this project to build its deliverables library.</p></div>}{diff && <div className="prompt-diff"><strong>Version comparison</strong><del>{diff.a.slice(0, 500)}</del><ins>{diff.b.slice(0, 500)}</ins><button className="btn" onClick={() => setDiff(null)}>Close comparison</button></div>}</div>}
    </section>}
  </div>
}
