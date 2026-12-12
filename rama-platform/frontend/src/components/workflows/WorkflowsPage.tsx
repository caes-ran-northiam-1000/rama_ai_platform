import { useCallback, useEffect, useMemo, useState } from 'react'
import { missions, type CapabilityItem, type MissionCreateInput, type MissionSummary } from '../../lib/missions/missions'
import { useAppActions, useAppState } from '../../lib/store/AppStore'

const MAX_STEPS = 12

function errorText(kind: string, message?: string): string {
  if (kind === 'not_found') return 'The workflow runtime is not enabled in this environment.'
  if (kind === 'forbidden') return 'Your account does not have permission to create or view these workflows.'
  if (kind === 'unauthorized') return 'Your session expired. Sign in again to continue.'
  return message || 'The workflow request failed. Review the inputs and try again.'
}

function workflowSteps(raw: string): string[] {
  return raw.split('\n').map(line => line.trim()).filter(Boolean).slice(0, MAX_STEPS)
}

export default function WorkflowsPage() {
  const actions = useAppActions()
  const projects = useAppState(state => state.projects)
  const [title, setTitle] = useState('')
  const [objective, setObjective] = useState('')
  const [taskText, setTaskText] = useState('Gather relevant evidence\nAnalyze findings and uncertainties\nPrepare a concise deliverable')
  const [projectId, setProjectId] = useState('')
  const [capabilities, setCapabilities] = useState<CapabilityItem[]>([])
  const [capabilityRef, setCapabilityRef] = useState('')
  const [execution, setExecution] = useState<'sequential' | 'parallel'>('sequential')
  const [runs, setRuns] = useState<MissionSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const steps = useMemo(() => workflowSteps(taskText), [taskText])
  const availableCapabilities = capabilities.filter(capability => capability.available)

  const loadRuns = useCallback(async () => {
    const [result, catalog] = await Promise.all([missions.list({ limit: 30 }), missions.capabilities()])
    if (result.ok) setRuns(result.value.items)
    else setError(errorText(result.kind, result.message))
    if (catalog.ok) {
      setCapabilities(catalog.value)
      setCapabilityRef(current => current || catalog.value.find(item => item.available)?.ref || '')
    } else if (result.ok) setError(errorText(catalog.kind, catalog.message))
    setLoading(false)
  }, [])

  useEffect(() => { void Promise.resolve().then(loadRuns) }, [loadRuns])

  const createWorkflow = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!title.trim() || !objective.trim() || !steps.length || !capabilityRef || saving) return
    setSaving(true)
    setError('')
    setNotice('')
    const input: MissionCreateInput = {
      title: title.trim(),
      objective: objective.trim(),
      scope: projectId ? { type: 'project', project_id: projectId } : { type: 'personal' },
      capability_ref: capabilityRef,
      limits: { max_concurrency: execution === 'parallel' ? Math.min(steps.length, 4) : 1, max_attempts_per_task: 2 },
      tasks: steps.map((step, index) => ({
        id: `step-${index + 1}`,
        objective: step,
        capability_ref: capabilityRef,
        dependencies: execution === 'sequential' && index > 0 ? [`step-${index}`] : [],
      })),
    }
    const result = await missions.create(input)
    if (!result.ok) {
      setError(errorText(result.kind, result.message))
      setSaving(false)
      return
    }
    setTitle('')
    setObjective('')
    setNotice(`Workflow “${result.value.title || input.title}” was created and queued.`)
    await loadRuns()
    setSaving(false)
  }

  return <div className="page workflow-builder">
    <header className="page-header-row">
      <div>
        <span className="eyebrow">Automate multi-step work</span>
        <h1 className="page-title">Workflow builder</h1>
        <p className="page-sub">Define a goal and ordered task graph; Rama runs it through the durable mission service.</p>
      </div>
      <button className="btn" type="button" onClick={() => actions.setView('missions')}>Open mission runs</button>
    </header>

    {notice && <div className="notice" role="status">{notice}</div>}
    {error && <div className="notice error" role="alert">{error}</div>}

    <div className="workflow-builder-layout">
      <form className="workspace-form-card workflow-form" onSubmit={event => void createWorkflow(event)}>
        <span className="eyebrow">New workflow</span>
        <label>Workflow name<input className="input" value={title} onChange={event => setTitle(event.target.value)} maxLength={120} required placeholder="e.g. Prepare a research brief" /></label>
        <label>Goal<textarea className="input" value={objective} onChange={event => setObjective(event.target.value)} rows={3} maxLength={4000} required placeholder="What outcome should this workflow produce?" /></label>
        <label>Project scope<select className="input" value={projectId} onChange={event => setProjectId(event.target.value)}>
          <option value="">Personal workflow</option>
          {projects.map(project => <option value={project.id} key={project.id}>{project.name}</option>)}
        </select></label>
        <label>Execution capability<select className="input" value={capabilityRef} onChange={event => setCapabilityRef(event.target.value)} required>
          <option value="">Choose an available agent…</option>
          {availableCapabilities.map(capability => <option value={capability.ref} key={capability.ref}>{capability.agent_type} · {capability.description}</option>)}
        </select></label>
        {!loading && !availableCapabilities.length && <div className="notice error" role="alert">
          No agent capability is currently available. Enable or configure a model/agent before creating a workflow.
          <button className="text-button" type="button" onClick={() => actions.setView('models')}>Open Models</button>
        </div>}
        <label>Execution order<select className="input" value={execution} onChange={event => setExecution(event.target.value as typeof execution)}>
          <option value="sequential">Sequential — each step depends on the previous one</option>
          <option value="parallel">Parallel — run independent steps concurrently</option>
        </select></label>
        <label>Steps <small>One task per line, up to {MAX_STEPS}.</small>
          <textarea className="input workflow-task-input" value={taskText} onChange={event => setTaskText(event.target.value)} rows={8} required />
        </label>
        <p className="muted workflow-builder-note">This creates an executable mission plan. Scheduled triggers and conditional branches are not exposed by the current backend API, so this builder does not claim to configure them.</p>
        <button className="btn primary" type="submit" disabled={saving || !title.trim() || !objective.trim() || !steps.length || !capabilityRef}>
          {saving ? 'Creating workflow…' : 'Create and queue workflow'}
        </button>
      </form>

      <section className="workflow-preview">
        <div className="section-heading"><div><span className="eyebrow">Plan preview</span><h2>{title.trim() || 'Your workflow'}</h2></div><span className="badge info">{execution}</span></div>
        <p className="muted">{objective.trim() || 'Add a goal to define the expected outcome.'}</p>
        <ol className={`workflow-step-list ${execution}`}>
          {steps.map((step, index) => <li key={`${index}-${step}`}><span className="workflow-step-number">{index + 1}</span><span>{step}</span></li>)}
        </ol>
        <small>{steps.length} step{steps.length === 1 ? '' : 's'} · {projectId ? projects.find(project => project.id === projectId)?.name : 'Personal scope'}</small>
      </section>
    </div>

    <section className="workflow-runs">
      <div className="section-heading"><div><span className="eyebrow">Durable execution</span><h2>Recent workflows</h2></div><button className="text-button" type="button" onClick={() => void loadRuns()}>Refresh</button></div>
      {loading ? <p role="status">Loading workflow runs…</p>
        : runs.length ? <div className="workspace-record-list">{runs.map(run => {
          const total = Object.values(run.task_counts).reduce((sum, value) => sum + value, 0)
          const complete = (run.task_counts.succeeded ?? 0) + (run.task_counts.failed ?? 0) + (run.task_counts.cancelled ?? 0)
          return <article className="record-card" key={run.mission_id}>
            <div><span className={`status-pill ${run.state === 'succeeded' ? 'done' : run.state === 'failed' || run.state === 'blocked' ? 'high' : 'active'}`}>{run.state}</span><strong>{run.title || run.objective || run.mission_id}</strong><p>{run.objective || 'No goal recorded.'} · {total ? `${complete}/${total} tasks settled` : 'No task counts reported'}</p></div>
            <button className="btn" type="button" onClick={() => actions.setView('missions')}>View run</button>
          </article>
        })}</div> : <div className="empty-inline"><strong>No workflow runs yet.</strong><span>Create a plan above to queue its first execution.</span></div>}
    </section>
  </div>
}
