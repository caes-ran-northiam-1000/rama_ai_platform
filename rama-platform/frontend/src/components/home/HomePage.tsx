import { useEffect, useMemo, useRef, useState } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { api } from '../../lib/api/client'
import type { ActivityItem, View } from '../../types'
import Icon, { type IconName } from '../common/Icon'
import Composer from '../composer/Composer'
import { MOD_KEY } from '../common/ShortcutsDialog'

function greeting(name: string): string {
  const hour = new Date().getHours()
  const part = hour < 5 ? 'Working late' : hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening'
  return name ? `${part}, ${name}.` : `${part}.`
}

function activityIcon(kind: string): IconName {
  switch (kind) {
    case 'chat': return 'chat'
    case 'upload': return 'upload'
    case 'artifact': return 'shelf'
    default: return 'activity'
  }
}

export default function HomePage() {
  const a = useAppActions()
  const st = useAppState(s => ({ artifacts: s.artifacts, offline: s.offline, projects: s.projects, sources: s.sources, tasks: s.tasks, threads: s.threads, user: s.user }))
  
  const [activity, setActivity] = useState<ActivityItem[]>([])
  const [activityLoading, setActivityLoading] = useState(true)
  const [activityError, setActivityError] = useState(false)
  const shellRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let alive = true
    api.system.activity()
      .then(rows => { if (alive) setActivity(rows) })
      .catch(() => { if (alive) setActivityError(true) })
      .finally(() => { if (alive) setActivityLoading(false) })
    return () => { alive = false }
  }, [])

  useEffect(() => {
    const shell = shellRef.current
    const dock = shell?.querySelector<HTMLElement>('.composer-wrap')
    if (!shell || !dock) return
    const ro = new ResizeObserver(() => {
      shell.style.setProperty('--composer-h', `${Math.round(dock.getBoundingClientRect().height)}px`)
    })
    ro.observe(dock)
    return () => ro.disconnect()
  }, [])

  const openTasks = st.tasks.filter(task => task.status !== 'done')
  const recentThreads = st.threads.filter(thread => !thread.archived).slice(0, 3)
  const doneTasks = st.tasks.filter(task => task.status === 'done').length
  const completion = st.tasks.length ? Math.round((doneTasks / st.tasks.length) * 100) : 0
  const name = String(st.user?.first_name || st.user?.username || '')

  const workspaceItems = useMemo<{ label: string; value: number; detail: string; icon: IconName; view: View }[]>(() => [
    { label: 'Conversations', value: st.threads.length, detail: 'Ideas and ongoing discussions', icon: 'chat', view: 'chat' },
    { label: 'Rama library', value: st.sources.length, detail: 'Research materials in this workspace', icon: 'sources', view: 'sources' },
    { label: 'Open tasks', value: openTasks.length, detail: 'Items that still need attention', icon: 'check', view: 'projects' },
    { label: 'Deliverables', value: st.artifacts.length, detail: 'Saved briefs, tables and documents', icon: 'shelf', view: 'projects' },
  ], [st.threads.length, st.sources.length, openTasks.length, st.artifacts.length])

  const formatTime = (value: string) => {
    const date = new Date(value)
    return Number.isNaN(date.getTime()) ? 'Recently' : date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
  }

  const showShortcuts = () => window.dispatchEvent(new CustomEvent('rama:show-shortcuts'))

  return (
    <div className="home-shell" ref={shellRef}><div className="page home-page">
      <section className="home-hero">
        <div className="hero-copy">
          <h1 className="page-title">{greeting(name)}</h1>
          <p className="page-sub">A clear space for research, decisions and the work that follows.</p>
          <div className="quick-actions">
            <button className="btn primary" onClick={() => void a.newThread()}>
              <Icon name="plus" size={16} /> Start a conversation
            </button>
            <button className="btn" onClick={() => a.setView('projects')}>
              Explore projects <Icon name="arrow-right" size={15} />
            </button>
          </div>
        </div>
      </section>

      <section className="workspace-overview" aria-label="Workspace overview">
        <div className="section-heading">
          <div><span className="eyebrow">At a glance</span><h2>Your workspace</h2></div>
          <span className="muted small" role="status">
            <i className={`status-dot ${st.offline ? 'offline' : ''}`} aria-hidden />
            {st.offline ? 'Offline — showing saved data' : 'Connected to Rama'}
          </span>
        </div>
        <div className="overview-grid">
          {workspaceItems.map(item => (
            <button className="overview-card" key={item.label} onClick={() => a.setView(item.view)}>
              <div className="overview-top">
                <span className="overview-icon" aria-hidden><Icon name={item.icon} size={18} /></span>
                <span className="overview-arrow" aria-hidden><Icon name="arrow-right" size={15} /></span>
              </div>
              <div className="overview-value">{item.value}</div>
              <div className="overview-label">{item.label}</div>
              <p>{item.detail}</p>
            </button>
          ))}
        </div>
      </section>

      <div className="home-columns">
        <section className="home-section">
          <div className="section-heading">
            <div><span className="eyebrow">Pick up where you left off</span><h2>Recent conversations</h2></div>
            <button className="text-button" onClick={() => a.setView('chat')}>All conversations <Icon name="arrow-right" size={14} /></button>
          </div>
          {recentThreads.length ? (
            <div className="recent-list">
              {recentThreads.map(thread => (
                <button className="recent-item" key={thread.id} onClick={() => void a.openThread(thread.id)}>
                  <span className="recent-glyph" aria-hidden><Icon name="chat" size={16} /></span>
                  <span className="recent-main"><strong>{thread.title}</strong><span>{thread.preview || 'Open this conversation to continue.'}</span></span>
                  <span className="recent-date">{formatTime(thread.updatedAt)}</span>
                  <span className="recent-chevron" aria-hidden><Icon name="chevron-right" size={15} /></span>
                </button>
              ))}
            </div>
          ) : (
            <div className="empty-panel">
              <span className="empty-icon" aria-hidden><Icon name="chat" size={22} /></span>
              <strong>Your next idea starts here.</strong>
              <p>Start a conversation to think through a question, review a source or shape a decision.</p>
              <button className="btn primary" onClick={() => void a.newThread()}>Start a chat</button>
            </div>
          )}
        </section>

        <section className="home-section today-section">
          <div className="section-heading">
            <div><span className="eyebrow">A little momentum</span><h2>Next up</h2></div>
            <button className="text-button" onClick={() => a.setView('projects')}>Task board <Icon name="arrow-right" size={14} /></button>
          </div>
          <div className="next-up-card">
            <div className="next-up-top"><span>Open work</span><strong>{openTasks.length}</strong></div>
            {openTasks.length ? (
              <div className="task-preview-list">
                {openTasks.slice(0, 4).map(task => (
                  <div className="task-preview" key={task.id}>
                    <span className={`task-state ${task.status}`} aria-hidden />
                    <span>
                      <strong>{task.title}</strong>
                      <small>{st.projects.find(project => project.id === task.projectId)?.name ?? 'Workspace task'} · {task.owner ?? 'Unassigned'}</small>
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty-inline"><strong>Nothing waiting on you.</strong><span>Your open task list is clear.</span></div>
            )}
            <div className="progress-block">
              <div><span>Task completion</span><strong>{completion}%</strong></div>
              <div
                className="progress-track"
                role="progressbar"
                aria-label="Task completion"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={completion}
              >
                <i style={{ width: `${completion}%` }} />
              </div>
            </div>
            <small className="muted">Tasks are managed from their project workspaces.</small>
          </div>
        </section>
      </div>

      <section className="home-section activity-section">
        <div className="section-heading">
          <div>
            <span className="eyebrow">Workspace trail</span><h2>Recent activity</h2>
            <span className="muted small">Live events from the Rama server</span>
          </div>
          <button className="text-button" onClick={() => a.setView('activity')}>All activity <Icon name="arrow-right" size={14} /></button>
        </div>
        {activityLoading ? (
          <div className="activity-loading" role="status" aria-label="Loading activity"><i /><i /><i /></div>
        ) : activityError ? (
          <div className="empty-inline"><strong>Activity could not be loaded.</strong><span>Your conversations and projects are still available.</span></div>
        ) : activity.length ? (
          <div className="activity-list">
            {activity.slice(0, 4).map(item => (
              <div className="activity-item" key={item.id}>
                <span className={`activity-icon ${item.kind}`} aria-hidden><Icon name={activityIcon(item.kind)} size={15} /></span>
                <span><strong>{item.title}</strong><small>{item.detail}</small></span>
                <time dateTime={item.timestamp}>{formatTime(item.timestamp)}</time>
              </div>
            ))}
          </div>
        ) : (
          <div className="empty-inline"><strong>No activity yet.</strong><span>Your recent work will show here.</span></div>
        )}
      </section>

      <footer className="page-foot">
        <span>
          <kbd className="kbd">{MOD_KEY}</kbd> <kbd className="kbd">K</kbd> search ·{' '}
          <button type="button" className="text-button" onClick={showShortcuts}>Keyboard shortcuts <kbd className="kbd">?</kbd></button>
        </span>
        <span>Rama <i className="footer-dot" /> Research workspace</span>
      </footer>
    </div>
    <Composer newChat />
  </div>
  )
}
