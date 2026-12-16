import { useCallback, useEffect, useMemo, useState } from 'react'
import { missions, type CapabilityItem, type MissionCreateInput, type MissionSummary } from '../../lib/missions/missions'
import { automationApi, type AutomationWorkflow } from '../../lib/automation/automation'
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

function AutomationBuilder() {
  const [items, setItems] = useState<AutomationWorkflow[]>([])
  const [name, setName] = useState('')
  const [trigger, setTrigger] = useState<'manual' | 'schedule' | 'event'>('manual')
  const [schedule, setSchedule] = useState('0 9 * * 1-5')
  const [eventType, setEventType] = useState('source.ingested')
  const [conditionField, setConditionField] = useState('')
  const [conditionOp, setConditionOp] = useState('exists')
  const [conditionValue, setConditionValue] = useState('')
  const [tool, setTool] = useState('')
  const [argumentsText, setArgumentsText] = useState('{}')
  const [scopes, setScopes] = useState('')
  const [approval, setApproval] = useState(true)
  const [sample, setSample] = useState('{"source":{"status":"ready"}}')
  const [selectedRuns, setSelectedRuns] = useState<Array<Record<string, unknown>>>([])
  const [selectedWorkflow, setSelectedWorkflow] = useState<AutomationWorkflow | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const refresh = useCallback(async () => {
    try { setItems(await automationApi.list()); setError('') }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load automations.') }
    finally { setLoading(false) }
  }, [])
  useEffect(() => { void Promise.resolve().then(refresh) }, [refresh])

  const create = async (event: React.FormEvent) => {
    event.preventDefault()
    let args: Record<string, unknown>
    try {
      const parsed: unknown = JSON.parse(argumentsText)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Action input must be a JSON object.')
      }
      args = parsed as Record<string, unknown>
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Invalid action input JSON.')
      return
    }
    setBusy('create'); setError(''); setNotice('')
    const workflowId = `${name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 80) || 'workflow'}-${Date.now().toString(36)}`
    const triggerDefinition = trigger === 'schedule'
      ? { type: 'schedule', schedule: { kind: 'cron', expr: schedule, tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC' } }
      : trigger === 'event' ? { type: 'event', event_type: eventType.trim() } : { type: 'manual' }
    const conditions = conditionField.trim()
      ? [{ type: conditionOp, field: conditionField.trim(), ...(conditionOp === 'exists' || conditionOp === 'missing' ? {} : { value: conditionValue }) }]
      : []
    try {
      const created = await automationApi.create({
        workflow_id: workflowId, name: name.trim(), enabled: false,
        trigger: triggerDefinition,
        conditions,
        actions: [{ type: tool.trim(), input: args,
          permission_scope: scopes.split(',').map(scope => scope.trim()).filter(Boolean),
          approval }],
        limits: { max_actions: 1, max_runtime_seconds: 900 },
      })
      setName('')
      setNotice(`Created ${created.name || name.trim()} in disabled state. Review its trigger and action before enabling.`)
      await refresh()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not create the automation.')
    } finally { setBusy('') }
  }

  const toggle = async (item: AutomationWorkflow) => {
    setBusy(item.workflow_id); setError('')
    try {
      await automationApi.setEnabled(item.workflow_id, !item.enabled)
      await refresh()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not change automation status.')
    } finally { setBusy('') }
  }
  const run = async (item: AutomationWorkflow) => {
    let payload: Record<string, unknown>
    try {
      const parsed: unknown = JSON.parse(sample)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Sample input must be a JSON object.')
      }
      payload = parsed as Record<string, unknown>
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Invalid sample input.')
      return
    }
    setBusy(item.workflow_id); setError('')
    try {
      await automationApi.run(item.workflow_id, payload)
      setSelectedWorkflow(item)
      setSelectedRuns(await automationApi.runs(item.workflow_id))
      setNotice(`Manual run started for ${item.name} with the current sample payload.`)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The manual run failed.')
    } finally { setBusy('') }
  }
  const loadRuns = async (item: AutomationWorkflow) => {
    setBusy(item.workflow_id); setError('')
    try {
      setSelectedWorkflow(item)
      setSelectedRuns(await automationApi.runs(item.workflow_id))
    }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load run history.') }
    finally { setBusy('') }
  }

  return <section className="automation-builder">
    <div className="section-heading"><div><span className="eyebrow">Trigger-based automation</span><h2>Automations</h2></div>
      <button className="text-button" type="button" onClick={() => void refresh()}>Refresh</button></div>
    {error && <div role="alert" className="notice error">{error}</div>}
    {notice && <div role="status" className="notice">{notice}</div>}
    <form className="workspace-form-card workflow-form" onSubmit={event => void create(event)}>
      <h3>Create automation</h3>
      <label>Name<input className="input" value={name} onChange={event => setName(event.target.value)} maxLength={120} required /></label>
      <label>Trigger<select className="input" value={trigger} onChange={event => setTrigger(event.target.value as typeof trigger)}>
        <option value="manual">Manual run only</option><option value="schedule">Schedule (cron)</option><option value="event">Platform event</option>
      </select></label>
      {trigger === 'schedule' && <label>Cron schedule (browser timezone)<input className="input" value={schedule} onChange={event => setSchedule(event.target.value)} required placeholder="0 9 * * 1-5" /></label>}
      {trigger === 'event' && <label>Event type<input className="input" value={eventType} onChange={event => setEventType(event.target.value)} required /></label>}
      <div className="automation-condition">
        <h4>Optional condition</h4>
        <label>Payload field path<input className="input" value={conditionField} onChange={event => setConditionField(event.target.value)} placeholder="event.payload.status" /></label>
        <label>Operator<select className="input" value={conditionOp} onChange={event => setConditionOp(event.target.value)}>
          {['exists','missing','equals','not_equals','contains','gt','gte','lt','lte'].map(op => <option key={op}>{op}</option>)}
        </select></label>
        {!['exists','missing'].includes(conditionOp) && <label>Expected value<input className="input" value={conditionValue} onChange={event => setConditionValue(event.target.value)} /></label>}
      </div>
      <label>Action tool ID<input className="input" value={tool} onChange={event => setTool(event.target.value)} required placeholder="Exact registered tool identifier" /></label>
      <label>Action input (JSON object)<textarea className="input" value={argumentsText} onChange={event => setArgumentsText(event.target.value)} rows={3} /></label>
      <label>Permission scopes (comma-separated)<input className="input" value={scopes} onChange={event => setScopes(event.target.value)} placeholder="sources.read, reports.write" /></label>
      <label className="automation-checkbox"><input type="checkbox" checked={approval} onChange={event => setApproval(event.target.checked)} /> Require approval before action</label>
      <p className="muted">New automations are disabled until you review and enable them. Only registered tools are accepted by the server; approval is enabled by default.</p>
      <button className="btn primary" type="submit" disabled={busy === 'create' || !name.trim() || !tool.trim()}>{busy === 'create' ? 'Creating…' : 'Create disabled automation'}</button>
    </form>
    <label className="automation-sample">Manual run sample payload (JSON object)<textarea className="input" value={sample} onChange={event => setSample(event.target.value)} rows={3} /></label>
    <div className="workspace-record-list">
      {loading ? <p role="status">Loading automations…</p> : items.length ? items.map(item => <article className="record-card" key={item.workflow_id}>
        <div><span className={`status-pill ${item.enabled ? 'done' : 'active'}`}>{item.enabled ? 'enabled' : 'disabled'}</span><strong>{item.name || item.workflow_id}</strong><p>{item.workflow_id} · {JSON.stringify(item.trigger ?? item.definition?.trigger ?? {})}</p></div>
        <div className="activity-feed-actions">
          <button className="btn" type="button" disabled={!!busy} onClick={() => void toggle(item)}>{item.enabled ? 'Pause' : 'Enable'}</button>
          <button className="text-button" type="button" disabled={!!busy} onClick={() => void run(item)}>Run with sample</button>
          <button className="text-button" type="button" disabled={!!busy} onClick={() => void loadRuns(item)}>Run history</button>
        </div>
      </article>) : <div className="empty-inline"><strong>No automations yet.</strong><span>Define a typed trigger and action above.</span></div>}
    </div>
    {!!selectedRuns.length && <section aria-label="Automation run history"><h3>Recent runs</h3>{selectedRuns.map((runRecord, index) =>
      <article className="record-card" key={String(runRecord.run_id ?? index)}>
        <strong>{String(runRecord.status ?? 'run')}</strong>
        <span>{String(runRecord.started_at ?? runRecord.created_at ?? '')}</span>
        <pre>{JSON.stringify(runRecord, null, 2)}</pre>
        {selectedWorkflow && ['failed', 'error', 'rejected'].includes(String(runRecord.status).toLowerCase())
          && <button className="btn" type="button" disabled={!!busy}
            onClick={() => void run(selectedWorkflow)}>
            Retry with current sample payload
          </button>}
      </article>)}</section>}
  </section>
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
  const [builderMode, setBuilderMode] = useState<'missions' | 'automations'>('missions')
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
      <div className="activity-feed-actions">
        <button className={`btn ${builderMode === 'missions' ? 'primary' : ''}`} type="button" onClick={() => setBuilderMode('missions')}>Mission plans</button>
        <button className={`btn ${builderMode === 'automations' ? 'primary' : ''}`} type="button" onClick={() => setBuilderMode('automations')}>Triggers &amp; actions</button>
        <button className="btn" type="button" onClick={() => actions.setView('missions')}>Open mission runs</button>
      </div>
    </header>

    {builderMode === 'automations' ? <AutomationBuilder /> : <>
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
        <p className="muted workflow-builder-note">Mission plans execute immediately through the durable mission service. For schedules and event triggers, switch to “Triggers &amp; actions”.</p>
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
    </>}
  </div>
}
