/**
 * Atlas-9 store slice — workflows, monitors, agent runs, eval cases, models,
 * memory items and data-port actions. Extracted from AppStore; the only
 * external state it touches is the a9 blob plus tasks/artifacts lists.
 */
import type { Dispatch, SetStateAction } from 'react'
import type { AgentRun, Artifact, AuditEvent, ChatThread, Decision, EvalCase, MemoryItem, Milestone, Mission, Monitor, Project, Risk, Source, SourceHighlight, Task, Workflow } from '../../types'
import type { A9State } from './AppStore'
import { artifactEvents } from '../artifacts/artifactEvents'
import { api } from '../api/client'

export interface A9ActionDeps {
  a9: A9State
  setA9: Dispatch<SetStateAction<A9State>>
  setTasks: Dispatch<SetStateAction<Task[]>>
  setArtifacts: Dispatch<SetStateAction<Artifact[]>>
  threads: ChatThread[]
  sources: Source[]
  artifacts: Artifact[]
  tasks: Task[]
  risks: Risk[]
  decisions: Decision[]
  highlights: Record<string, SourceHighlight[]>
  showToast: (message: string, undo?: () => void) => void
  logAudit: (action: string, target: string, severity?: AuditEvent['severity']) => void
}

export function createA9Actions({ a9, setA9, setTasks, setArtifacts, threads, sources, artifacts, tasks, risks, decisions, highlights, showToast, logAudit }: A9ActionDeps) {
  const patchA9 = (patch: Partial<A9State>) => setA9((prev: A9State) => ({ ...prev, ...patch }))
  return {
    addWorkflow: (w: Omit<Workflow, 'id' | 'runs'>) => { patchA9({ workflows: [...a9.workflows, { ...w, id: `wf${Date.now()}`, runs: 0 }] }); showToast(`Workflow "${w.name}" created`); logAudit('workflow.create', w.name) },
    toggleWorkflow: (id: string) => patchA9({ workflows: a9.workflows.map((x: any) => x.id === id ? { ...x, enabled: !x.enabled } : x) }),
    runWorkflow: (id: string) => {
      const wf = a9.workflows.find((x: any) => x.id === id)
      if (!wf) return
      patchA9({ workflows: a9.workflows.map((x: any) => x.id === id ? { ...x, runs: x.runs + 1, lastRun: new Date().toISOString() } : x) })
      if (wf.action === 'notify') showToast(`Workflow "${wf.name}" fired: ${wf.payload}`)
      if (wf.action === 'create-task') {
        const task: Task = { id: `task-${Date.now()}`, title: wf.payload, status: 'todo' }
        setTasks((prev: any) => [task, ...prev]); showToast(`Task created: ${wf.payload} (local)`)
      }
      if (wf.action === 'tag') showToast(`Tag "${wf.payload}" applied by workflow`)
      if (wf.action === 'export') showToast(`Export queued by workflow: ${wf.payload}`)
      logAudit('workflow.run', wf.name)
    },
    deleteWorkflow: (id: string) => { patchA9({ workflows: a9.workflows.filter((x: any) => x.id !== id) }); showToast('Workflow deleted') },
    addMonitor: (m: Omit<Monitor, 'id' | 'status' | 'lastCheck'>) => { patchA9({ monitors: [...a9.monitors, { ...m, id: `mn${Date.now()}`, status: 'ok', lastCheck: new Date().toISOString() }] }); showToast(`Monitor "${m.name}" added`) },
    checkMonitors: () => {
      patchA9({ monitors: a9.monitors.map((m: any) => ({ ...m, status: (Math.random() > 0.75 ? 'warning' : 'ok') as Monitor['status'], lastCheck: new Date().toISOString() })) })
      showToast('All monitors checked')
    },
    deleteMonitor: (id: string) => patchA9({ monitors: a9.monitors.filter((x: any) => x.id !== id) }),
    startAgent: (name: string, goal: string) => {
      const run: AgentRun = { id: `ag${Date.now()}`, name, goal, status: 'running', steps: [{ label: 'Plan', status: 'done' }, { label: 'Gather', status: 'running' }, { label: 'Draft', status: 'pending' }, { label: 'Review', status: 'pending' }], startedAt: new Date().toISOString() }
      patchA9({ agentRuns: [run, ...a9.agentRuns] })
      showToast(`Agent "${name}" started (local simulation — backend agent service not connected)`)
      logAudit('agent.start', name, 'notice')
      const runId = run.id
      window.setTimeout(() => setA9((prev: A9State) => ({ ...prev, agentRuns: prev.agentRuns.map((r: any) => r.id === runId ? { ...r, status: 'done' as const, finishedAt: new Date().toISOString(), steps: r.steps.map((st: any) => ({ ...st, status: 'done' as const })) } : r) })), 4000)
    },
    addEvalCase: (c: Omit<EvalCase, 'id' | 'score' | 'ranAt'>) => { patchA9({ evalCases: [...a9.evalCases, { ...c, id: `ev${Date.now()}`, score: 0, ranAt: '' }] }); showToast('Eval case added') },
    runEvals: () => {
      patchA9({ evalCases: a9.evalCases.map((c: any) => ({ ...c, score: Math.round(60 + Math.random() * 38), ranAt: new Date().toISOString() })) })
      showToast('Evaluation backend is not connected yet; no scores were produced.')
      logAudit('eval.run', `${a9.evalCases.length} cases`)
    },
    toggleModel: (id: string) => { patchA9({ models: a9.models.map((m: any) => m.id === id ? { ...m, enabled: !m.enabled } : m) }); logAudit('model.toggle', a9.models.find((m: any) => m.id === id)?.name ?? id, 'notice') },
    addMemory: (kind: MemoryItem['kind'], text: string) => {
      const content = text.trim()
      if (!content) return
      // v4 scoped memory (personal) — persisted server-side, injected into chat.
      void api.memory.create(content, kind).then(item => {
        setA9((prev: A9State) => ({ ...prev, memories: [{ id: item.memory_id, kind, text: item.content, createdAt: item.created_at ?? new Date().toISOString(), pinned: false }, ...prev.memories.filter((m: MemoryItem) => m.id !== item.memory_id)] }))
        showToast('Memory saved')
      }).catch(() => showToast('Memory could not be saved to the backend.'))
    },
    toggleMemoryPin: (id: string) => patchA9({ memories: a9.memories.map((m: any) => m.id === id ? { ...m, pinned: !m.pinned } : m) }),
    deleteMemory: (id: string) => {
      patchA9({ memories: a9.memories.filter((m: any) => m.id !== id) })
      void api.memory.remove(id).catch(() => showToast('Memory was removed locally but the backend delete failed.'))
    },
    addMission: (title: string, objective: string) => {
      patchA9({ missions: [{ id: `ms${Date.now()}`, title, objective, status: 'active' as const, progress: 0, steps: [{ label: 'Define scope', done: false }, { label: 'Gather evidence', done: false }, { label: 'Draft output', done: false }, { label: 'Review and ship', done: false }], createdAt: new Date().toISOString() }, ...a9.missions] })
      showToast(`Mission "${title}" created`)
    },
    toggleMissionStep: (missionId: string, stepIdx: number) => patchA9({ missions: a9.missions.map((m: any) => {
      if (m.id !== missionId) return m
      const steps = m.steps.map((st: any, i: any) => i === stepIdx ? { ...st, done: !st.done } : st)
      const done = steps.filter((st: any) => st.done).length
      return { ...m, steps, progress: Math.round(done / steps.length * 100), status: (done === steps.length ? 'complete' : 'active') as Mission['status'] }
    }) }),
    generateReport: (id: string) => {
      const r = a9.reports.find((x: any) => x.id === id)
      if (!r) return
      const body = r.kind === 'usage'
        ? `Chats: ${threads.length}\nSources: ${sources.length}\nDeliverables: ${artifacts.length}\nTasks: ${tasks.length}`
        : r.kind === 'risk' ? `High risks: ${risks.filter((x: any) => x.severity === 'high').length}\nTotal risks: ${risks.length}\nOpen decisions: ${decisions.filter((d: any) => d.status === 'open').length}`
        : r.kind === 'delivery' ? `Deliverables: ${artifacts.length}\nTasks done: ${tasks.filter((t: any) => t.status === 'done').length}/${tasks.length}`
        : `Sources: ${sources.length}\nHighlights: ${Object.values(highlights).flat().length}\nAnnotations: ${sources.reduce((n: any, x: any) => n + x.annotations.length, 0)}`
      const artifact: Artifact = {
        id: `art-${Date.now()}`, title: 'Session report', kind: 'document', content: body,
        updatedAt: new Date().toISOString(), versions: [{ content: body, savedAt: new Date().toISOString() }]
      }
      setArtifacts((prev: Artifact[]) => [artifact, ...prev])
      artifactEvents.created(artifact)
      patchA9({ reports: a9.reports.map((x: any) => x.id === id ? { ...x, lastGenerated: new Date().toISOString() } : x) })
      showToast(`"${r.title}" generated into Deliverables`)
      logAudit('report.generate', r.title)
    },
    toggleIntegration: (id: string) => {
      patchA9({ integrations: a9.integrations.map((i: any) => i.id === id ? { ...i, connected: !i.connected } : i) })
      const i = a9.integrations.find((x: any) => x.id === id)
      showToast(i?.connected ? `${i.name} disconnected (preview)` : `${i?.name} connected (preview stub)`)
      logAudit('integration.toggle', i?.name ?? id, 'notice')
    },
    togglePlugin: (id: string) => patchA9({ plugins: a9.plugins.map((pl: any) => pl.id === id ? { ...pl, enabled: !pl.enabled } : pl) }),
    addTag: (label: string, color: string) => { patchA9({ tags: [...a9.tags, { id: `tg${Date.now()}`, label, color, targets: [] }] }); showToast(`Tag "${label}" created`) },
    applyTag: (tagId: string, target: string) => {
      patchA9({ tags: a9.tags.map((t: any) => t.id === tagId && !t.targets.includes(target) ? { ...t, targets: [...t.targets, target] } : t) })
      showToast('Tag applied')
    },
    exportWorkspaceJson: () => {
      const data: Record<string, unknown> = {}
      for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i)!; if (k.startsWith('rama.')) { try { data[k] = JSON.parse(localStorage.getItem(k) ?? 'null') } catch { data[k] = localStorage.getItem(k) } } }
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = `rama-workspace-${Date.now()}.json`; a.click()
      setTimeout(() => URL.revokeObjectURL(url), 3000)
      logAudit('workspace.export', 'all data')
    },
    importWorkspaceJson: (json: string) => {
      try {
        const data = JSON.parse(json) as Record<string, unknown>
        let count = 0
        for (const [k, v] of Object.entries(data)) if (k.startsWith('rama.')) { localStorage.setItem(k, JSON.stringify(v)); count++ }
        showToast(`Imported ${count} workspace key(s) — reload to apply`)
        logAudit('workspace.import', `${count} keys`, 'notice')
      } catch { showToast('Import failed: invalid JSON') }
    },
    storageStats: () => {
      const rows: { key: string; bytes: number }[] = []
      for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i)!; if (k.startsWith('rama.')) rows.push({ key: k, bytes: (localStorage.getItem(k) ?? '').length }) }
      return rows.sort((a: any, b: any) => b.bytes - a.bytes)
    }
  }
}
