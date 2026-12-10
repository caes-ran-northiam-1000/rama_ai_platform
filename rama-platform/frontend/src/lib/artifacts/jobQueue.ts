/**
 * Per-artifact job queue — generation/edit requests become jobs with status,
 * progress and cancel. Concurrency is capped so parallel work stays within
 * API rate limits. Emits `job.progress` on the artifact event stream so the
 * build tray (and any subscriber) sees live state; jobs are also recorded
 * to sessionStorage so the tray survives a reload.
 */
import { artifactEvents } from './artifactEvents'

export type JobStatus = 'queued' | 'running' | 'done' | 'error' | 'cancelled'

export interface ArtifactJob {
  id: string
  label: string
  status: JobStatus
  progress?: string
  artifactId?: string
  error?: string
  createdAt: string
  startedAt?: string
  finishedAt?: string
}

export interface JobHandlers {
  onProgress?: (progress: string) => void
  signal?: AbortSignal
}

export type JobTask = (handlers: JobHandlers) => Promise<{ artifactId?: string } | void>

const CONCURRENCY = 3
const STORAGE_KEY = 'rama.jobs.v1'

let jobs: ArtifactJob[] = load()
const listeners = new Set<() => void>()
const queue: { job: ArtifactJob; task: JobTask }[] = []
const running = new Set<string>()
let pumping = false

function load(): ArtifactJob[] {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    const parsed = raw ? JSON.parse(raw) as ArtifactJob[] : []
    // A reload kills in-flight work — mark leftovers honestly.
    return parsed.map(j => j.status === 'running' || j.status === 'queued'
      ? { ...j, status: 'error' as const, error: 'Interrupted by reload', finishedAt: new Date().toISOString() }
      : j)
  } catch { return [] }
}

function persist() {
  try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(jobs.slice(-50))) } catch { /* quota */ }
}

function emit() {
  persist()
  for (const fn of listeners) fn()
  const snapshot = [...jobs]
  for (const j of snapshot.slice(-5)) {
    artifactEvents.jobProgress(j.id, { label: j.label, status: j.status, progress: j.progress })
  }
}

export function subscribeJobs(fn: () => void): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export function listJobs(): ArtifactJob[] { return jobs }

export function activeJobs(): ArtifactJob[] {
  return jobs.filter(j => j.status === 'queued' || j.status === 'running')
}

function pump() {
  if (pumping) return
  pumping = true
  try {
    while (running.size < CONCURRENCY && queue.length) {
      const next = queue.shift()!
      const { job, task } = next
      running.add(job.id)
      job.status = 'running'
      job.startedAt = new Date().toISOString()
      emit()
      const controller = new AbortController()
      jobControllers.set(job.id, controller)
      void task({
        signal: controller.signal,
        onProgress: progress => {
          job.progress = progress
          emit()
        },
      }).then(result => {
        job.status = 'done'
        job.finishedAt = new Date().toISOString()
        if (result?.artifactId) job.artifactId = result.artifactId
      }).catch(error => {
        job.status = job.status === 'cancelled' ? 'cancelled' : 'error'
        job.error = error instanceof Error ? error.message : String(error)
        job.finishedAt = new Date().toISOString()
      }).finally(() => {
        running.delete(job.id)
        jobControllers.delete(job.id)
        emit()
        pump()
      })
    }
  } finally {
    pumping = false
  }
}

const jobControllers = new Map<string, AbortController>()

/** Enqueue work; returns the job id. Tasks run at most CONCURRENCY at once. */
export function enqueueJob(label: string, task: JobTask, artifactId?: string): string {
  const job: ArtifactJob = {
    id: `job-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    label, status: 'queued', artifactId, createdAt: new Date().toISOString(),
  }
  jobs = [...jobs, job]
  queue.push({ job, task })
  emit()
  pump()
  return job.id
}

export function cancelJob(id: string): void {
  const job = jobs.find(j => j.id === id)
  if (!job || (job.status !== 'queued' && job.status !== 'running')) return
  jobControllers.get(id)?.abort()
  const idx = queue.findIndex(q => q.job.id === id)
  if (idx >= 0) queue.splice(idx, 1)
  job.status = 'cancelled'
  job.finishedAt = new Date().toISOString()
  emit()
}

/** Remove finished jobs from the tray. */
export function clearFinishedJobs(): void {
  jobs = jobs.filter(j => j.status === 'queued' || j.status === 'running')
  emit()
}
