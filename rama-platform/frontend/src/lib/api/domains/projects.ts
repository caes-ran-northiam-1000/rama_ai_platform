/**
 * Projects domain — Sydney workspace projects plus tasks, decisions, risks
 * and milestones. Extracted from ramaAdapter; composes on the shared
 * `rama()` HTTP layer.
 */
import { rama } from '../http'
import type { Decision, Milestone, Project, Risk, Task } from '../../../types'

export const projectApi = {
  async listProjects(): Promise<Project[]> {
    const res = await rama<{ projects?: Record<string, unknown>[] }>('/api/sydney/workspace/projects')
    return (res.projects ?? []).map(p => ({
      id: String(p.project_id ?? ''),
      name: String(p.title ?? 'Untitled project'),
      description: String(p.description ?? ''),
      updatedAt: typeof p.updated_at === 'string' ? p.updated_at : new Date().toISOString(),
      threadCount: 0,
      objective: typeof p.objective === 'string' ? p.objective : '',
      status: (p.status as Project['status']) ?? 'planning',
      nextMilestone: typeof p.next_milestone === 'string' ? p.next_milestone : '',
      keyQuestions: Array.isArray(p.key_questions) ? p.key_questions.map(String) : [],
    })).filter(p => p.id)
  },
  async createProject(name: string, description = ''): Promise<Project> {
    const p = await rama<Record<string, unknown>>('/api/sydney/workspace/projects', {
      body: { title: name, description }
    })
    return {
      id: String(p.project_id ?? ''), name: String(p.title ?? name),
      description: String(p.description ?? description),
      updatedAt: typeof p.updated_at === 'string' ? p.updated_at : new Date().toISOString(),
      threadCount: 0,
      objective: typeof p.objective === 'string' ? p.objective : '',
      status: (p.status as Project['status']) ?? 'planning',
      nextMilestone: typeof p.next_milestone === 'string' ? p.next_milestone : '',
      keyQuestions: Array.isArray(p.key_questions) ? p.key_questions.map(String) : [],
    }
  },
  async getProject(id: string): Promise<{ project: Project; tasks: Task[]; decisions: Decision[]; risks: Risk[]; milestones: Milestone[] }> {
    const p = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(id)}`)
    const project: Project = {
      id: String(p.project_id ?? id),
      name: String(p.title ?? 'Untitled project'),
      description: String(p.description ?? ''),
      updatedAt: typeof p.updated_at === 'string' ? p.updated_at : new Date().toISOString(),
      threadCount: Array.isArray(p.chats) ? p.chats.length : 0,
      objective: typeof p.objective === 'string' ? p.objective : '',
      status: (p.status as Project['status']) ?? 'planning',
      nextMilestone: typeof p.next_milestone === 'string' ? p.next_milestone : '',
      keyQuestions: Array.isArray(p.key_questions) ? p.key_questions.map(String) : [],
    }
    const tasks = ((p.tasks ?? []) as Record<string, unknown>[]).map(t => ({
      id: String(t.task_id ?? ''), title: String(t.title ?? ''),
      projectId: String(t.project_id ?? id),
      status: (t.status as Task['status']) ?? 'todo',
      owner: typeof t.owner === 'string' && t.owner ? t.owner : undefined,
      dueDate: typeof t.due_date === 'string' ? t.due_date : undefined,
    })).filter(t => t.id)
    const decisions = ((p.decisions ?? []) as Record<string, unknown>[]).map(d => ({
      id: String(d.decision_id ?? ''), title: String(d.title ?? ''),
      projectId: String(d.project_id ?? id),
      rationale: typeof d.rationale === 'string' ? d.rationale : '',
      status: (d.status as Decision['status']) ?? 'open',
      createdAt: typeof d.created_at === 'string' ? d.created_at : new Date().toISOString(),
      evidence: undefined,
    })).filter(d => d.id)
    const risks = ((p.risks ?? []) as Record<string, unknown>[]).map(r => ({
      id: String(r.risk_id ?? ''), title: String(r.title ?? ''),
      projectId: String(r.project_id ?? id),
      severity: (r.severity as Risk['severity']) ?? 'medium',
      likelihood: (r.likelihood as Risk['likelihood']) ?? 'medium',
      mitigation: typeof r.mitigation === 'string' ? r.mitigation : '',
    })).filter(r => r.id)
    const milestones = ((p.milestones ?? []) as Record<string, unknown>[]).map(m => ({
      id: String(m.milestone_id ?? ''), title: String(m.title ?? ''),
      projectId: String(m.project_id ?? id),
      date: typeof m.target_date === 'string' ? m.target_date : undefined,
      done: Boolean(m.done),
    })).filter(m => m.id)
    return { project, tasks, decisions, risks, milestones }
  },
  async updateProject(id: string, patch: Partial<Project>): Promise<Project> {
    const p = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: {
        title: patch.name,
        description: patch.description,
        objective: patch.objective,
        status: patch.status,
        next_milestone: patch.nextMilestone,
        key_questions: patch.keyQuestions,
      },
    })
    return {
      id: String(p.project_id ?? id),
      name: String(p.title ?? patch.name ?? 'Untitled project'),
      description: String(p.description ?? patch.description ?? ''),
      updatedAt: typeof p.updated_at === 'string' ? p.updated_at : new Date().toISOString(),
      threadCount: patch.threadCount ?? 0,
      objective: typeof p.objective === 'string' ? p.objective : patch.objective,
      status: (p.status as Project['status']) ?? patch.status ?? 'planning',
      nextMilestone: typeof p.next_milestone === 'string' ? p.next_milestone : patch.nextMilestone,
      keyQuestions: Array.isArray(p.key_questions) ? p.key_questions.map(String) : patch.keyQuestions,
    }
  },
  async listTasks(projectId?: string): Promise<Task[]> {
    if (!projectId) return []
    const res = await rama<{ tasks?: Record<string, unknown>[] }>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/tasks`)
    return (res.tasks ?? []).map(t => ({
      id: String(t.task_id ?? ''), title: String(t.title ?? ''),
      projectId: projectId, status: (t.status as Task['status']) ?? 'todo',
      owner: typeof t.owner === 'string' && t.owner ? t.owner : undefined,
      dueDate: typeof t.due_date === 'string' ? t.due_date : undefined,
    })).filter(t => t.id)
  },
  async createTask(title: string, projectId?: string): Promise<Task> {
    if (!projectId) throw new Error('A project is required for project tasks.')
    const t = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/tasks`, {
      method: 'POST', body: { title },
    })
    return { id: String(t.task_id ?? ''), title: String(t.title ?? title),
      projectId, status: (t.status as Task['status']) ?? 'todo',
      owner: typeof t.owner === 'string' && t.owner ? t.owner : undefined,
      dueDate: typeof t.due_date === 'string' ? t.due_date : undefined }
  },
  async updateTask(id: string, patch: Partial<Task>, projectId?: string): Promise<Task> {
    if (!projectId) throw new Error('A project is required to update a project task.')
    const t = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/tasks/${encodeURIComponent(id)}`, {
      method: 'PATCH', body: { title: patch.title, status: patch.status,
        owner: patch.owner, due_date: patch.dueDate },
    })
    return { id: String(t.task_id ?? id), title: String(t.title ?? patch.title ?? ''),
      projectId, status: (t.status as Task['status']) ?? patch.status ?? 'todo',
      owner: typeof t.owner === 'string' && t.owner ? t.owner : patch.owner,
      dueDate: typeof t.due_date === 'string' ? t.due_date : patch.dueDate }
  },
  async listDecisions(projectId: string): Promise<Decision[]> {
    const res = await rama<{ decisions?: Record<string, unknown>[] }>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/decisions`)
    return (res.decisions ?? []).map(d => ({
      id: String(d.decision_id ?? ''), projectId,
      title: String(d.title ?? ''), rationale: String(d.rationale ?? ''),
      status: (d.status as Decision['status']) ?? 'open',
      createdAt: typeof d.created_at === 'string' ? d.created_at : new Date().toISOString(),
    })).filter(d => d.id)
  },
  async createDecision(projectId: string, title: string, rationale = ''): Promise<Decision> {
    const d = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/decisions`, {
      method: 'POST', body: { title, rationale },
    })
    return { id: String(d.decision_id ?? ''), projectId, title: String(d.title ?? title),
      rationale: typeof d.rationale === 'string' ? d.rationale : rationale,
      status: (d.status as Decision['status']) ?? 'open',
      createdAt: typeof d.created_at === 'string' ? d.created_at : new Date().toISOString() }
  },
  async updateDecision(projectId: string, id: string, patch: Partial<Decision>): Promise<Decision> {
    const d = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/decisions/${encodeURIComponent(id)}`, {
      method: 'PATCH', body: { title: patch.title, rationale: patch.rationale, status: patch.status },
    })
    return { id: String(d.decision_id ?? id), projectId,
      title: String(d.title ?? patch.title ?? ''),
      rationale: typeof d.rationale === 'string' ? d.rationale : patch.rationale ?? '',
      status: (d.status as Decision['status']) ?? patch.status ?? 'open',
      createdAt: typeof d.created_at === 'string' ? d.created_at : new Date().toISOString() }
  },
  async listRisks(projectId: string): Promise<Risk[]> {
    const res = await rama<{ risks?: Record<string, unknown>[] }>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/risks`)
    return (res.risks ?? []).map(r => ({
      id: String(r.risk_id ?? ''), projectId, title: String(r.title ?? ''),
      severity: (r.severity as Risk['severity']) ?? 'medium',
      likelihood: (r.likelihood as Risk['likelihood']) ?? 'medium',
      mitigation: typeof r.mitigation === 'string' ? r.mitigation : '',
    })).filter(r => r.id)
  },
  async createRisk(projectId: string, title: string, severity: Risk['severity'],
                   likelihood: Risk['likelihood'], mitigation = ''): Promise<Risk> {
    const r = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/risks`, {
      method: 'POST', body: { title, severity, likelihood, mitigation },
    })
    return { id: String(r.risk_id ?? ''), projectId, title: String(r.title ?? title),
      severity: (r.severity as Risk['severity']) ?? severity,
      likelihood: (r.likelihood as Risk['likelihood']) ?? likelihood,
      mitigation: typeof r.mitigation === 'string' ? r.mitigation : mitigation }
  },
  async updateRisk(projectId: string, id: string, patch: Partial<Risk>): Promise<Risk> {
    const r = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/risks/${encodeURIComponent(id)}`, {
      method: 'PATCH', body: { title: patch.title, severity: patch.severity,
        likelihood: patch.likelihood, mitigation: patch.mitigation },
    })
    return { id: String(r.risk_id ?? id), projectId,
      title: String(r.title ?? patch.title ?? ''),
      severity: (r.severity as Risk['severity']) ?? patch.severity ?? 'medium',
      likelihood: (r.likelihood as Risk['likelihood']) ?? patch.likelihood ?? 'medium',
      mitigation: typeof r.mitigation === 'string' ? r.mitigation : patch.mitigation ?? '' }
  },
  async listMilestones(projectId: string): Promise<Milestone[]> {
    const res = await rama<{ milestones?: Record<string, unknown>[] }>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/milestones`)
    return (res.milestones ?? []).map(m => ({
      id: String(m.milestone_id ?? ''), projectId, title: String(m.title ?? ''),
      date: typeof m.target_date === 'string' ? m.target_date : undefined,
      done: Boolean(m.done),
    })).filter(m => m.id)
  },
  async createMilestone(projectId: string, title: string, date?: string): Promise<Milestone> {
    const m = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/milestones`, {
      method: 'POST', body: { title, target_date: date },
    })
    return { id: String(m.milestone_id ?? ''), projectId, title: String(m.title ?? title),
      date: typeof m.target_date === 'string' ? m.target_date : date, done: false }
  },
  async updateMilestone(projectId: string, id: string, patch: Partial<Milestone>): Promise<Milestone> {
    const m = await rama<Record<string, unknown>>(`/api/sydney/workspace/projects/${encodeURIComponent(projectId)}/milestones/${encodeURIComponent(id)}`, {
      method: 'PATCH', body: { title: patch.title, target_date: patch.date, done: patch.done },
    })
    return { id: String(m.milestone_id ?? id), projectId,
      title: String(m.title ?? patch.title ?? ''),
      date: typeof m.target_date === 'string' ? m.target_date : patch.date,
      done: typeof m.done === 'boolean' ? m.done : Boolean(Number(m.done ?? patch.done ?? false)) }
  },
}
