import { useCallback, useEffect, useState } from 'react'
import { api } from '../../lib/api/client'
import { useAppActions } from '../../lib/store/AppStore'
import { setDefaultComposerContext } from '../composer/useComposerContext'
import type { ScopeMode } from '../composer/constants'

type Readiness = 'checking' | 'ready' | 'degraded' | 'error'
type Collection = { collection_id: string; name?: string; documents?: number }

const steps = ['Model setup', 'Privacy & sources', 'First conversation']

export default function Onboarding() {
  const a = useAppActions()
  const [step, setStep] = useState(0)
  const [readiness, setReadiness] = useState<Readiness>('checking')
  const [checks, setChecks] = useState<[string, boolean][]>([])
  const [collections, setCollections] = useState<Collection[]>([])
  const [collectionsError, setCollectionsError] = useState('')
  const [scopeMode, setScopeMode] = useState<ScopeMode>('all')
  const [selected, setSelected] = useState<string[]>([])
  const [prompt, setPrompt] = useState('What can you help me do in Rama?')
  const [error, setError] = useState('')
  const [starting, setStarting] = useState(false)

  const checkReadiness = useCallback(async () => {
    try {
      const result = await api.system.readiness()
      const rawChecks = result.checks && typeof result.checks === 'object'
        ? result.checks as Record<string, unknown> : {}
      const summary = Object.entries(rawChecks).map(([name, value]) => [
        name.replaceAll('_', ' '),
        Boolean(value && typeof value === 'object' && (value as Record<string, unknown>).ok),
      ] as [string, boolean])
      setChecks(summary)
      setReadiness(result.status === 'ready' ? 'ready'
        : result.status === 'degraded' ? 'degraded' : 'error')
    } catch {
      setChecks([])
      setReadiness('error')
    }
  }, [])

  useEffect(() => {
    void Promise.resolve().then(checkReadiness)
    let active = true
    void api.intake.collections().then(rows => {
      if (active) setCollections(rows.map(row => ({
        collection_id: String(row.collection_id ?? ''),
        name: typeof row.name === 'string' ? row.name : undefined,
        documents: typeof row.documents === 'number' ? row.documents : undefined,
      })).filter(row => row.collection_id))
    }).catch(() => {
      if (active) setCollectionsError('Collections could not be loaded. You can choose sources later.')
    })
    return () => { active = false }
  }, [checkReadiness])

  const leaveFor = (view: 'models' | 'sources') => {
    a.dismissOnboarding()
    a.setView(view)
  }

  const toggleCollection = (id: string) => {
    setSelected(current => current.includes(id)
      ? current.filter(item => item !== id)
      : [...current, id])
  }

  const startConversation = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!prompt.trim() || starting) return
    setStarting(true)
    setError('')
    setDefaultComposerContext({
      depth: 'auto',
      scopeMode,
      selected: scopeMode === 'selected' ? selected : [],
    })
    try {
      const thread = await a.newThread()
      a.setDraft(thread.id, prompt.trim())
      a.dismissOnboarding()
    } catch {
      setError('Rama could not start a conversation. Check the connection and try again.')
      setStarting(false)
    }
  }

  return <div className="command-overlay onboarding">
    <div className="command onboarding-card" role="dialog" aria-modal="true" aria-labelledby="setup-title">
      <div className="composer-titlebar onboarding-titlebar">
        <span className="composer-title">Set up Rama</span>
        <span className="eyebrow onboarding-step">Step {step + 1} of {steps.length}</span>
      </div>
      <div className="onboarding-progress" aria-label="Setup progress">
        {steps.map((label, index) => <span key={label} className={index <= step ? 'active' : ''} />)}
      </div>

      {step === 0 && <>
        <h2 id="setup-title">Check your model and platform</h2>
        <p>Rama checks the configured model and required services. A local model stays on your machine; a connected provider processes requests under that provider’s terms.</p>
        <div className={`setup-readiness ${readiness}`} role="status" aria-live="polite">
          <strong>{readiness === 'checking' ? 'Checking services…'
            : readiness === 'ready' ? 'Rama is ready'
              : readiness === 'degraded' ? 'Rama is available with reduced capabilities'
                : 'Some required services are not ready'}</strong>
          {checks.length > 0 && <ul>{checks.map(([name, ok]) =>
            <li key={name}><span aria-hidden>{ok ? '✓' : '!'}</span>{name}: {ok ? 'ready' : 'needs attention'}</li>)}</ul>}
        </div>
        {readiness !== 'ready' && <button className="text-button" type="button" onClick={() => leaveFor('models')}>Open model settings</button>}
        {readiness === 'error' && <button className="text-button" type="button" onClick={() => void checkReadiness()}>Check again</button>}
      </>}

      {step === 1 && <>
        <h2 id="setup-title">Choose your default context</h2>
        <p>Only context you choose is used for a request. Attached files are processed by the configured model or media engine when you send them.</p>
        <fieldset className="setup-scope">
          <legend>Knowledge-library context for new chats</legend>
          {([
            ['all', 'Use my library by default'],
            ['selected', 'Use only selected collections'],
            ['none', 'Do not search my library by default'],
          ] as [ScopeMode, string][]).map(([value, label]) =>
            <label key={value}><input type="radio" name="setup-scope" checked={scopeMode === value} onChange={() => setScopeMode(value)} />{label}</label>)}
        </fieldset>
        {scopeMode === 'selected' && <div className="setup-collections" aria-label="Choose collections">
          {collectionsError && <p className="form-error">{collectionsError}</p>}
          {collections.map(collection => <label key={collection.collection_id}>
            <input type="checkbox" checked={selected.includes(collection.collection_id)} onChange={() => toggleCollection(collection.collection_id)} />
            <span>{collection.name || collection.collection_id}</span>
            {collection.documents !== undefined && <small>{collection.documents} documents</small>}
          </label>)}
          {!collections.length && !collectionsError && <p className="muted">No collections yet. You can add files and URLs in Rama Library.</p>}
          <button className="text-button" type="button" onClick={() => leaveFor('sources')}>Open Rama Library</button>
        </div>}
      </>}

      {step === 2 && <>
        <h2 id="setup-title">Start with a real question</h2>
        <p>Your prompt will be placed in a new chat. Review it there and send it when you’re ready.</p>
        <form className="setup-first-prompt" onSubmit={event => void startConversation(event)}>
          <label htmlFor="setup-prompt">First prompt</label>
          <textarea id="setup-prompt" className="input" rows={4} value={prompt} onChange={event => setPrompt(event.target.value)} maxLength={4000} required />
          {error && <p className="form-error" role="alert">{error}</p>}
          <button className="btn primary" type="submit" disabled={!prompt.trim() || starting}>{starting ? 'Starting…' : 'Open chat with this prompt'}</button>
        </form>
      </>}

      <div className="onboarding-actions">
        <button className="btn" type="button" onClick={a.dismissOnboarding}>Skip setup</button>
        {step > 0 && <button className="btn" type="button" onClick={() => setStep(value => value - 1)}>Back</button>}
        {step < steps.length - 1 && <button className="btn primary" type="button" onClick={() => setStep(value => value + 1)}>Continue</button>}
      </div>
    </div>
  </div>
}
