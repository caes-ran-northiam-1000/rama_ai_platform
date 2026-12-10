import { useState } from 'react'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'

const tabs = ['Workflows', 'Monitors', 'Agent runs', 'Eval lab', 'Models'] as const
type Tab = (typeof tabs)[number]

export default function OpsPage() {
  const {
    workflows, monitors, agentRuns, evalCases, models
  } = useAppState(s => ({
    workflows: s.workflows, monitors: s.monitors, agentRuns: s.agentRuns,
    evalCases: s.evalCases, models: s.models,
  }))
  const {
    addWorkflow, toggleWorkflow, runWorkflow, deleteWorkflow,
    addMonitor, checkMonitors, deleteMonitor,
    startAgent, addEvalCase, runEvals, toggleModel
  } = useAppActions()
  const [tab, setTab] = useState<Tab>('Workflows')
  const [wfName, setWfName] = useState('')
  const [wfPayload, setWfPayload] = useState('')
  const [monName, setMonName] = useState('')
  const [agentGoal, setAgentGoal] = useState('')
  const [evalPrompt, setEvalPrompt] = useState('')

  return (
    <div className="page">
      <h1 className="page-title">Operations</h1>
      <p className="page-sub">Automations, monitors, agent runs, evaluation and model registry.</p>
      <div className="panel-tabs" role="tablist">
        {tabs.map(t => <button key={t} role="tab" aria-selected={tab === t} className={`panel-tab ${tab === t ? 'active' : ''}`} onClick={() => setTab(t)}>{t}</button>)}
      </div>

      {tab === 'Workflows' && (
        <>
          <div className="inline-form" style={{ maxWidth: 680 }}>
            <input className="input" value={wfName} placeholder="Workflow name" onChange={e => setWfName(e.target.value)} />
            <input className="input" value={wfPayload} placeholder="Payload (message / tag / task title)" onChange={e => setWfPayload(e.target.value)} />
            <button className="btn primary" onClick={() => { if (wfName.trim() && wfPayload.trim()) { addWorkflow({ name: wfName.trim(), trigger: 'manual', condition: 'manual run', action: 'notify', payload: wfPayload.trim(), enabled: true }); setWfName(''); setWfPayload('') } }}>Create</button>
          </div>
          {workflows.map(wf => (
            <div key={wf.id} className="workspace-row">
              <span className={`badge ${wf.enabled ? 'success' : 'info'}`}>{wf.enabled ? 'on' : 'off'}</span>
              <span><strong>{wf.name}</strong> — {wf.trigger} → {wf.action}: {wf.payload}</span>
              <span className="workspace-owner">{wf.runs} runs {wf.lastRun ? `· ${new Date(wf.lastRun).toLocaleTimeString()}` : ''}</span>
              <span className="workspace-owner">
                <button className="link-btn" onClick={() => runWorkflow(wf.id)}>Run</button>
                <button className="link-btn" onClick={() => toggleWorkflow(wf.id)}>{wf.enabled ? 'Disable' : 'Enable'}</button>
                <button className="link-btn" onClick={() => deleteWorkflow(wf.id)}>Delete</button>
              </span>
            </div>
          ))}
        </>
      )}

      {tab === 'Monitors' && (
        <>
          <div className="inline-form" style={{ maxWidth: 560 }}>
            <input className="input" value={monName} placeholder="Monitor name" onChange={e => setMonName(e.target.value)} />
            <button className="btn primary" onClick={() => { if (monName.trim()) { addMonitor({ name: monName.trim(), target: 'workspace', metric: 'activity', threshold: 10 }); setMonName('') } }}>Add</button>
            <button className="btn" onClick={checkMonitors}>Check all</button>
          </div>
          {monitors.map(m => (
            <div key={m.id} className="workspace-row">
              <span className={`badge ${m.status === 'ok' ? 'success' : m.status === 'warning' ? 'warning' : 'error'}`}>{m.status}</span>
              <span><strong>{m.name}</strong> — {m.metric} on {m.target} (threshold {m.threshold})</span>
              <span className="workspace-owner">checked {new Date(m.lastCheck).toLocaleTimeString()}</span>
              <button className="link-btn" onClick={() => deleteMonitor(m.id)}>Delete</button>
            </div>
          ))}
        </>
      )}

      {tab === 'Agent runs' && (
        <>
          <div className="inline-form" style={{ maxWidth: 640 }}>
            <input className="input" value={agentGoal} placeholder="Agent goal (e.g. Draft a competitor brief)" onChange={e => setAgentGoal(e.target.value)} />
            <button className="btn primary" onClick={() => { if (agentGoal.trim()) { startAgent('Research agent', agentGoal.trim()); setAgentGoal('') } }}>Start agent</button>
          </div>
          {agentRuns.length === 0 && <p className="panel-note">No agent runs yet. Agent runs are tracked locally; the backend agent service is not connected yet.</p>}
          {agentRuns.map(r => (
            <div key={r.id} className="source-card">
              <div className="source-top"><strong>{r.name}</strong><span className={`badge ${r.status === 'done' ? 'success' : r.status === 'failed' ? 'error' : 'info'}`}>{r.status}</span></div>
              <p className="panel-note">{r.goal}</p>
              <div className="agent-steps">{r.steps.map((st, i) => <span key={i} className={`badge ${st.status === 'done' ? 'success' : st.status === 'running' ? 'warning' : 'info'}`}>{st.label}</span>)}</div>
              <small>{new Date(r.startedAt).toLocaleTimeString()}{r.finishedAt ? ` → ${new Date(r.finishedAt).toLocaleTimeString()}` : ''}</small>
            </div>
          ))}
        </>
      )}

      {tab === 'Eval lab' && (
        <>
          <div className="inline-form" style={{ maxWidth: 640 }}>
            <input className="input" value={evalPrompt} placeholder="Eval prompt" onChange={e => setEvalPrompt(e.target.value)} />
            <button className="btn primary" onClick={() => { if (evalPrompt.trim()) { addEvalCase({ name: evalPrompt.trim().slice(0, 32), prompt: evalPrompt.trim(), expected: 'structure & citations', model: 'server' }); setEvalPrompt('') } }}>Add case</button>
            <button className="btn" onClick={runEvals}>Run all evals</button>
          </div>
          {evalCases.map(c => (
            <div key={c.id} className="workspace-row">
              <span>{c.name}</span>
              <span className="workspace-owner">{c.model} · expected: {c.expected}</span>
              <span className={`badge ${c.score >= 80 ? 'success' : c.score >= 60 ? 'warning' : 'info'}`}>{c.score ? `score ${c.score}` : 'not run'}</span>
            </div>
          ))}
          <p className="panel-note">Evaluation runs against the Rama backend are not connected yet; scores stay at zero until then.</p>
        </>
      )}

      {tab === 'Models' && (
        <>
          <p className="panel-note">Registry of models available to chats and agents. Disabled models are hidden from selectors.</p>
          {models.map(m => (
            <div key={m.id} className="workspace-row">
              <span><strong>{m.name}</strong> · {m.provider}</span>
              <span className="workspace-owner">{(m.context / 1000).toFixed(0)}k ctx · ${m.costPer1k}/1k · {m.speed}</span>
              <button className={`btn ${m.enabled ? '' : 'primary'}`} onClick={() => toggleModel(m.id)}>{m.enabled ? 'Disable' : 'Enable'}</button>
            </div>
          ))}
        </>
      )}
    </div>
  )
}
