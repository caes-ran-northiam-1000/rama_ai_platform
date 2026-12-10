/**
 * Project store slice — decisions, risks, milestones, project meta and task
 * moves. Extracted from AppStore; subscribes only to project-domain state.
 */
import type { Dispatch, MutableRefObject, SetStateAction } from 'react'
import type { Decision, Milestone, Project, Risk, Task } from '../../types'
import { api } from '../api/client'

export interface ProjectActionDeps {
  projects: Project[]
  tasks: Task[]
  decisions: Decision[]
  risks: Risk[]
  milestones: Milestone[]
  setProjects: Dispatch<SetStateAction<Project[]>>
  setTasks: Dispatch<SetStateAction<Task[]>>
  setDecisions: Dispatch<SetStateAction<Decision[]>>
  setRisks: Dispatch<SetStateAction<Risk[]>>
  setMilestones: Dispatch<SetStateAction<Milestone[]>>
  showToast: (message: string) => void
  projectUpdateEpochRef: MutableRefObject<Record<string, number>>
}

export function createProjectActions({
  projects, tasks, decisions, risks, milestones,
  setProjects, setTasks, setDecisions, setRisks, setMilestones, showToast, projectUpdateEpochRef,
}: ProjectActionDeps) {
  return {
    async addDecision(projectId: string, d: Omit<Decision, 'id' | 'createdAt'>) {
      try {
        const decision = await api.decisions.create(projectId, d.title, d.rationale)
        setDecisions((prev: any) => [decision, ...prev])
        showToast('Decision logged')
        return true
      } catch (error: any) {
        showToast(error?.status === 403
          ? 'Only project owners and administrators can add decisions.'
          : 'The decision could not be saved. Please try again.')
        return false
      }
    },
    async addRisk(projectId: string, r: Omit<Risk, 'id'>) {
      try {
        const risk = await api.risks.create(projectId, r.title, r.severity, r.likelihood, r.mitigation)
        setRisks((prev: any) => [risk, ...prev])
        showToast('Risk added')
        return true
      } catch (error: any) {
        showToast(error?.status === 403
          ? 'Only project owners and administrators can add risks.'
          : 'The risk could not be saved. Please try again.')
        return false
      }
    },
    async addMilestone(projectId: string, m: Omit<Milestone, 'id' | 'projectId'>) {
      try {
        const milestone = await api.milestones.create(projectId, m.title, m.date)
        setMilestones((prev: any) => [milestone, ...prev])
        showToast('Milestone added')
        return true
      } catch (error: any) {
        showToast(error?.status === 403
          ? 'Only project owners and administrators can add milestones.'
          : 'The milestone could not be saved. Please try again.')
        return false
      }
    },
    async setDecisionStatus(id: string, status: Decision['status']) {
      const decision = decisions.find(item => item.id === id)
      if (!decision?.projectId) return
      try {
        const updated = await api.decisions.update(decision.projectId, id, { status })
        setDecisions((prev: any) => prev.map((item: Decision) => item.id === id ? updated : item))
      } catch (error: any) {
        showToast(error?.status === 403
          ? 'Only project owners and administrators can update decisions.'
          : 'The decision could not be updated.')
      }
    },
    async toggleMilestone(id: string) {
      const milestone = milestones.find(item => item.id === id)
      if (!milestone?.projectId) return
      try {
        const updated = await api.milestones.update(milestone.projectId, id, { done: !milestone.done })
        setMilestones((prev: any) => prev.map((item: Milestone) => item.id === id ? updated : item))
      } catch (error: any) {
        showToast(error?.status === 403
          ? 'Only project owners and administrators can update milestones.'
          : 'The milestone could not be updated.')
      }
    },
    async updateProject(id: string, patch: Partial<Project>) {
      const requestId = (projectUpdateEpochRef.current[id] ?? 0) + 1
      projectUpdateEpochRef.current[id] = requestId
      try {
        const updated = await api.projects.update(id, patch)
        if (projectUpdateEpochRef.current[id] === requestId) {
          setProjects((prev: any) => prev.map((project: Project) => project.id === id ? updated : project))
        }
        return true
      } catch (error: any) {
        if (projectUpdateEpochRef.current[id] === requestId) {
          showToast(error?.status === 403
            ? 'Only project owners and administrators can edit this project.'
            : 'The project could not be saved. Please try again.')
        }
        return false
      }
    },
    async moveTask(id: string, status: Task['status']) {
      const task = tasks.find(item => item.id === id)
      if (!task?.projectId) return
      try {
        const updated = await api.tasks.update(id, { status }, task.projectId)
        setTasks((prev: any) => prev.map((item: Task) => item.id === id ? updated : item))
      } catch (error: any) {
        showToast(error?.status === 403
          ? 'Only project owners and administrators can move tasks.'
          : 'The task status could not be saved.')
      }
    }
  }
}
